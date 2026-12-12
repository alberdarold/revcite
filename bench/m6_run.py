# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The registered M6 run: revision detection on the test split, then the report (ADR 0007).

Usage::

    python bench/m6_run.py                 # the registered run (test split)
    python bench/m6_run.py --small --seed 3  # a development run, written under bench/results/

The run reads the speed measurements of ``bench/m6_speed.py`` from
``bench/results/m6-speed.json`` when present and writes ``bench/REPORT-M6.md`` (registered run
only) and ``bench/results/m6-run.json``.
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import m6_data
import m6_eval
import numpy as np
from m6_configs import CONFIGS
from m6_systems import LatestFlag, Run, build

import revcite
from revcite import neardup

TEST_SEED = 20261204
HERE = Path(__file__).resolve().parent
SYSTEM_UNDER_TEST = "D4 layered"
FAST = "D4 layered, fast current filter (F2)"

LIMITS = {
    "page_p50_ms": 10.0,
    "page_p95_ms": 25.0,
    "plan_200_p95_ms": 500.0,
    "probe_calls": 4,
    "filter_added_p50_ms": 3.0,
    "filter_added_p95_ms": 10.0,
}
"""The absolute limits of PREREGISTRATION-M6 (section "Performance contract")."""


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=False
    ).stdout.strip()


def verdicts(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The pre-registered decision rules."""
    detection = data["detection"]
    d4 = detection[SYSTEM_UNDER_TEST]["groups"]
    overall = d4["overall"]
    sm = d4.get("bucket:small+medium", {})
    out: dict[str, dict[str, Any]] = {}
    auto, false = overall["auto_links"], overall["false_auto_links"]
    rate = false / auto if auto else 0.0
    out["auto-link"] = {
        "false_links": false,
        "auto_links": auto,
        "rate": rate,
        "wilson_high": overall["false_link_wilson_high"],
        "hard_negatives": overall["hard_negatives"],
        "pass": auto > 0
        and rate <= 0.005
        and overall["hard_negatives"] >= 400
        and overall["false_link_wilson_high"] <= 0.015,
    }
    out["detection"] = {
        "flagged_recall": overall["flagged_recall"],
        "silent_miss_rate": overall["silent_miss_rate"],
        "auto_recall_small_medium": sm.get("auto_link_recall"),
        "pass": (overall["flagged_recall"] or 0) >= 0.99
        and (overall["silent_miss_rate"] or 1) <= 0.01
        and (sm.get("auto_link_recall") or 0) >= 0.80,
    }
    answers = data["answers"]
    pooled = {name: groups["pooled"] for name, groups in answers.items()}
    d4a, d0, d1 = pooled[SYSTEM_UNDER_TEST], pooled["D0 id only"], pooled["D1 name hint (M5)"]

    def third(mine: float, baseline: float) -> bool:
        return mine <= baseline / 3 if baseline > 0 else mine == 0

    out["end-to-end"] = {
        "d4_stale": d4a["stale_undisclosed_rate"],
        "d0_stale": d0["stale_undisclosed_rate"],
        "d1_stale": d1["stale_undisclosed_rate"],
        "d4_mixing": d4a["mixing_undisclosed_rate"],
        "d0_mixing": d0["mixing_undisclosed_rate"],
        "d1_mixing": d1["mixing_undisclosed_rate"],
        "pass": third(d4a["stale_undisclosed_rate"], d0["stale_undisclosed_rate"])
        and third(d4a["stale_undisclosed_rate"], d1["stale_undisclosed_rate"])
        and third(d4a["mixing_undisclosed_rate"], d0["mixing_undisclosed_rate"])
        and third(d4a["mixing_undisclosed_rate"], d1["mixing_undisclosed_rate"]),
    }
    speed = data.get("speed")
    if isinstance(speed, dict):
        checks = speed_checks(speed)
        out["speed"] = {"checks": checks, "pass": all(c["pass"] for c in checks)}
        f2_speed = all(c["pass"] for c in checks if c["filter"] in (None, "F2"))
    else:
        out["speed"] = {"checks": [], "pass": None}
        f2_speed = None
    same = data["f2_identical"]
    out["F2"] = {
        "identical_current_answers": same,
        "speed_pass": f2_speed,
        "pass": bool(same["identical"] == same["questions"]) and bool(f2_speed),
    }
    return out


def speed_checks(speed: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for row in speed.get("detection", []):
        checks.append({"what": f"detection per page, {row['pages']} pages, {row['live']} live documents",
                       "filter": None, "value": f"median {row['page_p50_ms']:.2f} / p95 {row['page_p95_ms']:.2f} ms",
                       "limit": "10 / 25 ms", "samples": row["samples"],
                       "pass": row["page_p50_ms"] <= LIMITS["page_p50_ms"] and row["page_p95_ms"] <= LIMITS["page_p95_ms"]})  # fmt: skip
        if row["pages"] == 200 and row["live"] == 10_000:
            checks.append({"what": "plan() for 200 pages, 10,000 live documents", "filter": None,
                           "value": f"p95 {row['plan_p95_ms']:.1f} ms", "limit": "500 ms",
                           "samples": row["samples"], "pass": row["plan_p95_ms"] <= LIMITS["plan_200_p95_ms"]})  # fmt: skip
        checks.append({"what": f"probe round trips, {row['pages']} pages, {row['live']} live",
                       "filter": None, "value": f"max {row['probe_calls_max']}", "limit": "4",
                       "samples": row["samples"], "pass": row["probe_calls_max"] <= LIMITS["probe_calls"]})  # fmt: skip
    for row in speed.get("filters", []):
        checks.append({"what": f"added filter latency, {row['units']:,} units, {row['filter']}",
                       "filter": row["key"], "value": f"{row['added_p50_ms']:+.2f} / {row['added_p95_ms']:+.2f} ms",
                       "limit": "+3 / +10 ms", "samples": row["samples"],
                       "pass": row["added_p50_ms"] <= LIMITS["filter_added_p50_ms"]
                       and row["added_p95_ms"] <= LIMITS["filter_added_p95_ms"]})  # fmt: skip
    return checks


def main() -> None:
    parser = argparse.ArgumentParser(description="The M6 benchmark run")
    parser.add_argument("--seed", type=int, default=TEST_SEED)
    parser.add_argument("--small", action="store_true")
    args = parser.parse_args()
    registered = args.seed == TEST_SEED and not args.small
    started = time.perf_counter()
    corpus = m6_data.generate(args.seed, m6_data.SMALL if args.small else m6_data.Sizes())
    systems = build(corpus, CONFIGS)
    baseline = LatestFlag(corpus)
    run = Run(corpus, systems, baseline)
    run.ingest()
    all_cases = m6_eval.cases(corpus)
    detection = {system.name: m6_eval.detection(all_cases, system) for system in systems}
    questions = m6_eval.questions(corpus, args.seed)
    answers = m6_eval.Answers()
    m6_eval.answer(questions, [*systems, baseline], run.embeddings, answers)
    layered = next(system for system in systems if system.name == SYSTEM_UNDER_TEST)
    layered.fast = True
    current = [q for q in questions if q.kind == "current"]
    fast = m6_eval.Answers()
    m6_eval.answer(current, [layered], run.embeddings, fast, label=FAST)
    layered.fast = False
    full = [ids for q, ids in zip(questions, answers.hits[SYSTEM_UNDER_TEST], strict=True)
            if q.kind == "current"]  # fmt: skip
    identical = sum(a == b for a, b in zip(full, fast.hits[FAST], strict=True))
    data: dict[str, Any] = {
        "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "commit": _git("rev-parse", "--short", "HEAD"),
        "seed": args.seed,
        "registered": registered,
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "revcite": revcite.__version__,
            "neardup": neardup.VERSION,
            "detector": CONFIGS["D4"].version,
        },
        "thresholds": {name: config.thresholds() for name, config in CONFIGS.items()},
        "corpus": m6_data.stats(corpus),
        "hard_negatives": m6_data.hard_negative_count(corpus),
        "cases": {
            truth: sum(1 for c in all_cases if c.truth == truth)
            for truth in ("first upload", "hard negative", "revision", "duplicate")
        },
        "detection": detection,
        "answers": {
            name: {key: tally.rates() for key, tally in groups.items()}
            for name, groups in {**answers.tallies, **fast.tallies}.items()
        },
        "f2_identical": {"questions": len(current), "identical": identical},
        "embeddings_computed": run.embeddings.computed,
        "probe_calls": layered.store.probe_calls,
    }
    speed_file = HERE / "results" / "m6-speed.json"
    if speed_file.exists():
        data["speed"] = json.loads(speed_file.read_text(encoding="utf-8"))
    data["verdicts"] = verdicts(data)
    data["seconds"] = round(time.perf_counter() - started, 1)
    out = HERE / "results" / ("m6-run.json" if registered else f"m6-run-dev-{args.seed}.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
    report = render(data)
    target = (
        HERE / "REPORT-M6.md" if registered else HERE / "results" / f"report-m6-dev-{args.seed}.md"
    )
    target.write_text(report, encoding="utf-8")
    for name, verdict in data["verdicts"].items():
        print(
            f"{name}: {'PASS' if verdict['pass'] else 'FAIL' if verdict['pass'] is False else 'n/a'}"
        )
    print(f"wrote {target} and {out} in {data['seconds']} s")
    for system in systems:
        system.close()


def _pct(value: Any) -> str:
    return "n/a" if value is None else f"{100 * float(value):.1f}%"


def render(data: dict[str, Any]) -> str:
    lines: list[str] = []
    add = lines.append
    v = data["verdicts"]
    add("# Benchmark report (M6): is a new file a revision?\n")
    add(f"- Generated: {data['generated']} from commit `{data['commit']}`.")
    add(
        f"- Seed {data['seed']} (test split); parameters fixed in [PREREGISTRATION-M6.md](PREREGISTRATION-M6.md) before this run."
    )
    env = data["environment"]
    add(
        f"- Environment: {env['platform']}, Python {env['python']}, numpy {env['numpy']}; detector `{env['detector']}`, fingerprint `{env['neardup']}`."
    )
    add(
        "- No language model: evidence-level metrics only; embeddings from `bench/embedder.py` (hashed words and trigrams, not a trained model).\n"
    )
    add("## Verdicts\n")
    add("| Rule (pre-registered) | Result | Pass |")
    add("|---|---|---|")
    a = v["auto-link"]
    add(
        f"| Auto-link allowed: false links at most 0.5% of auto-links, at least 400 hard negatives, Wilson upper bound at most 1.5% | {a['false_links']} false of {a['auto_links']} ({_pct(a['rate'])}), upper bound {_pct(a['wilson_high'])}, {a['hard_negatives']} hard negatives | {'yes' if a['pass'] else 'no'} |"
    )
    d = v["detection"]
    add(
        f"| Detection worth keeping: flagged recall at least 99%, silent misses at most 1%, auto-link recall at least 80% on small and medium edits | flagged {_pct(d['flagged_recall'])}, silent {_pct(d['silent_miss_rate'])}, auto-link recall (small+medium) {_pct(d['auto_recall_small_medium'])} | {'yes' if d['pass'] else 'no'} |"
    )
    e = v["end-to-end"]
    add(
        f"| End to end: D4 stale and mixing rates each at most a third of D0's and D1's | stale D4 {_pct(e['d4_stale'])}, D0 {_pct(e['d0_stale'])}, D1 {_pct(e['d1_stale'])}; mixing D4 {_pct(e['d4_mixing'])}, D0 {_pct(e['d0_mixing'])}, D1 {_pct(e['d1_mixing'])} | {'yes' if e['pass'] else 'no'} |"
    )
    s = v["speed"]
    add(
        f"| Speed: every absolute limit holds | see the speed table | {'yes' if s['pass'] else 'no' if s['pass'] is False else 'not measured'} |"
    )
    f = v["F2"]
    same = f["identical_current_answers"]
    add(
        f"| F2 (two-field current filter): limits hold and current answers identical to F1 | identical on {same['identical']} of {same['questions']} current questions; speed {'pass' if f['speed_pass'] else 'fail' if f['speed_pass'] is False else 'not measured'} | {'yes' if f['pass'] else 'no'} |\n"
    )
    add("## Corpus\n")
    corpus = data["corpus"]
    add("| Property | Value |")
    add("|---|---|")
    for key, value in corpus.items():
        add(f"| {key.replace('_', ' ')} | {value} |")
    add(f"| detection cases | {data['cases']} |")
    add(f"| hard negatives | {data['hard_negatives']} |\n")
    add("## Detection (files arriving under a new document id)\n")
    add(
        "| System | Auto-links | False auto-links (Wilson 95%) | Auto-link precision | Auto-link recall | Silent misses | Flagged recall | Unsure (files / revisions) | Unsure precision |"
    )
    add("|---|---|---|---|---|---|---|---|---|")
    for name, result in data["detection"].items():
        o = result["groups"]["overall"]
        add(
            f"| {name} | {o['auto_links']} | {o['false_auto_links']} ({_pct(o['false_link_wilson_low'])} to {_pct(o['false_link_wilson_high'])}) | {_pct(o['auto_link_precision'])} | {_pct(o['auto_link_recall'])} | {_pct(o['silent_miss_rate'])} | {_pct(o['flagged_recall'])} | {_pct(o['unsure_rate_files'])} / {_pct(o['unsure_rate_revisions'])} | {_pct(o['unsure_precision'])} |"
        )
    add("")
    for title, prefix in (("edit size", "bucket:"), ("identifier condition", "identifier:"),
                          ("how the name changed", "name:"), ("format noise", "noise:")):  # fmt: skip
        add(f"### Revisions by {title}\n")
        add(
            "| System | Group | Revisions | Auto-link recall | Silent misses | Flagged recall | False auto-links |"
        )
        add("|---|---|---|---|---|---|---|")
        for name, result in data["detection"].items():
            for key, o in result["groups"].items():
                if key.startswith(prefix):
                    add(
                        f"| {name} | {key[len(prefix) :]} | {o['revisions']} | {_pct(o['auto_link_recall'])} | {_pct(o['silent_miss_rate'])} | {_pct(o['flagged_recall'])} | {o['false_auto_links']} |"
                    )
        add("")
    add("### Confusion (truth -> outcome)\n")
    add("| System | Counts |")
    add("|---|---|")
    for name, result in data["detection"].items():
        add(f"| {name} | " + "; ".join(f"{k}: {n}" for k, n in result["confusion"].items()) + " |")
    add("\n## End-to-end answers\n")
    add(
        "A disclosed conflict is a question whose returned units include a document with a pending link; it is counted apart from stale answers and mixing (undisclosed columns), and it is not a correct answer either.\n"
    )
    add(
        "| System | Group | Questions | Stale (all) | Stale, undisclosed | Mixing (all) | Mixing, undisclosed | Disclosed conflict | Citation revision right | Value right | Answer hidden |"
    )
    add("|---|---|---|---|---|---|---|---|---|---|---|")
    for name, groups in data["answers"].items():
        for key in sorted(groups, key=lambda k: (k != "pooled", k)):
            t = groups[key]
            add(
                f"| {name} | {key} | {t['questions']} | {_pct(t['stale_answer_rate'])} | {_pct(t['stale_undisclosed_rate'])} | {_pct(t['version_mixing_rate'])} | {_pct(t['mixing_undisclosed_rate'])} | {_pct(t['disclosed_conflict_rate'])} | {_pct(t['citation_revision_right'])} | {_pct(t['value_right'])} | {_pct(t['answer_hidden_rate'])} |"
            )
    add("\n## Speed (Qdrant server)\n")
    speed = data.get("speed")
    if isinstance(speed, dict):
        add(f"{speed.get('setup', '')}\n")
        add("| Measurement | Value | Limit | Samples | Pass |")
        add("|---|---|---|---|---|")
        for check in v["speed"]["checks"]:
            add(
                f"| {check['what']} | {check['value']} | {check['limit']} | {check['samples']} | {'yes' if check['pass'] else 'no'} |"
            )
        add("")
        for key in ("memory", "time_wait", "notes"):
            if key in speed:
                add(f"- {key.replace('_', ' ')}: {speed[key]}")
    else:
        add("Not measured in this run.")
    add("\n## Thresholds used (frozen before the run)\n")
    add("```json")
    add(json.dumps(data["thresholds"], indent=2))
    add("```")
    add(
        f"\nRun time {data['seconds']} s; {data['embeddings_computed']} distinct chunk embeddings; {data['probe_calls']} probe calls by D4."
    )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
