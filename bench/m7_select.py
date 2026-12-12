# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""M7 step 5: choose the local model on development data, by the rule fixed in the plan.

Rule (fixed in the M7 plan before this run): among the candidates whose projected night run fits the
8-hour budget, the one with the lowest review effort to 90% recall on development data.

- Development seed 41 gives the queue that is judged; seed 42 gives the training queue of the
  classical judges J2a and J2b. Neither is the calibration or the test seed.
- Every system orders the same fixed sample of pending links. Review effort to X% is the share of
  that sample a reviewer opens, in the system's order, before X% of its true links are found.
- Intervals: 2,000 bootstrap resamples over families (the newer document's family), paired across
  systems. Development data: nothing here is a verdict.
- Every judged link is logged (``--log``) with its ground-truth kind, so errors can be read.

Usage (on a machine with the models and an Intel GPU)::

    python bench/m7_select.py --models <workdir>/models --links 600 \\
        --out results/m7-select.json --log results/m7-select-links.jsonl
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import m6_data
from m6_systems import LayeredOff
from m7_pilot import (
    BUDGET_HOURS,
    CANDIDATES,
    QUEUE_AT_3X,
    FakeBackend,
    build_queue,
    percentile,
    sample_links,
)

from revcite import Link
from revcite.judging import PairView, Suggestion, link_features
from revcite_judge.baselines import LayerScore, QueueOrder
from revcite_judge.classical import BoostedJudge, LogisticJudge
from revcite_judge.local_llm import Backend, Family, LocalModelJudge, OpenVinoBackend
from revcite_judge.views import text_view

EVAL_SEED = 41
TRAIN_SEED = 42
RESAMPLES = 2_000
FORBIDDEN = {20261211, 20261212}


# -- ground truth ------------------------------------------------------------------------------
def first_specs(corpus: m6_data.Corpus) -> dict[str, m6_data.FileSpec]:
    """The file that created each document id (the first to arrive under it)."""
    out: dict[str, m6_data.FileSpec] = {}
    for spec in sorted(corpus.files, key=lambda s: (s.night, s.file_id)):
        out.setdefault(spec.doc_id, spec)
    return out


def truth_of(
    system: LayeredOff, first: Mapping[str, m6_data.FileSpec], link: Link
) -> dict[str, Any]:
    """Whether a pending link joins two revisions of one document, and what kind of pair it is."""
    newer = first.get(link.newer or "")
    older = first.get(link.older or "")
    newer_family = system.family_of_doc.get(link.newer_key)
    revision = newer_family is not None and newer_family == system.family_of_doc.get(link.older_key)
    if revision:
        kind = f"revision/{newer.bucket if newer else '?'}"
    elif (
        newer is not None
        and older is not None
        and newer.group is not None
        and (newer.group == older.group)
    ):
        copied = newer.number is not None and newer.number == older.number
        kind = f"look-alike/{newer.group_kind}{'/copied-number' if copied else ''}"
    else:
        kind = "unrelated"
    return {
        "revision": revision,
        "kind": kind,
        "family": -1 if newer_family is None else newer_family,
    }


# -- metrics ------------------------------------------------------------------------------------
def order_by(scores: Mapping[str, float], queue: Sequence[str]) -> list[str]:
    """Links by score, highest first; ties keep the queue order."""
    position = {link_id: i for i, link_id in enumerate(queue)}
    return sorted(queue, key=lambda link_id: (-scores[link_id], position[link_id]))


def effort(order: Sequence[str], truth: Mapping[str, bool], recall: float) -> float:
    """Share of the list opened before ``recall`` of the true links are found."""
    total = sum(truth[link_id] for link_id in order)
    if total == 0:
        return 0.0
    need = max(1, math.ceil(recall * total - 1e-9))
    found = 0
    for opened, link_id in enumerate(order, start=1):
        found += truth[link_id]
        if found >= need:
            return opened / len(order)
    return 1.0


def bootstrap(
    queue: Sequence[str],
    family: Mapping[str, int],
    truth: Mapping[str, bool],
    systems: Mapping[str, Mapping[str, float]],
    reference: str,
    seed: int,
) -> dict[str, dict[str, float]]:
    """Paired family-bootstrap 95% intervals of effort to 90%, and of each system minus the
    reference."""
    by_family: dict[int, list[str]] = {}
    for link_id in queue:
        by_family.setdefault(family[link_id], []).append(link_id)
    families = sorted(by_family)
    rng = random.Random(seed)
    draws: dict[str, list[float]] = {name: [] for name in systems}
    diffs: dict[str, list[float]] = {name: [] for name in systems}
    for _ in range(RESAMPLES):
        picked: list[str] = []
        renamed: dict[str, str] = {}
        for copy, fam in enumerate(rng.choice(families) for _ in families):
            for link_id in by_family[fam]:
                key = f"{link_id}#{copy}"
                renamed[key] = link_id
                picked.append(key)
        sample_truth = {key: truth[renamed[key]] for key in picked}
        values = {}
        for name, scores in systems.items():
            sample_scores = {key: scores[renamed[key]] for key in picked}
            values[name] = effort(order_by(sample_scores, picked), sample_truth, 0.9)
            draws[name].append(values[name])
        for name in systems:
            diffs[name].append(values[name] - values[reference])
    out: dict[str, dict[str, float]] = {}
    for name in systems:
        out[name] = {
            "low": percentile(draws[name], 0.025),
            "high": percentile(draws[name], 0.975),
            "minus_reference_low": percentile(diffs[name], 0.025),
            "minus_reference_high": percentile(diffs[name], 0.975),
        }
    return out


def summary(
    name: str,
    suggestions: Sequence[Suggestion],
    queue: Sequence[str],
    truth: Mapping[str, bool],
) -> dict[str, Any]:
    scores = {s.link_id: s.score for s in suggestions}
    order = order_by(scores, queue)
    return {
        "judge": suggestions[0].judge if suggestions else name,
        "effort_50": round(effort(order, truth, 0.5), 4),
        "effort_90": round(effort(order, truth, 0.9), 4),
        "effort_100": round(effort(order, truth, 1.0), 4),
    }


def select(models: Mapping[str, Mapping[str, Any]]) -> str | None:
    """The plan's rule: fits the budget, then lowest effort to 90% (ties: faster)."""
    fitting = [
        (m["effort_90"], m["seconds_mean"], name)
        for name, m in models.items()
        if m["projected_hours_at_3x"] <= BUDGET_HOURS
    ]
    return min(fitting)[2] if fitting else None


# -- main ---------------------------------------------------------------------------------------
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path)
    parser.add_argument("--device", default="GPU")
    parser.add_argument("--links", type=int, default=600)
    parser.add_argument("--small", action="store_true")
    parser.add_argument("--fake", action="store_true")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args(argv)
    if {EVAL_SEED, TRAIN_SEED} & FORBIDDEN:  # pragma: no cover - guards a future edit
        raise SystemExit("the test and calibration seeds are not for model choice")

    started = time.perf_counter()
    sizes = m6_data.SMALL if args.small else m6_data.Sizes()

    # Classical judges learn from the training seed's whole queue.
    train_system, _ = build_queue(TRAIN_SEED, sizes)
    train_first = first_specs(train_system.corpus)
    train = [
        (link_features(link), bool(truth_of(train_system, train_first, link)["revision"]))
        for link in train_system.registry.pending_links(m6_data.NAMESPACE)
    ]
    train_system.close()
    j2a, j2b = LogisticJudge(), BoostedJudge()
    j2a.fit(train)
    j2b.fit(train)

    system, texts = build_queue(EVAL_SEED, sizes)
    first = first_specs(system.corpus)
    queue_links = system.registry.pending_links(m6_data.NAMESPACE)
    links = sample_links(queue_links, args.links, EVAL_SEED)
    view: Callable[[Link], PairView] = text_view(system.registry, lambda _n, d: texts[d])
    views = [view(link) for link in links]
    info = {link.link_id: truth_of(system, first, link) for link in links}
    queue = [link.link_id for link in links]
    truth = {k: bool(v["revision"]) for k, v in info.items()}
    family = {k: int(v["family"]) for k, v in info.items()}

    report: dict[str, Any] = {
        "eval_seed": EVAL_SEED,
        "train_seed": TRAIN_SEED,
        "size": "small" if args.small else "full",
        "train_links": len(train),
        "train_revisions": sum(y for _, y in train),
        "queue_links": len(queue_links),
        "sampled_links": len(links),
        "sampled_revisions": sum(truth.values()),
        "sampled_kinds": dict(Counter(v["kind"] for v in info.values())),
        "build_seconds": round(time.perf_counter() - started, 1),
        "baselines": {},
        "models": {},
    }
    scores: dict[str, dict[str, float]] = {}
    for name, judge in (("J0", QueueOrder()), ("J1", LayerScore()), ("J2a", j2a), ("J2b", j2b)):
        suggestions = judge.judge(views)
        scores[name] = {s.link_id: s.score for s in suggestions}
        report["baselines"][name] = summary(name, suggestions, queue, truth)

    args.log.parent.mkdir(parents=True, exist_ok=True)
    candidates = [("fake", "qwen")] if args.fake else list(CANDIDATES)
    if args.only:
        candidates = [c for c in candidates if c[0] in args.only]
    with args.log.open("w", encoding="utf-8") as log:
        for name, fam in candidates:
            backend: Backend
            if args.fake:
                backend = FakeBackend()
            else:
                if args.models is None:
                    raise SystemExit("--models is needed unless --fake")
                backend = OpenVinoBackend(args.models / name, args.device)
            judge3 = LocalModelJudge(backend, cast("Family", fam))
            out: list[Suggestion] = []
            seconds: list[float] = []
            for v in views:
                t0 = time.perf_counter()
                (suggestion,) = judge3.judge([v])
                seconds.append(time.perf_counter() - t0)
                out.append(suggestion)
                word = suggestion.reason.split()[2]
                record = {
                    "model": name,
                    "link_id": v.link_id,
                    "word": word,
                    "score": round(suggestion.score, 4),
                    "seconds": round(seconds[-1], 3),
                    **info[v.link_id],
                }
                log.write(json.dumps(record) + "\n")
            log.flush()
            scores[name] = {s.link_id: s.score for s in out}
            words = [s.reason.split()[2] for s in out]
            pairs = list(zip(out, words, strict=True))
            false_rev = Counter(
                info[s.link_id]["kind"]
                for s, w in pairs
                if w == "REVISION" and not truth[s.link_id]
            )
            false_diff = Counter(
                info[s.link_id]["kind"] for s, w in pairs if w == "DIFFERENT" and truth[s.link_id]
            )
            mean = statistics.fmean(seconds)
            report["models"][name] = {
                **summary(name, out, queue, truth),
                "seconds_mean": round(mean, 3),
                "seconds_p95": round(percentile(seconds, 0.95), 3),
                "projected_hours_at_3x": round(mean * QUEUE_AT_3X / 3600, 2),
                "answers": dict(Counter(words)),
                "committed_share": round(sum(w != "UNSURE" for w in words) / len(words), 4),
                "false_revision": sum(false_rev.values()),
                "false_revision_by_kind": dict(false_rev),
                "false_different": sum(false_diff.values()),
                "false_different_by_kind": dict(false_diff),
            }
            print(name, json.dumps(report["models"][name]), flush=True)
            del judge3, backend

    reference = min(("J2a", "J2b"), key=lambda n: report["baselines"][n]["effort_90"])
    report["reference"] = reference
    report["intervals"] = bootstrap(queue, family, truth, scores, reference, EVAL_SEED)
    report["selected"] = chosen = select(report["models"])
    report["best_possible_effort_90"] = round(
        max(1, math.ceil(0.9 * sum(truth.values()) - 1e-9)) / max(1, len(queue)), 4
    )
    if chosen is not None:
        gap = report["intervals"][chosen]
        report["selected_beats_reference"] = gap["minus_reference_high"] < 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    system.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
