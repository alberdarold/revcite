# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""M7 step 8: the registered test run (``bench/PREREGISTRATION-M7.md``).

Trains the classical judges on the calibration split, judges every pending link of the test split
with the frozen local model, measures, and applies the registered decision rules. The test seed
runs only with ``--registered``; ``--dry-run`` uses development seeds 43 (test stand-in) and 44
(calibration stand-in) instead, for checks.

Usage::

    python bench/m7_test.py --registered --models <workdir>/models \\
        --out results/m7-test.json --log results/m7-test-links.jsonl --report results/REPORT-M7.md
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import m6_data
from m6_eval import wilson
from m7_phase_a import CEILING, false_at_top, needed_links, scaled
from m7_pilot import BUDGET_HOURS, FakeBackend, build_queue, percentile
from m7_select import bootstrap, effort, first_specs, order_by, truth_of

from revcite.judging import link_features
from revcite_judge.classical import BoostedJudge, LogisticJudge
from revcite_judge.local_llm import Backend, Family, LocalModelJudge, OpenVinoBackend, parse_answer
from revcite_judge.views import text_view

TEST_SEED = 20261211
CALIBRATION_SEED = 20261212
DRY_TEST_SEED = 43
DRY_CALIBRATION_SEED = 44

# Frozen before the test run (plan sections 9a and 9b, PREREGISTRATION-M7.md section 4).
MODEL = "gemma-4-E4B-it-int4-ov"
FAMILY: Family = "gemma"
PROMPT = "p1"
REFERENCE = "J2b"
MIN_GAIN_EFFORT_90 = 0.0088
MIN_AGREEMENT = 0.971
PHASE_A_PREDICTED = 1325
STABILITY_LINKS = 300
STABILITY_RUNS = 5


def best_layer(features: Mapping[str, object]) -> float:
    """J1: the higher of the text and vector scores."""
    known = [
        v
        for v in (features.get("text_score"), features.get("vector_score"))
        if isinstance(v, float)
    ]
    return max(known, default=0.0)


def labelled_split(
    seed: int, sizes: m6_data.Sizes
) -> tuple[Any, list[Any], list[dict[str, Any]], dict[str, str]]:
    """The split's system, its pending links, their truth, and the texts."""
    system, texts = build_queue(seed, sizes)
    first = first_specs(system.corpus)
    links = list(system.registry.pending_links(m6_data.NAMESPACE))
    return system, links, [truth_of(system, first, link) for link in links], texts


def decide(m: Mapping[str, Any]) -> dict[str, Any]:
    """The registered decision rules (PREREGISTRATION-M7.md section 6)."""
    bars = {
        "usefulness": m["gain_effort_90"] >= MIN_GAIN_EFFORT_90 and m["gain_interval_low"] > 0,
        "sample": m["suggested"] >= needed_links(),
        "safety": m["suggested"] >= needed_links()
        and m["false_upper"] <= CEILING
        and m["false"] <= m["reference_false_at_same_n"],
        "stress": m["stress_false"] <= m["reference_stress_false"],
        "stability": m["agreement"] >= MIN_AGREEMENT,
        "cost": m["hours_for_queue"] <= BUDGET_HOURS,
    }
    if not bars["cost"] or not bars["usefulness"]:
        verdict = "KILL"
    elif bars["safety"] and bars["stress"] and bars["stability"]:
        verdict = "GO"
    elif not bars["sample"]:
        verdict = "ORDER-ONLY (too few suggestions to certify)"
    else:
        verdict = "ORDER-ONLY"
    return {"bars": bars, "verdict": verdict}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--registered", action="store_true", help="the registered test run")
    group.add_argument("--dry-run", action="store_true", help="development seeds, for checks")
    parser.add_argument("--models", type=Path)
    parser.add_argument("--device", default="GPU")
    parser.add_argument("--small", action="store_true", help="dry runs only")
    parser.add_argument("--fake", action="store_true", help="dry runs only")
    parser.add_argument("--links", type=int, default=0, help="cap on test links (dry runs only)")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    if args.registered and (args.small or args.fake or args.links):
        parser.error("the registered run takes no --small, --fake or --links")
    test_seed, cal_seed = (
        (TEST_SEED, CALIBRATION_SEED) if args.registered else (DRY_TEST_SEED, DRY_CALIBRATION_SEED)
    )
    sizes = m6_data.SMALL if args.small else scaled(3)
    if needed_links() > PHASE_A_PREDICTED:
        raise SystemExit("Phase A predicted too few suggestions: the test may not start")
    started = time.perf_counter()

    # 1. Classical judges, trained on the whole calibration split.
    cal, cal_links, cal_info, _ = labelled_split(cal_seed, sizes)
    training = [
        (link_features(link), bool(x["revision"]))
        for link, x in zip(cal_links, cal_info, strict=True)
    ]
    cal.close()
    j2a, j2b = LogisticJudge(), BoostedJudge()
    j2a.fit(training)
    j2b.fit(training)

    # 2. The test split.
    system, links, info, texts = labelled_split(test_seed, sizes)
    if args.links:
        links, info = links[: args.links], info[: args.links]
    ids = [link.link_id for link in links]
    truth = [bool(x["revision"]) for x in info]
    features = [link_features(link) for link in links]
    scores: dict[str, list[float]] = {
        "J1": [best_layer(f) for f in features],
        "J2a": j2a.probabilities(features),
        "J2b": j2b.probabilities(features),
    }
    build_seconds = time.perf_counter() - started

    # 3. The frozen local model on every link, one at a time.
    backend: Backend
    if args.fake:
        backend, load_seconds = FakeBackend(), 0.0
    else:
        if args.models is None:
            raise SystemExit("--models is needed unless --fake")
        ov = OpenVinoBackend(args.models / MODEL, args.device)
        backend, load_seconds = ov, ov.load_seconds
    judge = LocalModelJudge(backend, FAMILY)
    view = text_view(system.registry, lambda _n, d: texts[d])
    views = [view(link) for link in links]
    words: list[str] = []
    j3: list[float] = []
    seconds: list[float] = []
    args.log.parent.mkdir(parents=True, exist_ok=True)
    with args.log.open("w", encoding="utf-8") as log:
        for v, x in zip(views, info, strict=True):
            t0 = time.perf_counter()
            (suggestion,) = judge.judge([v])
            seconds.append(time.perf_counter() - t0)
            j3.append(suggestion.score)
            words.append(parse_answer(judge.last[0].text))
            log.write(
                json.dumps(
                    {"link_id": v.link_id, "word": words[-1], "score": round(j3[-1], 4), **x}
                )
                + "\n"
            )
    scores["J3"] = j3

    # 4. Stability: 300 links judged four more times; a link whose answer flips is "dont-know".
    rng = random.Random(test_seed + 1)
    sample = sorted(rng.sample(range(len(views)), min(STABILITY_LINKS, len(views))))
    runs = [[words[i] for i in sample]]
    for _ in range(STABILITY_RUNS - 1):
        again = []
        for i in sample:
            generation = judge.backend.generate(
                judge.prompt(views[i]), max_new_tokens=judge.max_new_tokens
            )
            again.append(parse_answer(generation.text))
        runs.append(again)
    flipped = {sample[j] for j in range(len(sample)) if len({run[j] for run in runs}) > 1}
    agreement = 1 - len(flipped) / max(1, len(sample))

    # 5. Measures.
    suggested = [i for i, w in enumerate(words) if w == "REVISION" and i not in flipped]
    false = sum(not truth[i] for i in suggested)
    copied = [i for i, x in enumerate(info) if str(x["kind"]).endswith("copied-number")]
    by_id = {name: dict(zip(ids, s, strict=True)) for name, s in scores.items()}
    truth_by_id = dict(zip(ids, truth, strict=True))
    family_by_id = {i: int(x["family"]) for i, x in zip(ids, info, strict=True)}
    intervals = bootstrap(ids, family_by_id, truth_by_id, by_id, REFERENCE, test_seed)

    def efforts(name: str) -> dict[str, float]:
        order = order_by(by_id[name], ids)
        return {
            f"effort_{int(r * 100)}": round(effort(order, truth_by_id, r), 4)
            for r in (0.5, 0.7, 0.9, 1.0)
        }

    table = {name: efforts(name) for name in scores}
    mean = statistics.fmean(seconds)
    measures = {
        "gain_effort_90": round(table[REFERENCE]["effort_90"] - table["J3"]["effort_90"], 4),
        "gain_interval_low": round(-intervals["J3"]["minus_reference_high"], 4),
        "gain_interval_high": round(-intervals["J3"]["minus_reference_low"], 4),
        "suggested": len(suggested),
        "false": false,
        "false_upper": round(wilson(false, len(suggested))[1], 4),
        "reference_false_at_same_n": false_at_top(scores[REFERENCE], truth, len(suggested)),
        "stress_links": len(copied),
        "stress_false": sum(i in set(suggested) and not truth[i] for i in copied),
        "reference_stress_false": sum(
            scores[REFERENCE][i] >= j2b_threshold() and not truth[i] for i in copied
        ),
        "agreement": round(agreement, 4),
        "hours_for_queue": round(mean * len(links) / 3600, 2),
        "missed_when_different": sum(w == "DIFFERENT" and truth[i] for i, w in enumerate(words)),
    }
    decision = decide(measures)
    report: dict[str, Any] = {
        "registered": bool(args.registered),
        "test_seed": test_seed,
        "calibration_seed": cal_seed,
        "size": "small" if args.small else "3x",
        "model": MODEL,
        "prompt": PROMPT,
        "judges": {"J2a": j2a.name, "J2b": j2b.name},
        "training_links": len(training),
        "test_links": len(links),
        "revisions": sum(truth),
        "kinds": dict(Counter(str(x["kind"]) for x in info)),
        "build_seconds": round(build_seconds, 1),
        "load_seconds": round(load_seconds, 1),
        "seconds_mean": round(mean, 3),
        "seconds_p95": round(percentile(seconds, 0.95), 3),
        "words": dict(Counter(words)),
        "effort": table,
        "intervals": intervals,
        "measures": measures,
        **decision,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.report is not None:
        args.report.write_text(render(report), encoding="utf-8")
    system.close()
    print(json.dumps({"verdict": report["verdict"], **decision["bars"]}))
    return 0


def j2b_threshold() -> float:
    """The reference's stress-set cut-off, the same as in Phase A."""
    return 0.5


def render(report: Mapping[str, Any]) -> str:
    """The numbers section of REPORT-M7.md."""
    m = report["measures"]
    lines = [
        "# M7 registered test run: numbers",
        "",
        f"Verdict by the registered rules: **{report['verdict']}**.",
        "",
        f"Test seed {report['test_seed']}, {report['test_links']} links, {report['revisions']} revisions; "
        f"model {report['model']}, prompt {report['prompt']}.",
        "",
        "| System | Effort 50% | Effort 70% | Effort 90% | Effort 100% |",
        "|---|---|---|---|---|",
    ]
    for name, e in report["effort"].items():
        lines.append(
            f"| {name} | {e['effort_50']} | {e['effort_70']} | {e['effort_90']} | {e['effort_100']} |"
        )
    lines += ["", "| Bar | Measured | Passed |", "|---|---|---|"]
    measured = {
        "usefulness": f"gain {m['gain_effort_90']} (95% CI {m['gain_interval_low']} to {m['gain_interval_high']})",
        "sample": f"{m['suggested']} suggestions (need {needed_links()})",
        "safety": f"{m['false']} false, upper {m['false_upper']}; reference {m['reference_false_at_same_n']}",
        "stress": f"{m['stress_false']} false of {m['stress_links']}; reference {m['reference_stress_false']}",
        "stability": f"agreement {m['agreement']}",
        "cost": f"{m['hours_for_queue']} h",
    }
    for bar, passed in report["bars"].items():
        lines.append(f"| {bar} | {measured[bar]} | {'yes' if passed else 'no'} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
