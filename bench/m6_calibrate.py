# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Calibrate revision detection on the calibration split only (M6, ADR 0007).

The procedure is fixed in ``bench/PREREGISTRATION-M6.md``:

1. Replay the calibration split through the oracle (true links), so the registry looks as it
   should. Before each detection case is registered, plan it with permissive settings (every
   threshold at zero, cosine cutoff zero) to collect every candidate the layers find, and keep the
   probe's raw neighbours.
2. Label each (file, candidate) pair: positive when the candidate is the file's own family.
3. Choose, on these pairs only: the shingle size, the lookup bands, the cosine cutoff, the high
   thresholds (no calibration negative may pass, then a margin), the identifier floors and the
   low thresholds (99.5% of positives flagged).

Usage: ``python bench/m6_calibrate.py [--seed N] [--small]``. Writes
``bench/results/m6-calibration.json``.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import m6_data
import m6_eval
from m6_systems import MODEL, Oracle, Prepared, Run

from revcite import DetectorConfig, filters, neardup
from revcite.detect import NEVER
from revcite.model import Plan
from revcite.registry import _coverage, _sample

CALIBRATION_SEED = 20261205
PERMISSIVE = DetectorConfig(
    text_low=0.0,
    text_high=1.0,
    text_only_high=NEVER,
    vector_low=0.0,
    vector_high=1.0,
    identifier_text_floor=0.0,
    identifier_vector_floor=0.0,
    cutoff=0.0,
    max_candidates=50,
    embedding_model=MODEL,
)
GRID = [round(0.30 + 0.01 * i, 2) for i in range(71)]
CUTOFFS = (0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 0.97, 0.99)
SHINGLES = (3, 4, 5)
BANDINGS = ((64, 2), (32, 4), (16, 8))
MARGIN = 0.02
FLAG_SHARE = 0.995


@dataclass
class Pair:
    file_id: int
    candidate_file: int
    """The candidate's current revision (its FileSpec id), for re-fingerprinting."""
    positive: bool
    truth: str
    bucket: str | None
    doc_number: str
    revision: str
    same_code: bool
    same_name: bool
    xmp: bool
    text_default: float | None
    matched: dict[str, list[int]] = field(default_factory=dict)
    """Per cutoff: [matched sample count, distinct matched units]."""
    sample: int = 0
    chunks: int = 0
    units: int = 0


class Collector(Oracle):
    """The oracle, which also records every candidate of every detection case."""

    use_probe = True

    def __init__(self, corpus: m6_data.Corpus, case_ids: set[int]) -> None:
        super().__init__(corpus)
        self.case_ids = case_ids
        self.pairs: list[Pair] = []
        self.missed: list[int] = []
        self.current: dict[str, int] = {}

    def handle(self, item: Prepared, plan: Plan) -> None:
        if item.spec.file_id in self.case_ids and item.spec.kind not in (
            "duplicate-bytes",
            "duplicate-text",
        ):
            self.collect(item)
        super().handle(item, plan)
        registered = self.outcomes[item.spec.file_id].registered
        if registered is not None:
            self.current[registered] = item.spec.file_id

    def collect(self, item: Prepared) -> None:
        spec = item.spec
        plan = self.registry.plan(
            m6_data.NAMESPACE,
            spec.doc_id,
            item.data,
            text=item.text,
            identifiers=item.identifiers or None,
            vectors=cast("list[list[float]]", item.vectors),
            probe=self.store,
            auto_link=True,
            config=PERMISSIVE,
        )
        now = self.registry.now()
        sample = _sample(cast("list[list[float]]", item.vectors), PERMISSIVE.sample)
        where = filters.all_of(filters.visible(now, now), filters.namespace(m6_data.NAMESPACE))
        raw = self.store.neighbours(sample, where, PERMISSIVE.neighbours)
        coverage = {cutoff: _coverage(raw, cutoff) for cutoff in CUTOFFS}
        found_positive = False
        assert plan.evidence is not None
        for candidate in plan.evidence.candidates:
            key = candidate.doc_key
            family = self.family_of_doc.get(key)
            positive = family == spec.family
            found_positive |= positive
            matched = {
                str(cutoff): [
                    len(c.get(key, (set(), set()))[0]),
                    len(c.get(key, (set(), set()))[1]),
                ]
                for cutoff, c in coverage.items()
            }
            units = self.store.count(
                filters.all_of(filters.document(key), filters.visible(now, now))
            )
            signal = (
                (candidate.text_score or 0) >= 0.05
                or matched["0.7"][0] > 0
                or candidate.doc_number == "agree"
                or candidate.same_name
                or positive
            )
            if not signal:
                continue
            self.pairs.append(
                Pair(
                    file_id=spec.file_id,
                    candidate_file=self.current[key],
                    positive=positive,
                    truth=spec.kind,
                    bucket=spec.bucket,
                    doc_number=candidate.doc_number,
                    revision=candidate.revision,
                    same_code="same-revision-code" in candidate.conflicts,
                    same_name=candidate.same_name,
                    xmp=candidate.xmp == "agree",
                    text_default=candidate.text_score,
                    matched=matched,
                    sample=len(sample),
                    chunks=len(item.vectors),
                    units=units,
                )
            )
        if spec.kind == "revision" and not found_positive:
            self.missed.append(spec.file_id)


def vector_score(pair: Pair, cutoff: float) -> float:
    count, units = pair.matched[str(cutoff)]
    forward = count / pair.sample if pair.sample else 0.0
    reverse = min(1.0, units * pair.chunks / (pair.units * pair.sample)) if pair.units else 0.0
    return min(forward, reverse)


class Texts:
    """Fingerprints of files under several shingle sizes, cached."""

    def __init__(self, corpus: m6_data.Corpus) -> None:
        self.specs = {spec.file_id: spec for spec in corpus.files}
        self.cache: dict[tuple[int, int], neardup.Fingerprint] = {}

    def print_(self, file_id: int, k: int) -> neardup.Fingerprint:
        key = (file_id, k)
        if key not in self.cache:
            found = neardup.fingerprint(m6_data.render(self.specs[file_id])[0], k=k)
            assert found is not None
            self.cache[key] = found
        return self.cache[key]

    def score(self, pair: Pair, k: int) -> float:
        a, b = self.print_(pair.file_id, k), self.print_(pair.candidate_file, k)
        jaccard = neardup.similarity(a.signature, b.signature)
        left, right = neardup.containment(jaccard, a.shingles, b.shingles)
        return min(left, right)

    def banded(self, pair: Pair, k: int, bands: int) -> bool:
        a, b = self.print_(pair.file_id, k), self.print_(pair.candidate_file, k)
        mine = set(neardup.buckets(a.signature, bands))
        return any(bucket in mine for bucket in neardup.buckets(b.signature, bands))


def content_rule(pair: Pair) -> bool:
    """Pairs the content rule can apply to: no document-number pair, no revision conflict."""
    return pair.doc_number == "absent" and pair.revision != "older" and not pair.same_code


def best_pair_thresholds(
    scored: list[tuple[Pair, float, float]],
) -> tuple[float, float, int]:
    """(text_high, vector_high) passing the most positives with no negative; ties: higher."""
    best = (NEVER, NEVER, 0)
    negatives = [(t, v) for p, t, v in scored if not p.positive]
    positives = [(t, v) for p, t, v in scored if p.positive]
    for text_high in GRID:
        blocked = max((v for t, v in negatives if t >= text_high), default=-1.0)
        vector_high = next((g for g in GRID if g > blocked), None)
        if vector_high is None:
            continue
        passed = sum(1 for t, v in positives if t >= text_high and v >= vector_high)
        if passed > best[2] or (
            passed == best[2] and passed and text_high + vector_high > best[0] + best[1]
        ):
            best = (text_high, vector_high, passed)
    return best


def single_threshold(scored: list[tuple[Pair, float]]) -> tuple[float, int]:
    blocked = max((s for p, s in scored if not p.positive), default=-1.0)
    threshold = next((g for g in GRID if g > blocked), NEVER)
    return threshold, sum(1 for p, s in scored if p.positive and s >= threshold)


def with_margin(value: float) -> float:
    return NEVER if value >= NEVER or value + MARGIN > 1.0 else round(value + MARGIN, 2)


def quantile_floor(values: list[float], share: float) -> float:
    if not values:
        return 0.3
    values = sorted(values)
    index = max(0, math.floor((1 - share) * len(values)) - 1)
    return math.floor(values[index] * 100) / 100


def calibrate(pairs: list[Pair], texts: Texts) -> dict[str, object]:
    report: dict[str, object] = {"pairs": len(pairs), "positives": sum(p.positive for p in pairs)}
    # 1. Shingle size: most positives separable by text alone (content-rule pairs).
    eligible = [p for p in pairs if content_rule(p)]
    by_k = {}
    for k in SHINGLES:
        threshold, passed = single_threshold([(p, texts.score(p, k)) for p in eligible])
        by_k[k] = {"text_only_threshold": threshold, "positives_passed": passed}
    k = max(SHINGLES, key=lambda size: (by_k[size]["positives_passed"], -size))
    report["shingles"] = {"by_k": by_k, "chosen": k}
    text = {id(p): texts.score(p, k) for p in pairs}
    # 2. Lookup bands: 99.5% of positives above the text flag found by the buckets, fewest bands.
    positives = [p for p in pairs if p.positive]
    text_low = quantile_floor([text[id(p)] for p in positives], FLAG_SHARE)
    flagged = [p for p in positives if text[id(p)] >= text_low]
    by_band = {}
    for bands, rows in BANDINGS:
        found = sum(texts.banded(p, k, bands) for p in flagged)
        by_band[f"{bands}x{rows}"] = found / len(flagged) if flagged else 0.0
    passing = [b for b in BANDINGS if by_band[f"{b[0]}x{b[1]}"] >= FLAG_SHARE]
    bands, rows = (
        min(passing) if passing else max(BANDINGS, key=lambda b: by_band[f"{b[0]}x{b[1]}"])
    )
    report["bands"] = {"recall_of_flagged_positives": by_band, "chosen": f"{bands}x{rows}"}
    # 3. Cosine cutoff and the content rule's two high thresholds.
    by_cutoff = {}
    for cutoff in CUTOFFS:
        scored = [(p, text[id(p)], vector_score(p, cutoff)) for p in eligible]
        th, vh, passed = best_pair_thresholds(scored)
        by_cutoff[str(cutoff)] = {"text_high": th, "vector_high": vh, "positives_passed": passed}
    cutoff = max(CUTOFFS, key=lambda c: (by_cutoff[str(c)]["positives_passed"], c))
    chosen = by_cutoff[str(cutoff)]
    report["cutoff"] = {"by_cutoff": by_cutoff, "chosen": cutoff}
    vector = {id(p): vector_score(p, cutoff) for p in pairs}
    # 4. Text alone (no usable vectors).
    only, only_passed = single_threshold([(p, text[id(p)]) for p in eligible])
    # 5. Identifier floors: above every calibration negative that shares the number.
    agree_negatives = [p for p in pairs if p.doc_number == "agree" and not p.positive]
    text_floor = max([text[id(p)] for p in agree_negatives], default=0.18)
    vector_floor = max([vector[id(p)] for p in agree_negatives], default=0.18)
    # 6. Low thresholds: 99.5% of positives flagged by each layer.
    vector_low = quantile_floor([vector[id(p)] for p in positives], FLAG_SHARE)
    config = {
        "text_low": text_low,
        "text_high": with_margin(float(chosen["text_high"])),
        "text_only_high": with_margin(only),
        "vector_low": vector_low,
        "vector_high": with_margin(float(chosen["vector_high"])),
        "identifier_text_floor": max(0.2, with_margin(text_floor)),
        "identifier_vector_floor": max(0.2, with_margin(vector_floor)),
        "close_margin": 0.10,
        "cutoff": cutoff,
    }
    report["text_only"] = {"threshold": only, "positives_passed": only_passed}
    report["identifier_negatives"] = len(agree_negatives)
    report["config"] = config
    report["neardup"] = {"shingle_words": k, "bands": bands, "rows": rows}
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=CALIBRATION_SEED)
    parser.add_argument("--small", action="store_true", help="development corpus")
    args = parser.parse_args()
    started = time.perf_counter()
    corpus = m6_data.generate(args.seed, m6_data.SMALL if args.small else m6_data.Sizes())
    case_ids = {case.spec.file_id for case in m6_eval.cases(corpus)}
    collector = Collector(corpus, case_ids)
    Run(corpus, [collector]).ingest()
    texts = Texts(corpus)
    report = calibrate(collector.pairs, texts)
    report["seed"] = args.seed
    report["corpus"] = m6_data.stats(corpus)
    report["hard_negatives"] = m6_data.hard_negative_count(corpus)
    report["revisions_without_their_family_among_candidates"] = len(collector.missed)
    report["seconds"] = round(time.perf_counter() - started, 1)
    out = (
        Path(__file__).resolve().parent
        / "results"
        / ("m6-calibration-small.json" if args.small else "m6-calibration.json")
    )
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    json.dump(report["config"], sys.stdout, indent=2)
    print(f"\nneardup: {report['neardup']}; wrote {out}")
    collector.close()


if __name__ == "__main__":
    main()
