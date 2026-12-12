# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""``revcite-judge``: rank a review queue, test a model setup, report what deciders decided.

``rank`` and ``report`` only read the registry. ``check`` asks each configured model about one
made-up pair; the cloud model only if the settings enable it. Deciding links is a Python call
(:func:`revcite_judge.chain.decide_links`), because the command line has no access to the text of
the documents.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

from revcite import LinkState, Registry
from revcite.judging import DocSide, LinkJudge, PairView, rank_queue
from revcite_judge.baselines import LayerScore, QueueOrder
from revcite_judge.classical import LogisticJudge
from revcite_judge.models import Model, ModelError, SettingsError
from revcite_judge.questions import question, read_answer
from revcite_judge.settings import Settings

__all__ = ["main"]


def _judge(name: str, model: Path | None) -> LinkJudge:
    if name == "j0":
        return QueueOrder()
    if name == "j1":
        return LayerScore()
    if model is None:
        raise SystemExit("--model is needed for j2a (a file written by LogisticJudge.to_json)")
    return LogisticJudge.from_json(model.read_text(encoding="utf-8"))


_EXAMPLE = PairView(
    "example",
    "example",
    DocSide(
        "pump-inspection-a.pdf",
        "Inspection of the P-100 pump",
        "SPEC-104",
        "A",
        ("SPEC-104 Revision A. Inspection of the P-100 pump.", "Tighten the cover to 12 Nm."),
    ),
    DocSide(
        "pump-inspection-b.pdf",
        "Inspection of the P-100 pump",
        "SPEC-104",
        "B",
        ("SPEC-104 Revision B. Inspection of the P-100 pump.", "Tighten the cover to 14 Nm."),
    ),
    {"doc_number": "agree", "revision": "newer", "text_score": 0.96, "vector_score": 0.98},
)
"""The made-up pair of ``check``. A working model answers REVISION."""


def _check_slot(slot: str, make: Callable[[], Model | None], *, excerpts: bool) -> bool:
    """Ask one slot's model and print what happened."""
    try:
        model = make()
        if model is None:
            print(f"{slot}: not set")
            return True
        started = time.perf_counter()
        reply = model.ask(question(_EXAMPLE, excerpts=excerpts))
        seconds = time.perf_counter() - started
    except (ModelError, SettingsError) as error:
        print(f"{slot}: FAILED, {error}")
        return False
    answer = read_answer(reply.text)
    sure = "not given" if reply.confidence is None else f"{reply.confidence:.3f}"
    where = "stays on this machine" if model.egress is False else "LEAVES this machine"
    said = "no readable answer" if answer is None else answer.value.upper()
    print(f"{slot}: {model.name}: {said} (REVISION expected) in {seconds:.1f} s")
    print(f"  confidence: {sure}; text {where}")
    return answer is not None


def _check(config: Path) -> int:
    try:
        settings = Settings.from_toml(config)
    except (SettingsError, OSError) as error:
        print(f"settings: {error}")
        return 1
    print(f"mode: {settings.mode}")
    good = _check_slot("local", settings.local_model, excerpts=True)
    if settings.cloud.enabled:
        with_text = settings.cloud.content == "excerpts"
        good = _check_slot("cloud", settings.cloud_model, excerpts=with_text) and good
    else:
        print("cloud: off, no client made")
    return 0 if good else 1


def _report(args: argparse.Namespace) -> int:
    """The latest decision about each link, and what became of the link."""
    with Registry.open(args.registry, create=False) as registry:
        records = registry.link_decisions(namespace=args.namespace)
        latest = {r.decision.link_id: r for r in records}
        rows = []
        for link_id, record in latest.items():
            link = registry.link(link_id)
            rows.append(
                {
                    **record.to_dict(),
                    "newer": link.newer,
                    "older": link.older,
                    "state": link.state.value,
                }
            )
    if args.json:
        sys.stdout.write("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
        return 0
    waiting = [row for row in rows if row["state"] == LinkState.PENDING.value]
    titles = {
        "revision": "would be linked as new revisions",
        "different": "would be closed as different documents",
        "unsure": "unsure, both documents stay in force",
    }
    print(f"{len(rows)} pairs judged, {len(waiting)} of them still pending")
    setups = [record.decision.decider.split("+")[0] for record in records]
    earlier = sum(str(row["decider"]).split("+")[0] != setups[-1] for row in waiting)
    if earlier:
        print(
            f"{earlier} of them were judged by an earlier setup: other rules, another model, or "
            "another least confidence than the last decision"
        )
    for verdict, title in titles.items():
        chosen = [row for row in waiting if row["verdict"] == verdict]
        print(f"\n{len(chosen)} {title}")
        reasons = Counter(str(row["reason"]) for row in chosen if row["reason"])
        for reason, count in reasons.most_common():
            print(f"  {count} {reason}")
        if args.pairs:
            for row in chosen:
                print(f"  - {row['newer']}  <-  {row['older']}")
    sent = sum(record.decision.egress for record in records)
    print(f"\n{sent} decisions for which text left this machine")
    for name, count in Counter(r.decision.decider for r in records).most_common():
        print(f"  {count} by {name}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="revcite-judge", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    rank = sub.add_parser("rank", help="judge and order the review queue")
    rank.add_argument("--registry", type=Path, required=True)
    rank.add_argument("--judge", choices=("j0", "j1", "j2a"), default="j1")
    rank.add_argument("--model", type=Path, help="saved model for j2a")
    rank.add_argument("--namespace")
    rank.add_argument("--out", type=Path, help="JSON lines file (default: standard output)")
    check = sub.add_parser("check", help="ask each configured model about one made-up pair")
    check.add_argument("--config", type=Path, required=True, help="TOML file with [decide]")
    report = sub.add_parser("report", help="what was decided, or would have been")
    report.add_argument("--registry", type=Path, required=True)
    report.add_argument("--namespace")
    report.add_argument("--pairs", action="store_true", help="name the documents of each pair")
    report.add_argument("--json", action="store_true", help="one JSON line per pair")
    args = parser.parse_args(argv)
    if args.command == "check":
        return _check(args.config)
    if args.command == "report":
        return _report(args)

    judge = _judge(args.judge, args.model)
    with Registry.open(args.registry, create=False) as registry:
        ranked = rank_queue(registry, judge, namespace=args.namespace)
    lines = [json.dumps(s.to_dict(), sort_keys=True) for s in ranked]
    text = "".join(f"{line}\n" for line in lines)
    if args.out is None:
        sys.stdout.write(text)
    else:
        args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
