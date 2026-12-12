# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Follow-up to the registered M6 run, after the owner's review (post-hoc, 4 December 2026).

The review found that the recommended setting, automatic links off (revcite's default
since the review), was never benchmarked. This run replays the registered test split (seed
20261204, already run and analysed) through:

- the registered systems, exactly as registered: their numbers must equal
  ``bench/results/m6-run.json`` (the reproduction check);
- D4 with automatic links off (``LayeredOff``), with D4's frozen thresholds;
- on VersionQA-Software, when the data is present locally: D4, and D4 with links off.

It applies the registered decision rules 1 to 3 to D4 with links off, and reports the review queue
by ground truth, the answers by family history, and an arithmetic what-if on the share of
look-alike documents. The plan was committed before the run: ``bench/PLAN-M6-FOLLOWUP.md``.

Usage: ``python bench/m6_followup.py`` (writes ``bench/results/m6-followup.json`` and
``bench/REPORT-M6-FOLLOWUP.md``).
"""

from __future__ import annotations

import argparse
import json
import platform
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import m6_data
import m6_eval
import numpy as np
from m6_configs import CONFIGS
from m6_run import FAST, SYSTEM_UNDER_TEST, TEST_SEED, _git, _pct, verdicts
from m6_systems import Embeddings, LatestFlag, LayeredOff, Run, System, build

import revcite

HERE = Path(__file__).resolve().parent
OFF = LayeredOff.name
D0, D1, D5 = "D0 id only", "D1 name hint (M5)", "D5 oracle"
TRUTHS = ("revision", "duplicate", "hard negative", "first upload")
"""Ground-truth classes of the detection cases (``duplicate``: a copy of a family's file)."""
WHAT_IF_SHARES = (0.0, 0.10)
"""Look-alike shares among files under a new id for the what-if; the test's own share is added."""
STRATA = ("renamed in its history", "look-alike group", "plain")


def _normalise(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _differences(old: Any, new: Any, path: str) -> list[str]:
    if isinstance(old, dict) and isinstance(new, dict):
        out: list[str] = []
        for key in sorted(set(old) | set(new)):
            if key not in old or key not in new:
                out.append(
                    f"{path}/{key}: only in {'this run' if key not in old else 'the registered run'}"
                )
            else:
                out += _differences(old[key], new[key], f"{path}/{key}")
        return out
    return [] if old == new else [f"{path}: registered {str(old)[:60]}, now {str(new)[:60]}"]


def reproduction(
    registered: dict[str, Any],
    detection: dict[str, Any],
    answers: dict[str, Any],
    f2: dict[str, int],
) -> dict[str, Any]:
    """Compare every registered detection and answer number with this run's."""
    diffs: list[str] = []
    for name, value in registered["detection"].items():
        diffs += _differences(value, _normalise(detection.get(name)), f"detection/{name}")
    for name, value in registered["answers"].items():
        diffs += _differences(value, _normalise(answers.get(name)), f"answers/{name}")
    diffs += _differences(registered["f2_identical"], f2, "f2_identical")
    return {
        "systems": sorted(set(registered["detection"]) | set(registered["answers"])),
        "identical": not diffs,
        "difference_count": len(diffs),
        "differences": diffs[:40],
    }


def filings(all_cases: list[m6_eval.Case], system: System) -> dict[str, int]:
    """Detection cases filed into an existing document: by an automatic link, or by a known id.

    A file whose id an earlier file of the same batch already used joins that document without any
    link. The registered column "automatic links" counts both kinds.
    """
    automatic = known = 0
    for case in all_cases:
        outcome = system.outcomes[case.spec.file_id]
        if outcome.outcome == "new_revision":
            automatic += outcome.linked_to is not None
            known += outcome.linked_to is None
    return {"automatic_links": automatic, "known_id": known}


def queue(result: dict[str, Any]) -> dict[str, Any]:
    """The unsure files of one system (its review queue), by ground truth."""
    confusion: dict[str, int] = result["confusion"]
    sizes: Counter[str] = Counter()
    queued: Counter[str] = Counter()
    for key, count in confusion.items():
        truth, outcome = key.split(" -> ")
        sizes[truth] += count
        if outcome.startswith("unsure"):
            queued[truth] += count
    files = sum(sizes.values())
    total = sum(queued.values())
    return {
        "files": total,
        "share_of_files": total / files if files else None,
        "by_truth": {truth: queued[truth] for truth in TRUTHS},
        "class_sizes": {truth: sizes[truth] for truth in TRUTHS},
        "revision_share": queued["revision"] / total if total else None,
        "rate_by_class": {
            truth: queued[truth] / sizes[truth] if sizes[truth] else 0.0 for truth in TRUTHS
        },
    }


def what_if(q: dict[str, Any], share: float) -> dict[str, float | None]:
    """Arithmetic, not a measurement: the queue if look-alikes were ``share`` of the files.

    The other classes keep their test proportions, and every class keeps its measured queue rate.
    """
    sizes: dict[str, int] = q["class_sizes"]
    rates: dict[str, float] = q["rate_by_class"]
    files = sum(sizes.values())
    rest = sum(n for truth, n in sizes.items() if truth != "hard negative")
    scaled = {
        truth: share * files if truth == "hard negative" else (1 - share) * files * n / rest
        for truth, n in sizes.items()
    }
    queued = {truth: rates[truth] * scaled[truth] for truth in sizes}
    total = sum(queued.values())
    return {
        "lookalike_share": share,
        "queue_share": total / files if files else None,
        "revision_share": queued["revision"] / total if total else None,
    }


def versionqa() -> dict[str, Any] | None:
    """D4, and D4 with links off, on VersionQA-Software (None without the local data)."""
    try:
        import m6_versionqa
    except ImportError:
        return None
    if not m6_versionqa.DATA.exists():
        return None
    versions = m6_versionqa.load()
    embeddings = Embeddings()
    on = _normalise(m6_versionqa.run_system("D4", versions, embeddings))
    off = _normalise(m6_versionqa.run_system("D4", versions, embeddings, auto_link=False))
    saved = HERE / "results" / "m6-versionqa.json"
    registered = json.loads(saved.read_text(encoding="utf-8")).get("D4") if saved.exists() else None
    return {
        "D4": on,
        OFF: off,
        "D4_reproduced": None if registered is None else registered == on,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="The M6 follow-up run (post-hoc)")
    parser.add_argument("--seed", type=int, default=TEST_SEED)
    parser.add_argument("--small", action="store_true", help="a development run on a small corpus")
    args = parser.parse_args()
    followup = args.seed == TEST_SEED and not args.small
    started = time.perf_counter()
    corpus = m6_data.generate(args.seed, m6_data.SMALL if args.small else m6_data.Sizes())
    systems = build(corpus, CONFIGS)
    off = LayeredOff(corpus, CONFIGS["D4"])
    everyone: list[System] = [*systems, off]
    baseline = LatestFlag(corpus)
    run = Run(corpus, everyone, baseline)
    run.ingest()
    all_cases = m6_eval.cases(corpus)
    detection = {system.name: m6_eval.detection(all_cases, system) for system in everyone}
    questions = m6_eval.questions(corpus, args.seed)
    answers = m6_eval.Answers()
    m6_eval.answer(questions, [*everyone, baseline], run.embeddings, answers)
    layered = next(system for system in systems if system.name == SYSTEM_UNDER_TEST)
    layered.fast = True
    current = [q for q in questions if q.kind == "current"]
    fast = m6_eval.Answers()
    m6_eval.answer(current, [layered], run.embeddings, fast, label=FAST)
    layered.fast = False
    full = [ids for q, ids in zip(questions, answers.hits[SYSTEM_UNDER_TEST], strict=True)
            if q.kind == "current"]  # fmt: skip
    f2 = {"questions": len(current),
          "identical": sum(a == b for a, b in zip(full, fast.hits[FAST], strict=True))}  # fmt: skip
    answer_rates = {
        name: {key: tally.rates() for key, tally in groups.items()}
        for name, groups in {**answers.tallies, **fast.tallies}.items()
    }
    registered = json.loads((HERE / "results" / "m6-run.json").read_text(encoding="utf-8"))
    swapped = {
        "detection": {SYSTEM_UNDER_TEST: detection[OFF]},
        "answers": {
            SYSTEM_UNDER_TEST: answer_rates[OFF],
            D0: answer_rates[D0],
            D1: answer_rates[D1],
        },
        "f2_identical": f2,
    }
    rules_off = verdicts(swapped)
    detecting = [system for system in everyone if system.detect]
    data: dict[str, Any] = {
        "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "commit": _git("rev-parse", "--short", "HEAD"),
        "seed": args.seed,
        "followup": followup,
        "environment": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "revcite": revcite.__version__,
            "detector": CONFIGS["D4"].version,
        },
        "reproduction": reproduction(registered, detection, answer_rates, f2) if followup else None,
        "registered_verdicts": registered["verdicts"],
        "rules_links_off": {
            key: rules_off[key] for key in ("auto-link", "detection", "end-to-end")
        },
        "detection": _normalise(detection),
        "filings": {system.name: filings(all_cases, system) for system in everyone},
        "answers": _normalise(answer_rates),
        "queue": {system.name: queue(_normalise(detection[system.name])) for system in detecting},
        "pending_links_open": {
            system.name: len(system.registry.pending_links()) for system in detecting
        },
    }
    data["what_if"] = {
        name: [
            what_if(q, share)
            for share in (
                *WHAT_IF_SHARES,
                q["class_sizes"]["hard negative"] / sum(q["class_sizes"].values()),
            )
        ]
        for name, q in data["queue"].items()
        if name in (SYSTEM_UNDER_TEST, OFF)
    }
    data["versionqa"] = versionqa() if followup else None
    data["seconds"] = round(time.perf_counter() - started, 1)
    name = "m6-followup.json" if followup else f"m6-followup-dev-{args.seed}.json"
    out = HERE / "results" / name
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
    target = (
        HERE / "REPORT-M6-FOLLOWUP.md"
        if followup
        else HERE / "results" / f"report-m6-followup-dev-{args.seed}.md"
    )
    target.write_text(render(data), encoding="utf-8")
    rep = data["reproduction"] or {"identical": None, "difference_count": None}
    print(f"reproduced: {rep['identical']} "
          f"({rep['difference_count']} differences)")  # fmt: skip
    for name, rule in data["rules_links_off"].items():
        print(f"{name} (links off): {'PASS' if rule['pass'] else 'FAIL'}")
    print(f"wrote {target} and {out} in {data['seconds']} s")
    for system in everyone:
        system.close()


def _overall(data: dict[str, Any], name: str) -> dict[str, Any]:
    result: dict[str, Any] = data["detection"][name]["groups"]["overall"]
    return result


def render(data: dict[str, Any]) -> str:
    """The follow-up report, in plain language."""
    lines: list[str] = []
    add = lines.append
    rep = data["reproduction"]
    reg, off_rules = data["registered_verdicts"], data["rules_links_off"]
    add("# Follow-up run (M6): D4 with automatic links off\n")
    add(
        f"- Generated: {data['generated']} from commit `{data['commit']}`. The plan was committed before this run: [PLAN-M6-FOLLOWUP.md](PLAN-M6-FOLLOWUP.md)."
    )
    add(
        (
            f"- **Post-hoc evidence.** Seed {data['seed']} is the registered test split, already run and analysed on 3 December 2026."
            if data["followup"]
            else f"- **Development run** on seed {data['seed']}, not the test split."
        )
        + f" Nothing was tuned: same data, same questions, same frozen thresholds (detector `{data['environment']['detector']}`). The only change is `auto_link=False`, revcite's default since the owner's review."
    )
    add(
        "- Not run again: speed and F2. `auto_link` changes only the final decision, not the work measured."
    )
    add(
        "- No language model: the measures are on the retrieved evidence, as in the registered run.\n"
    )
    add("## 1. Reproduction of the registered run\n")
    if rep is None:
        add("Not checked: a development run on another seed or a small corpus.\n")
    elif rep["identical"]:
        add(
            f"Every registered detection and answer number of the {len(rep['systems'])} registered systems and filters, and the F1/F2 comparison, came out identical to `bench/results/m6-run.json`. The default change did not touch the registered systems.\n"
        )
    else:
        add(
            f"**{rep['difference_count']} registered numbers differ** from `bench/results/m6-run.json`, so the numbers below are suspect. First differences:\n"
        )
        for diff in rep["differences"]:
            add(f"- `{diff}`")
        add("")
    add("## 2. The registered rules, applied to D4 with automatic links off\n")
    add("| Rule (pre-registered) | D4, registered | D4, automatic links off |")
    add("|---|---|---|")
    a = reg["auto-link"]
    add(
        f"| 1. Automatic linking allowed | {a['false_links']} false of {a['auto_links']} ({_pct(a['rate'])}): killed | {data['filings'][OFF]['automatic_links']} automatic links: not applicable |"
    )
    d, do = reg["detection"], off_rules["detection"]
    add(
        f"| 2. Detection worth keeping (flagged at least 99%, silent misses at most 1%, auto-link recall at least 80% on small and medium edits) | {_pct(d['flagged_recall'])}, {_pct(d['silent_miss_rate'])}, {_pct(d['auto_recall_small_medium'])}: fail | {_pct(do['flagged_recall'])}, {_pct(do['silent_miss_rate'])}, {_pct(do['auto_recall_small_medium'])}: {'pass' if do['pass'] else 'fail'} (auto-link recall is 0% by construction) |"
    )
    e, eo = reg["end-to-end"], off_rules["end-to-end"]
    add(
        f"| 3. End to end (undisclosed stale and mixing at most a third of D0's and D1's) | stale {_pct(e['d4_stale'])}, mixing {_pct(e['d4_mixing'])}: pass | stale {_pct(eo['d4_stale'])}, mixing {_pct(eo['d4_mixing'])}: {'pass' if eo['pass'] else 'fail'} |\n"
    )
    add("## 3. Detection: files arriving under a new document id\n")
    add(
        "| System | Filed by an automatic link | Filed by a known id | False links | Silent misses | Flagged recall | Unsure: files / revisions |"
    )
    add("|---|---|---|---|---|---|---|")
    for name in (D0, D1, SYSTEM_UNDER_TEST, OFF, D5):
        o = _overall(data, name)
        fl = data["filings"][name]
        add(
            f"| {name} | {fl['automatic_links']} | {fl['known_id']} | {o['false_auto_links']} | {_pct(o['silent_miss_rate'])} | {_pct(o['flagged_recall'])} | {_pct(o['unsure_rate_files'])} / {_pct(o['unsure_rate_revisions'])} |"
        )
    add("")
    add(
        "- **Filed by a known id:** the file's id was already used by an earlier file of the same batch, so it joined that document without any link. The registered tables count these files as automatic links too, so D4's 212 there are the sum of both columns. For D1 and D5 the first column holds the file-name hint's and the oracle's filings.\n"
    )
    add("## 4. The review queue (unsure files, which nobody reviews in the benchmark)\n")
    add(
        "Each unsure file is registered as its own document with pending links. The queue is counted at the end of the run, by the ground truth of each file.\n"
    )
    add(
        "| System | Queued files | Share of new-id files | Revisions | Copies | Look-alikes | First uploads | Share that are revisions | Pending links open |"
    )
    add("|---|---|---|---|---|---|---|---|---|")
    for name, q in data["queue"].items():
        t = q["by_truth"]
        add(
            f"| {name} | {q['files']} | {_pct(q['share_of_files'])} | {t['revision']} | {t['duplicate']} | {t['hard negative']} | {t['first upload']} | {_pct(q['revision_share'])} | {data['pending_links_open'][name]} |"
        )
    add("")
    add(
        "**What-if (arithmetic on the measured rates, not a measurement).** The test corpus is heavy on look-alike documents. If look-alikes made up a smaller share of the files arriving under a new id, with the other classes in their test proportions and every class at its measured queue rate:\n"
    )
    add(
        "| System | Look-alike share | Queued share of new-id files | Share of the queue that are revisions |"
    )
    add("|---|---|---|---|")
    for name, rows in data["what_if"].items():
        for row in rows:
            add(
                f"| {name} | {_pct(row['lookalike_share'])} | {_pct(row['queue_share'])} | {_pct(row['revision_share'])} |"
            )
    add("")
    add(
        "The last row of each system is the test's own share, so it repeats the measured queue. The rates would not stay fixed in reality: fewer siblings in force would also mean fewer close candidates.\n"
    )
    add("## 5. Answers\n")
    add(
        "Terms, as registered: **stale** means the first hit about the fact comes from another revision with another value; **mixing** means two or more revisions in the top 5; **disclosed** means a pending pair is among the hits, so the answer says that two versions may be involved; **undisclosed** counts stale or mixed answers without such a disclosure.\n"
    )
    add(
        "| System | Questions | Stale, all answers | Stale, undisclosed | Mixing, all answers | Mixing, undisclosed | Disclosed | Citation revision right | Value right |"
    )
    add("|---|---|---|---|---|---|---|---|---|")
    for name in (D0, D1, SYSTEM_UNDER_TEST, OFF, D5):
        p = data["answers"][name]["pooled"]
        add(
            f"| {name} | {p['questions']:,} | {_pct(p['stale_answer_rate'])} | {_pct(p['stale_undisclosed_rate'])} | {_pct(p['version_mixing_rate'])} | {_pct(p['mixing_undisclosed_rate'])} | {_pct(p['disclosed_conflict_rate'])} | {_pct(p['citation_revision_right'])} | {_pct(p['value_right'])} |"
        )
    add("")
    add("### By family history (current questions)\n")
    add("- **Renamed in its history:** the family has at least one revision under a new name.")
    add("- **Look-alike group:** no rename, but sibling documents made from one template exist.")
    add("- **Plain:** neither.\n")
    add(
        "| Family history | Questions | D0: stale / mixing | D4: stale / mixing / disclosed | D4, links off: stale / mixing / disclosed |"
    )
    add("|---|---|---|---|---|")
    for stratum in STRATA:
        key = f"current: {stratum}"
        z = data["answers"][D0][key]
        f = data["answers"][SYSTEM_UNDER_TEST][key]
        g = data["answers"][OFF][key]
        add(
            f"| {stratum} | {z['questions']} | {_pct(z['stale_answer_rate'])} / {_pct(z['version_mixing_rate'])} | {_pct(f['stale_answer_rate'])} / {_pct(f['version_mixing_rate'])} / {_pct(f['disclosed_conflict_rate'])} | {_pct(g['stale_answer_rate'])} / {_pct(g['version_mixing_rate'])} / {_pct(g['disclosed_conflict_rate'])} |"
        )
    add("")
    vqa = data["versionqa"]
    add("## 6. Secondary check on real text: VersionQA-Software\n")
    if vqa is None:
        add("Not run: a development run, or the local copy of the data is missing.\n")
    else:
        add(
            "882 versions of 50 documents, each version under its own path (setup of the pre-registration, section 9). Detection outcomes of the later versions:\n"
        )
        add(
            "| System | Linked, right | Linked, wrong | Pending, right | Pending, other | New document | First versions not filed as new | Version mixing | Newest-version share of hits |"
        )
        add("|---|---|---|---|---|---|---|---|---|")
        for name in ("D4", OFF):
            r = vqa[name]
            later: Counter[str] = Counter()
            first_odd = 0
            for group, counts in r["detection"].items():
                if group.endswith("later version"):
                    later.update(counts)
                else:
                    first_odd += sum(n for k, n in counts.items() if k != "new_document")
            add(
                f"| {'D4 layered' if name == 'D4' else name} | {later['linked-right']} | {later['linked-wrong']} | {later['unsure-right']} | {later['unsure-other']} | {later['new_document']} | {first_odd} | {_pct(r['version_mixing_rate'])} | {_pct(r['newest_version_share_of_hits'])} |"
            )
        add("")
        reproduced = vqa["D4_reproduced"]
        add(
            f"D4's numbers {'equal' if reproduced else 'differ from' if reproduced is False else 'were not compared with'} the registered secondary check (`bench/results/m6-versionqa.json`).\n"
        )
    add(f"Run time: {data['seconds']} s.")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
