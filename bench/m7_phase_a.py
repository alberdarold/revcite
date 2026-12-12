# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""M7 step 6, Phase A: measure every system on the calibration split and derive the bars.

No verdict comes from this run. It fixes, by rules written in the M7 plan before any run on this
split, the numbers the pre-registration will hold:

- **Data:** calibration seed 20261212, three times M6's size (``--scale 3``), automatic links off.
  Every pending link is judged (``--links`` caps it only for dry runs).
- **Classical judges (J2a, J2b):** 5-fold cross-fitting grouped by the newer document's family, so
  each link is scored by a model that never saw its family. The reference is the better of the two
  on review effort to 90%. Final models, fitted on the whole split, are saved for the test run.
- **J3:** the model chosen in step 5. **J4:** J3's score and the reference's probability combined
  by logistic stacking, cross-fitted the same way.
- **Operating thresholds:** for each system, the lowest score at which "likely revision" keeps the
  95% Wilson upper bound of its false rate at or below 1.5% (M6's automatic-link ceiling), and the
  highest score at which "likely different" keeps the bound of its missed-revision rate at or below
  1.5%. None found: that system may only order the queue.
- **Bars** (plan, section 8):
  - usefulness: J3 must beat the reference's effort to 90% by at least the minimum detectable
    difference, the half-width of the paired family-bootstrap 95% interval measured here;
  - safety: at J3's operating threshold, false "likely revision" no more than the reference has
    at the same number of links, Wilson upper bound at most 1.5%;
  - stress set (copied-number siblings): no more false than the reference;
  - stability: agreement over 5 runs on 300 links at least the level measured here minus its
    Wilson half-width;
  - cost: the whole test queue within 8 hours (absolute);
  - sample size: the test needs at least as many "likely revision" links as the safety bound
    requires with no false one; the run says whether the calibration split predicts enough.

Usage::

    python bench/m7_phase_a.py --models <workdir>/models --model gemma-4-E4B-it-int4-ov \\
        --family gemma --out results/m7-phase-a.json --log results/m7-phase-a-links.jsonl
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import fields
from pathlib import Path
from typing import Any, cast

import m6_data
from m6_eval import wilson
from m7_pilot import BUDGET_HOURS, FakeBackend, build_queue, percentile, sample_links
from m7_select import bootstrap, effort, first_specs, order_by, truth_of

from revcite.judging import link_features
from revcite_judge.classical import BoostedJudge, LogisticJudge
from revcite_judge.local_llm import Backend, Family, LocalModelJudge, OpenVinoBackend, parse_answer
from revcite_judge.views import text_view

CALIBRATION_SEED = 20261212
CEILING = 0.015
"""Wilson upper bound allowed for false suggestions (M6's automatic-link ceiling)."""
FOLDS = 5
STABILITY_LINKS = 300
STABILITY_RUNS = 5


def scaled(scale: int) -> m6_data.Sizes:
    """M6's corpus sizes multiplied by ``scale``."""
    base = m6_data.Sizes()
    return m6_data.Sizes(**{f.name: getattr(base, f.name) * scale for f in fields(base)})


def folds_by_family(families: Sequence[int], k: int, seed: int) -> list[int]:
    """A fold number per item; all items of one family share a fold."""
    distinct = sorted(set(families))
    random.Random(seed).shuffle(distinct)
    fold_of = {fam: i % k for i, fam in enumerate(distinct)}
    return [fold_of[fam] for fam in families]


def cross_fit(
    make: type[LogisticJudge] | type[BoostedJudge],
    features: Sequence[Mapping[str, object]],
    truth: Sequence[bool],
    folds: Sequence[int],
) -> list[float]:
    """Out-of-fold probabilities: each fold scored by a model fitted on the others."""
    out = [0.0] * len(features)
    for fold in sorted(set(folds)):
        train = [(features[i], truth[i]) for i in range(len(features)) if folds[i] != fold]
        test = [i for i in range(len(features)) if folds[i] == fold]
        judge = make()
        judge.fit(train)
        for i, p in zip(test, judge.probabilities([features[i] for i in test]), strict=True):
            out[i] = p
    return out


def stack(
    columns: Sequence[Sequence[float]], truth: Sequence[bool], folds: Sequence[int]
) -> list[float]:
    """J4: out-of-fold logistic stacking of score columns."""
    from sklearn.linear_model import LogisticRegression

    rows = [list(r) for r in zip(*columns, strict=True)]
    out = [0.0] * len(rows)
    for fold in sorted(set(folds)):
        train = [i for i in range(len(rows)) if folds[i] != fold]
        test = [i for i in range(len(rows)) if folds[i] == fold]
        model = LogisticRegression(max_iter=1000)
        model.fit([rows[i] for i in train], [int(truth[i]) for i in train])
        for i, p in zip(test, model.predict_proba([rows[i] for i in test])[:, 1], strict=True):
            out[i] = float(p)
    return out


def sweep(scores: Sequence[float], truth: Sequence[bool]) -> dict[str, Any]:
    """Operating thresholds for "likely revision" and "likely different" under :data:`CEILING`."""
    pairs = sorted(zip(scores, truth, strict=True), key=lambda x: -x[0])
    best_rev: dict[str, Any] | None = None
    flagged = false = 0
    for i, (s, y) in enumerate(pairs):
        flagged += 1
        false += not y
        if i + 1 < len(pairs) and pairs[i + 1][0] == s:
            continue  # a threshold takes every link with an equal score
        upper = wilson(false, flagged)[1]
        if upper <= CEILING:
            best_rev = {"threshold": s, "links": flagged, "false": false, "upper": upper}
    best_diff: dict[str, Any] | None = None
    flagged = missed = 0
    rest = pairs[::-1]
    for i, (s, y) in enumerate(rest):
        flagged += 1
        missed += y
        if i + 1 < len(rest) and rest[i + 1][0] == s:
            continue
        upper = wilson(missed, flagged)[1]
        if upper <= CEILING:
            best_diff = {"threshold": s, "links": flagged, "missed": missed, "upper": upper}
    return {"likely_revision": best_rev, "likely_different": best_diff}


def false_at_top(scores: Sequence[float], truth: Sequence[bool], n: int) -> int:
    """False links among a system's ``n`` highest-scored links."""
    order = sorted(range(len(scores)), key=lambda i: -scores[i])[:n]
    return sum(not truth[i] for i in order)


def needed_links(ceiling: float = CEILING) -> int:
    """The fewest "likely revision" links whose Wilson upper bound with none false meets the
    ceiling."""
    n = 1
    while wilson(0, n)[1] > ceiling:
        n += 1
    return n


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path)
    parser.add_argument("--model", default="gemma-4-E4B-it-int4-ov")
    parser.add_argument("--family", default="gemma", choices=("qwen", "gemma"))
    parser.add_argument("--device", default="GPU")
    parser.add_argument("--scale", type=int, default=3)
    parser.add_argument("--links", type=int, default=0, help="cap on judged links (dry runs)")
    parser.add_argument("--small", action="store_true")
    parser.add_argument("--fake", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args(argv)

    started = time.perf_counter()
    sizes = m6_data.SMALL if args.small else scaled(args.scale)
    system, texts = build_queue(CALIBRATION_SEED, sizes)
    first = first_specs(system.corpus)
    queue = system.registry.pending_links(m6_data.NAMESPACE)
    links = sample_links(queue, args.links, CALIBRATION_SEED) if args.links else list(queue)
    info = [truth_of(system, first, link) for link in links]
    truth = [bool(x["revision"]) for x in info]
    family = [int(x["family"]) for x in info]
    ids = [link.link_id for link in links]
    features = [link_features(link) for link in links]
    folds = folds_by_family(family, FOLDS, CALIBRATION_SEED)
    build_seconds = time.perf_counter() - started

    def best_layer(f: Mapping[str, object]) -> float:
        known = [v for v in (f.get("text_score"), f.get("vector_score")) if isinstance(v, float)]
        return max(known, default=0.0)

    scores: dict[str, list[float]] = {
        "J1": [best_layer(f) for f in features],
        "J2a": cross_fit(LogisticJudge, features, truth, folds),
        "J2b": cross_fit(BoostedJudge, features, truth, folds),
    }
    by_id = {name: dict(zip(ids, s, strict=True)) for name, s in scores.items()}
    truth_by_id = dict(zip(ids, truth, strict=True))
    effort90 = {n: effort(order_by(by_id[n], ids), truth_by_id, 0.9) for n in ("J2a", "J2b")}
    reference = min(effort90, key=lambda n: effort90[n])

    # J3 on every link, one at a time, as the night run would.
    backend: Backend
    if args.fake:
        backend = FakeBackend()
        load_seconds = 0.0
    else:
        if args.models is None:
            raise SystemExit("--models is needed unless --fake")
        ov = OpenVinoBackend(args.models / args.model, args.device)
        backend, load_seconds = ov, ov.load_seconds
    judge = LocalModelJudge(backend, cast("Family", args.family))
    view = text_view(system.registry, lambda _n, d: texts[d])
    views = [view(link) for link in links]
    j3: list[float] = []
    words: list[str] = []
    seconds: list[float] = []
    args.log.parent.mkdir(parents=True, exist_ok=True)
    with args.log.open("w", encoding="utf-8") as log:
        for v, x in zip(views, info, strict=True):
            t0 = time.perf_counter()
            (suggestion,) = judge.judge([v])
            seconds.append(time.perf_counter() - t0)
            j3.append(suggestion.score)
            words.append(parse_answer(judge.last[0].text))
            record = {"link_id": v.link_id, "word": words[-1], "score": round(j3[-1], 4), **x}
            log.write(json.dumps(record) + "\n")
    scores["J3"] = j3
    scores["J4"] = stack([scores[reference], j3], truth, folds)
    by_id = {name: dict(zip(ids, s, strict=True)) for name, s in scores.items()}

    # Stability: the same 300 links, judged again four more times.
    rng = random.Random(CALIBRATION_SEED + 1)
    sample = sorted(rng.sample(range(len(views)), min(STABILITY_LINKS, len(views))))

    def word_again(i: int) -> str:
        generation = judge.backend.generate(
            judge.prompt(views[i]), max_new_tokens=judge.max_new_tokens
        )
        return parse_answer(generation.text)

    runs = [[words[i] for i in sample]]
    for _ in range(STABILITY_RUNS - 1):
        runs.append([word_again(i) for i in sample])
    agree = sum(len({run[j] for run in runs}) == 1 for j in range(len(sample)))
    agreement = agree / max(1, len(sample))
    low, _high = wilson(agree, max(1, len(sample)))

    family_by_id = dict(zip(ids, family, strict=True))
    intervals = bootstrap(ids, family_by_id, truth_by_id, by_id, reference, CALIBRATION_SEED)
    mdd = (intervals["J3"]["minus_reference_high"] - intervals["J3"]["minus_reference_low"]) / 2
    thresholds = {name: sweep(s, truth) for name, s in scores.items()}
    j3_rev = thresholds["J3"]["likely_revision"]
    copied = [i for i, x in enumerate(info) if str(x["kind"]).endswith("copied-number")]
    mean = statistics.fmean(seconds)

    def efforts(name: str) -> dict[str, float]:
        order = order_by(by_id[name], ids)
        return {
            f"effort_{int(r * 100)}": round(effort(order, truth_by_id, r), 4)
            for r in (0.5, 0.7, 0.9, 1.0)
        }

    report: dict[str, Any] = {
        "seed": CALIBRATION_SEED,
        "size": "small" if args.small else f"{args.scale}x",
        "queue_links": len(queue),
        "judged_links": len(links),
        "revisions": sum(truth),
        "kinds": dict(Counter(str(x["kind"]) for x in info)),
        "build_seconds": round(build_seconds, 1),
        "model": args.model,
        "load_seconds": round(load_seconds, 1),
        "seconds_mean": round(mean, 3),
        "seconds_p95": round(percentile(seconds, 0.95), 3),
        "hours_for_queue": round(mean * len(queue) / 3600, 2),
        "words": dict(Counter(words)),
        "reference": reference,
        "effort": {name: efforts(name) for name in scores},
        "intervals": intervals,
        "thresholds": thresholds,
        "stability": {
            "links": len(sample),
            "runs": STABILITY_RUNS,
            "agreement": agreement,
            "wilson_low": low,
        },
        "stress_links": len(copied),
    }
    bars: dict[str, Any] = {
        "usefulness_min_gain_effort_90": round(mdd, 4),
        "safety_ceiling_upper": CEILING,
        "stability_min_agreement": round(low, 4),
        "cost_hours": BUDGET_HOURS,
        "sample_needed_likely_revision": needed_links(),
    }
    if j3_rev is not None:
        n = int(j3_rev["links"])
        bars["j3_threshold_likely_revision"] = j3_rev["threshold"]
        bars["safety_max_false_at_threshold"] = false_at_top(scores[reference], truth, n)
        bars["sample_predicted_likely_revision"] = n
        bars["sample_enough"] = n >= needed_links()
    else:
        bars["j3_threshold_likely_revision"] = None
        bars["note"] = "no J3 threshold meets the ceiling: suggestions not shown, ordering only"
    if copied:
        ref_false = sum(scores[reference][i] >= 0.5 and not truth[i] for i in copied)
        bars["stress_max_false"] = ref_false
    report["bars"] = bars

    # Final classical models for the test run, fitted on the whole calibration split.
    final = LogisticJudge()
    final.fit(list(zip(features, truth, strict=True)))
    report["j2a_model"] = json.loads(final.to_json())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    system.close()
    print(json.dumps({k: report[k] for k in ("judged_links", "revisions", "reference", "bars")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
