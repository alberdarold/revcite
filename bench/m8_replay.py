# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""M8 step 3: the decision chain on answers a model gave earlier (development data, no verdict).

M7's model choice logged what each local model said about 600 pending pairs of development seed 41.
This script builds that queue again, gives those answers to the chain in record mode, and counts
what the chain would have linked and closed, against the ground truth. No model runs.

What it can and cannot show:

- It tests the chain's rules: blockers, doubts, two targets, pairs made pointless by a link.
- The answers were given to prompt ``p1``. The chain asks with ``p2``, which no model has been
  measured with yet. So these are not the numbers of the chain as it will run.
- The product-code check was tuned on this same seed.
- Pairs outside M7's sample count as "unsure", so doubts about two targets are underestimated.

Usage::

    PYTHONPATH=addons/revcite-judge/src python bench/m8_replay.py \\
        --log bench/results/m7-select-links.jsonl --out /tmp/m8-replay.json
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import m6_data
from m6_systems import LayeredOff
from m7_pilot import build_queue, sample_links
from m7_select import EVAL_SEED, first_specs, truth_of

from revcite import Link
from revcite_judge.chain import PairOutcome, decide_links
from revcite_judge.models import FunctionModel
from revcite_judge.settings import Settings

MODEL = "gemma-4-E4B-it-int4-ov"
"""The local model that M7 chose."""


def match(
    queue: Sequence[Link], info: dict[str, dict[str, Any]], records: Sequence[dict[str, Any]]
) -> dict[str, str]:
    """The logged word of each sampled pair, by link id.

    Link ids are random, and so is the order of one file's links. The order of the files is not:
    a sampled position gives the file, and the kind of pair tells its candidates apart. Between
    several candidates of one file and one kind the logged words are handed out in queue order, so
    for them the counts are right and the single pair may not be (:func:`certain`).
    """
    sample = sample_links(queue, len(records), EVAL_SEED)
    if len(sample) != len(records):
        raise SystemExit("the log does not belong to this queue")
    free: dict[tuple[Any, ...], list[str]] = defaultdict(list)
    for link in queue:
        free[link.newer_key, *_kind(info[link.link_id])].append(link.link_id)
    words: dict[str, str] = {}
    for link, record in zip(sample, records, strict=True):
        alike = free[link.newer_key, *_kind(record)]
        if not alike:
            raise SystemExit("the log does not belong to this queue")
        words[alike.pop(0)] = str(record["word"])
    return words


def _kind(entry: dict[str, Any]) -> tuple[object, ...]:
    return entry["family"], entry["kind"], entry["revision"]


def certain(queue: Sequence[Link], info: dict[str, dict[str, Any]]) -> set[str]:
    """Links that are the only one of their file and kind, so that :func:`match` cannot mix up."""
    count = Counter((link.newer_key, *_kind(info[link.link_id])) for link in queue)
    return {
        link.link_id for link in queue if count[link.newer_key, *_kind(info[link.link_id])] == 1
    }


def count(
    pairs: Sequence[PairOutcome], info: dict[str, dict[str, Any]], words: dict[str, str]
) -> dict[str, Any]:
    """Outcomes against the ground truth, and what the model's words alone would have done."""
    by_truth: dict[str, Counter[str]] = {"revision": Counter(), "different": Counter()}
    wrong: Counter[str] = Counter()
    alone: Counter[str] = Counter()
    for pair in pairs:
        truth, word = info[pair.link_id], words[pair.link_id]
        revision = bool(truth["revision"])
        name = f"{pair.outcome}:{pair.reason}" if pair.reason else pair.outcome
        by_truth["revision" if revision else "different"][name] += 1
        if pair.outcome in ("link", "close") and (pair.outcome == "link") != revision:
            wrong[f"{pair.outcome} {truth['kind']}"] += 1
        right = word in ("UNSURE", "UNREADABLE") or (word == "REVISION") == revision
        alone[word if right else f"{word} wrong"] += 1
    return {
        "pairs": len(pairs),
        "model_alone": dict(sorted(alone.items())),
        "outcomes": dict(sorted(Counter(pair.outcome for pair in pairs).items())),
        "by_truth": {side: dict(sorted(found.items())) for side, found in by_truth.items()},
        "wrong": dict(sorted(wrong.items())),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True, help="link log of m7_select.py")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--small", action="store_true", help="small corpus (tests)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    lines = args.log.read_text(encoding="utf-8").splitlines()
    records = [record for record in map(json.loads, lines) if record["model"] == args.model]
    system, texts = build_queue(EVAL_SEED, m6_data.SMALL if args.small else m6_data.Sizes())
    try:
        report = replay(system, texts, records, args.model)
    finally:
        system.close()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


def replay(
    system: LayeredOff, texts: dict[str, str], records: Sequence[dict[str, Any]], name: str
) -> dict[str, Any]:
    """Run the chain on the logged words and count."""
    registry = system.registry
    first = first_specs(system.corpus)
    queue = registry.pending_links(m6_data.NAMESPACE)
    info = {link.link_id: truth_of(system, first, link) for link in queue}
    words = match(queue, info, records)
    by_names = {(link.newer, link.older): words.get(link.link_id, "UNSURE") for link in queue}

    def answer(question: str) -> str:
        older, newer = re.findall(r"^- file: (.*)$", question, re.MULTILINE)
        return by_names[newer, older]

    model = FunctionModel(answer, name=f"replay-of-{name}", egress=False)
    run = decide_links(
        registry,
        settings=Settings(mode="record", local=model),
        text_of=lambda _namespace, doc_id: texts[doc_id],
        namespace=m6_data.NAMESPACE,
    )

    sure = certain(queue, info)
    return {
        "seed": EVAL_SEED,
        "model": name,
        "prompt_of_the_answers": "p1",
        "queue": len(queue),
        "sampled": count([pair for pair in run.pairs if pair.link_id in words], info, words),
        "certain": count([p for p in run.pairs if p.link_id in words.keys() & sure], info, words),
        "errors": run.errors,
    }


if __name__ == "__main__":
    raise SystemExit(main())
