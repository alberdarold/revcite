# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Run the M5 benchmark and write ``bench/REPORT.md`` and a JSON file of the results.

Usage::

    uv run python bench/run.py                       # quality scenarios only (offline)
    uv run python bench/run.py --qdrant-url http://127.0.0.1:6333 --container revcite-qdrant-test

The quality scenarios need no network, no model and no server. The latency and storage parts need a
Qdrant server: start one with ``docker run -d --rm --pull=never --name revcite-qdrant-test
-p 127.0.0.1:6333:6333 -p 127.0.0.1:6334:6334 qdrant/qdrant:v1.20.3``. The parameters of the
registered run are fixed in ``bench/PREREGISTRATION.md``.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import scenarios
import workload

HERE = Path(__file__).resolve().parent
REGISTERED_SEED = 20261203
REGISTERED_DOCUMENTS = 200
SYSTEM_ORDER = (
    "B0 naive overwrite",
    "B1 wipe and re-index",
    "B2 keep all",
    "B3 latest-only flag",
    "R revcite",
    "R revcite (hint ignored)",
)
SCENARIOS = {
    "S1": "Steady state, current questions",
    "S2": "Renamed files (identity drift), current questions",
    "S5-future": "A newer revision released but not yet in force, current questions",
    "S5-backdated": "Backdated revisions, questions about the backdated gap",
    "S6-valid": "As of a date, valid time",
    "S6-recorded": "As of a date, recorded time",
    "S6-revision": "A named revision",
    "S8": "Withdrawn documents",
}


def _git(*args: str) -> str:
    result = subprocess.run(["git", *args], capture_output=True, text=True, check=False, cwd=HERE)
    return result.stdout.strip()


def _docker_image(container: str | None) -> str | None:
    if container is None:
        return None
    result = subprocess.run(
        ["docker", "inspect", "--format", "{{.Image}}", container],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    return result.stdout.strip() or None


def corpus_stats(load: workload.Workload) -> dict[str, int]:
    revisions = [rev for doc in load.documents for rev in doc.revisions]
    return {
        "documents": len(load.documents),
        "revisions": len(revisions),
        "units": sum(len(rev.chunks) for rev in revisions),
        "future_dated_revisions": sum(rev.valid_from > rev.released_at for rev in revisions),
        "backdated_revisions": sum(rev.valid_from < rev.released_at for rev in revisions),
        "renamed_revisions": sum(rev.drift for rev in revisions),
        "cosmetic_revisions": sum(rev.cosmetic for rev in revisions),
        "withdrawn_documents": sum(doc.withdrawn_at is not None for doc in load.documents),
        "documents_with_a_pending_revision": sum(
            doc.revisions[-1].valid_from > workload.NOW for doc in load.documents
        ),
        "questions": len(load.questions),
        "change_questions": len(load.change_questions),
    }


def verdict(results: scenarios.Results, latency: dict[str, object] | None) -> dict[str, object]:
    """The pre-registered go / kill rule."""
    base = scenarios.pooled(results, "B3 latest-only flag")
    mine = scenarios.pooled(results, "R revcite")

    def reduction(metric: str) -> float | None:
        return None if base[metric] == 0 else 1 - mine[metric] / base[metric]

    stale = reduction("stale_answer_rate")
    mixing = reduction("version_mixing_rate")
    quality_go = any(value is not None and value >= 0.30 for value in (stale, mixing))
    overhead: dict[str, float] | None = None
    latency_go: bool | None = None
    if latency is not None:
        sizes = latency["sizes"]
        assert isinstance(sizes, dict)
        largest = sizes[str(max(int(size) for size in sizes))]["latency"]
        overhead = {
            quantile: largest["revcite current"][f"{quantile}_ms"]
            / largest["latest-only flag"][f"{quantile}_ms"]
            - 1
            for quantile in ("p50", "p95")
        }
        latency_go = all(value < 0.10 for value in overhead.values())
    go = quality_go and latency_go is True
    return {
        "stale_answer_reduction": stale,
        "version_mixing_reduction": mixing,
        "quality_criterion_met": quality_go,
        "latency_overhead_vs_flag": overhead,
        "latency_criterion_met": latency_go,
        "decision": "GO" if go else ("INCOMPLETE" if latency_go is None else "KILL"),
    }


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def render(data: dict[str, object]) -> str:
    """The report, entirely from the results."""
    results = data["results"]
    assert isinstance(results, dict)
    lines = [
        "# Benchmark report (M5)",
        "",
        f"- Generated: {data['generated']} from commit `{data['commit']}`.",
        f"- Seed {data['seed']}, {data['documents']} documents; parameters fixed in "
        "[PREREGISTRATION.md](PREREGISTRATION.md) before this run.",
        f"- Environment: {data['environment']}.",
        "- Retrieval-level metrics only (no language model); k = 5.",
        "",
        "## Verdict",
        "",
    ]
    ver = data["verdict"]
    assert isinstance(ver, dict)
    lines += [
        "| Criterion (pre-registered) | Result | Met |",
        "|---|---|---|",
        f"| Pooled stale-answer rate at least 30% lower than B3 | {_pct(ver['stale_answer_reduction'])} lower | "
        f"{'yes' if (ver['stale_answer_reduction'] or 0) >= 0.30 else 'no'} |",
        f"| or pooled version-mixing rate at least 30% lower than B3 | {_pct(ver['version_mixing_reduction'])} lower | "
        f"{'yes' if (ver['version_mixing_reduction'] or 0) >= 0.30 else 'no'} |",
    ]
    overhead = ver["latency_overhead_vs_flag"]
    if isinstance(overhead, dict):
        lines.append(
            f"| Filter latency overhead under 10% (p50 / p95, against the flag, largest size) | "
            f"{_pct(overhead['p50'])} / {_pct(overhead['p95'])} | {'yes' if ver['latency_criterion_met'] else 'no'} |"
        )
    else:
        lines.append("| Filter latency overhead under 10% | not measured | n/a |")
    lines += ["", f"**Decision: {ver['decision']}.**", ""]

    lines += ["## Corpus", "", "| Property | Value |", "|---|---|"]
    corpus = data["corpus"]
    assert isinstance(corpus, dict)
    lines += [f"| {key.replace('_', ' ')} | {value} |" for key, value in corpus.items()]

    retrieval = results["retrieval"]
    assert isinstance(retrieval, dict)
    lines += ["", "## Results per scenario", ""]
    for scenario, title in SCENARIOS.items():
        by_system = retrieval.get(scenario)
        if not by_system:
            continue
        n = next(iter(by_system.values()))["questions"]
        lines += [
            f"### {scenario}: {title} ({n} questions)",
            "",
            "| System | Stale answers | Version mixing | Citation revision right | Value right | Stale, changed facts |",
            "|---|---|---|---|---|---|",
        ]
        for system in SYSTEM_ORDER:
            r = by_system.get(system)
            if r is None:
                continue
            lines.append(
                f"| {system} | {_pct(r['stale_answer_rate'])} | {_pct(r['version_mixing_rate'])} | "
                f"{_pct(r['citation_version_accuracy'])} | {_pct(r['value_accuracy'])} | "
                f"{_pct(r['stale_rate_on_changed_facts'])} ({r['changed_fact_questions']}) |"
            )
        lines.append("")
    pooled = results["pooled"]
    assert isinstance(pooled, dict)
    lines += [
        "### Pooled (all scenarios above)",
        "",
        "| System | Questions | Stale answers | Version mixing | Citation revision right | Value right |",
        "|---|---|---|---|---|---|",
    ]
    for system in SYSTEM_ORDER:
        r = pooled[system]
        lines.append(
            f"| {system} | {r['questions']} | {_pct(r['stale_answer_rate'])} | {_pct(r['version_mixing_rate'])} | "
            f"{_pct(r['citation_version_accuracy'])} | {_pct(r['value_accuracy'])} |"
        )
    changes = results["changes"]
    assert isinstance(changes, dict)
    lines += [
        "",
        "## S7: change questions",
        "",
        "Which facts changed between two consecutive revisions; precision and recall over all facts.",
        "",
        "| System | Questions | Precision | Recall | Could not answer |",
        "|---|---|---|---|---|",
    ]
    for system in SYSTEM_ORDER:
        c = changes[system]
        lines.append(
            f"| {system} | {c['questions']} | {_pct(c['precision'])} | {_pct(c['recall'])} | {c['unsupported']} |"
        )
    availability = results["availability"]
    windows = results["windows"]
    assert isinstance(availability, dict)
    assert isinstance(windows, dict)
    states = ("one revision, complete", "one revision, partial", "zero", "two or more revisions")
    lines += [
        "",
        "## S3: a replace in flight",
        "",
        "A probe after every store operation of the traced updates (and once more when the update has "
        "returned) asks what a current question could see of the document.",
        "",
        "| System | Probes | " + " | ".join(states) + " | Bad windows (longest, in probes) |",
        "|---|---|" + "---|" * len(states) + "---|",
    ]
    for system in SYSTEM_ORDER:
        counts = availability.get(system, {})
        total = sum(counts.values()) or 1
        runs = windows.get(system, [])
        lines.append(
            f"| {system} | {sum(counts.values())} | "
            + " | ".join(_pct(counts.get(state, 0) / total) for state in states)
            + f" | {len(runs)} ({max(runs) if runs else 0}) |"
        )
    failure = results["failure"]
    assert isinstance(failure, dict)
    outcomes = (
        "previous revision, complete",
        "new revision, complete",
        "one revision, partial",
        "zero",
        "two or more revisions",
    )
    lines += [
        "",
        "## S4: an update that fails part-way",
        "",
        "The store fails after half of the new revision's write calls. What does a current question see?",
        "",
        "| System | Updates | " + " | ".join(outcomes) + " |",
        "|---|---|" + "---|" * len(outcomes),
    ]
    for system in SYSTEM_ORDER:
        counts = failure.get(system, {})
        total = sum(counts.values()) or 1
        lines.append(
            f"| {system} | {sum(counts.values())} | "
            + " | ".join(_pct(counts.get(o, 0) / total) for o in outcomes)
            + " |"
        )
    cost = results["cost"]
    assert isinstance(cost, dict)
    lines += [
        "",
        "## Update cost (store operations per revision update)",
        "",
        "| System | Write calls | Points written | Points updated | Points deleted | Payload KiB | Points kept |",
        "|---|---|---|---|---|---|---|",
    ]
    for system in SYSTEM_ORDER:
        c = cost[system]
        lines.append(
            f"| {system} | {c['write_calls_per_update']:.1f} | {c['points_written_per_update']:.1f} | "
            f"{c['points_updated_per_update']:.1f} | {c['points_deleted_per_update']:.1f} | "
            f"{c['payload_kib_per_update']:.1f} | {c['points_stored']} |"
        )
    latency = data.get("latency")
    lines += ["", "## Filter latency on a Qdrant server", ""]
    if isinstance(latency, dict):
        lines += [
            f"Qdrant {latency['server']}, single node in Docker, one gRPC connection for the whole run; "
            f"host sockets in TIME_WAIT before and after: {latency['time_wait_sockets']}.",
            "",
            "| Units | Filter | p50 ms | p95 ms | Queries |",
            "|---|---|---|---|---|",
        ]
        for size, entry in latency["sizes"].items():
            for name, values in entry["latency"].items():
                lines.append(
                    f"| {int(size):,} | {name} | {values['p50_ms']:.2f} | {values['p95_ms']:.2f} | {values['n']} |"
                )
        for size, entry in latency["sizes"].items():
            if entry.get("updates"):
                lines += [
                    "",
                    f"Update wall time (one document, ten units, {int(size):,}-unit collection):",
                    "",
                    "| Method | p50 ms | p95 ms | Updates |",
                    "|---|---|---|---|",
                ]
                for name, values in entry["updates"].items():
                    lines.append(
                        f"| {name} | {values['p50_ms']:.2f} | {values['p95_ms']:.2f} | {values['n']} |"
                    )
    else:
        lines.append("Not measured in this run.")
    storage = data.get("storage")
    lines += ["", "## Storage per page per revision (page-image collections)", ""]
    lines.append(str(storage) if storage else "Not measured in this run.")
    lines += [
        "",
        "## Deviations from the plan, threats to validity",
        "",
        "See [PREREGISTRATION.md](PREREGISTRATION.md).",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seed", type=int, default=REGISTERED_SEED)
    parser.add_argument("--documents", type=int, default=REGISTERED_DOCUMENTS)
    parser.add_argument("--qdrant-url", help="a Qdrant server for the latency part")
    parser.add_argument("--sizes", default="10000,100000", help="collection sizes for latency")
    parser.add_argument("--rounds", type=int, default=300)
    parser.add_argument("--container", help="the Qdrant container, for the image digest")
    parser.add_argument("--storage", help="text of the storage measurement to include")
    parser.add_argument("--out", type=Path, default=HERE / "results")
    parser.add_argument("--report", type=Path, default=HERE / "REPORT.md")
    args = parser.parse_args()

    started = time.perf_counter()
    load = workload.generate(args.seed, args.documents)
    workload.questions(load, args.seed)
    results = scenarios.run(load)
    quality_seconds = time.perf_counter() - started
    latency = None
    if args.qdrant_url:
        import latency as latency_module

        sizes = [int(size) for size in args.sizes.split(",")]
        latency = latency_module.run(args.qdrant_url, sizes, args.rounds, 30, args.seed)
    data: dict[str, object] = {
        "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "commit": _git("rev-parse", "--short", "HEAD")
        + (" (with local changes)" if _git("status", "--porcelain") else ""),
        "seed": args.seed,
        "documents": args.documents,
        "environment": (
            f"{platform.platform()}, Python {sys.version.split()[0]}, numpy "
            f"{importlib.metadata.version('numpy')}, qdrant-client {importlib.metadata.version('qdrant-client')}"
            + (f", Qdrant image {_docker_image(args.container)}" if args.container else "")
        ),
        "quality_seconds": round(quality_seconds, 1),
        "corpus": corpus_stats(load),
        "results": {
            "retrieval": {
                s: {name: t.rates() for name, t in by.items()}
                for s, by in results.retrieval.items()
            },
            "pooled": {name: scenarios.pooled(results, name) for name in SYSTEM_ORDER},
            "changes": results.changes,
            "availability": {name: dict(c) for name, c in results.availability.items()},
            "windows": results.windows,
            "failure": {name: dict(c) for name, c in results.failure.items()},
            "cost": results.cost,
        },
        "latency": latency,
        "storage": args.storage,
        "verdict": verdict(results, latency),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"m5-seed{args.seed}-docs{args.documents}"
    (args.out / f"{stem}.json").write_text(
        json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8"
    )
    args.report.write_text(render(data) + "\n", encoding="utf-8")
    print(f"quality scenarios: {quality_seconds:.1f} s; decision: {data['verdict']['decision']}")  # type: ignore[index]
    print(f"wrote {args.report} and {args.out / (stem + '.json')}")


if __name__ == "__main__":
    main()
