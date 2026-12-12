# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""M8: the decision chain with a real local model, on development data (no verdict).

Builds the review queue of a development seed (``--seed``, 41 by default), runs the chain in record
mode with prompt ``p2`` (or ``--prompt p3``), and counts what it would have linked and closed against the ground truth,
with 95% Wilson intervals. No cloud model. The test seeds are refused, and a threshold or a prompt
chosen from a run needs fresh data to be judged.

Every answer goes to ``--log`` at once. A run started again with the same log does not ask the
same question twice. ``--min-free-gb`` stops the run when the machine gets short of memory, so
that it does not push other programs out.

``--replay`` runs no model at all: it takes every answer from the log, for example to see what
another ``--min-confidence`` does. Other rules can lead to questions that the log does not answer.
They count as "unsure", and the report says how many there were.

Usage (on a machine with a supported GPU)::

    PYTHONPATH=src:addons/revcite-judge/src python bench/m8_dev_run.py \\
        --model ~/models/gemma-4-E4B-it-int4-ov --log answers.jsonl --out m8-dev.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

import m6_data
from m6_eval import wilson
from m7_pilot import FakeBackend, build_queue, percentile
from m7_select import EVAL_SEED, FORBIDDEN, first_specs, truth_of
from m8_replay import count

from revcite_judge.chain import CHAIN, PairOutcome, RunReport, decide_links
from revcite_judge.local_llm import OpenVinoBackend
from revcite_judge.models import Model, Reply
from revcite_judge.providers import BackendModel
from revcite_judge.questions import PROMPT, read_answer
from revcite_judge.settings import Settings


def free_gb() -> float | None:
    """Memory that programs can still get, or ``None`` where Linux's counter is missing."""
    try:
        text = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        return None
    found = re.search(r"^MemAvailable:\s+(\d+) kB", text, re.MULTILINE)
    return None if found is None else int(found[1]) / 1024**2


class Logged:
    """A model whose answers are kept in a file and not asked for twice."""

    egress = False

    def __init__(
        self,
        model: Model | None,
        log: Path,
        *,
        name: str,
        min_free_gb: float = 0.0,
        limit: int | None = None,
    ) -> None:
        self.model, self.log, self.name = model, log, name
        self.min_free_gb, self.limit = min_free_gb, limit
        self.answers: dict[str, dict[str, Any]] = {}
        self.by_names: dict[tuple[str, str], dict[str, Any]] = {}
        self.asked = 0
        self.unknown = 0
        """Questions of a replay that the log does not answer."""
        if log.exists():
            for line in log.read_text(encoding="utf-8").splitlines():
                record = json.loads(line)
                if record["model"] == self.name:
                    self.answers[record["question"]] = record

    def ask(self, question: str) -> Reply:
        older, newer = re.findall(r"^- file: (.*)$", question, re.MULTILINE)
        key = hashlib.sha256(question.encode()).hexdigest()
        record = self.answers.get(key)
        if record is None and self.model is None:
            self.unknown += 1
            return Reply("UNSURE")
        if record is None:
            assert self.model is not None
            if self.limit is not None and self.asked >= self.limit:
                raise KeyboardInterrupt
            free = free_gb()
            if free is not None and free < self.min_free_gb:
                raise SystemExit(f"stopped: only {free:.1f} GB of memory left on this machine")
            started = time.perf_counter()
            reply = self.model.ask(question)
            self.asked += 1
            record = {
                "model": self.name,
                "question": key,
                "text": reply.text,
                "confidence": reply.confidence,
                "tokens": reply.input_tokens,
                "seconds": round(time.perf_counter() - started, 3),
            }
            self.answers[key] = record
            with self.log.open("a", encoding="utf-8") as out:
                out.write(json.dumps(record) + "\n")
        self.by_names[newer, older] = record
        return Reply(record["text"], record["confidence"], record["tokens"])


def confidences(values: Sequence[float]) -> dict[str, float] | None:
    """The spread of some confidences."""
    if not values:
        return None
    return {
        "n": len(values),
        "min": round(min(values), 4),
        "p5": round(percentile(values, 0.05), 4),
        "median": round(statistics.median(values), 4),
        "max": round(max(values), 4),
    }


LOST = ("part-numbers-differ", "low-confidence", "no-confidence")
"""Why a pair is unsure although the model may have been right: the rules of ``chain/2``."""


def share(part: int, whole: int) -> dict[str, Any]:
    """A count out of another one, with the 95% Wilson interval of the share in percent."""
    low, high = wilson(part, whole)
    return {"n": part, "of": whole, "wilson95_pct": [round(100 * low, 2), round(100 * high, 2)]}


def accuracy(run: RunReport, info: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Wrong links, right links lost to the rules, and unsure pairs, by kind of pair."""
    linked = [pair for pair in run.pairs if pair.outcome == "link"]
    closed = [pair for pair in run.pairs if pair.outcome == "close"]
    wrong = [pair for pair in linked if not info[pair.link_id]["revision"]]
    lost = [p for p in run.pairs if p.reason in LOST and info[p.link_id]["revision"]]
    closed_wrong = [pair for pair in closed if info[pair.link_id]["revision"]]
    unsure = [pair for pair in run.pairs if pair.outcome == "unsure"]

    def kinds(pairs: Sequence[PairOutcome], *, reason: bool = False) -> dict[str, int]:
        found = Counter(
            info[p.link_id]["kind"] + (f" {p.reason or 'the model'}" if reason else "")
            for p in pairs
        )
        return dict(sorted(found.items()))

    right = len(linked) - len(wrong)
    return {
        "wrong_links": share(len(wrong), len(linked)) | {"by_kind": kinds(wrong)},
        "right_links_lost": share(len(lost), right + len(lost))
        | {"by_kind": kinds(lost, reason=True)},
        "wrongly_closed": share(len(closed_wrong), len(closed)) | {"by_kind": kinds(closed_wrong)},
        "unsure": share(len(unsure), len(run.pairs)) | {"by_kind": kinds(unsure, reason=True)},
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=EVAL_SEED, help="a development seed")
    parser.add_argument("--model", type=Path, help="folder of the OpenVINO model")
    parser.add_argument("--prompt", choices=("p2", "p3"), default=PROMPT)
    parser.add_argument("--min-confidence", type=float, help="least confidence of a REVISION")
    parser.add_argument("--replay", metavar="NAME", help="no model: the logged answers of NAME")
    parser.add_argument("--family", default="gemma")
    parser.add_argument("--device", default="GPU")
    parser.add_argument("--fake", action="store_true", help="stand-in model (tests)")
    parser.add_argument("--small", action="store_true", help="small corpus (tests)")
    parser.add_argument("--limit", type=int, help="stop after this many new questions (a trial)")
    parser.add_argument("--min-free-gb", type=float, default=2.5)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.model is None and not args.fake and not args.replay:
        raise SystemExit("--model is needed unless --fake or --replay")
    if args.seed in FORBIDDEN:
        raise SystemExit(f"seed {args.seed} belongs to a registered test")

    system, texts = build_queue(args.seed, m6_data.SMALL if args.small else m6_data.Sizes())
    try:
        registry = system.registry
        first = first_specs(system.corpus)
        queue = registry.pending_links(m6_data.NAMESPACE)
        info = {link.link_id: truth_of(system, first, link) for link in queue}
        print(f"queue ready: {len(queue)} pairs", flush=True)
        if args.replay:
            model = Logged(None, args.log, name=args.replay)
        else:
            backend = FakeBackend() if args.fake else OpenVinoBackend(args.model, args.device)
            asked = BackendModel(backend, args.family)
            model = Logged(
                asked,
                args.log,
                name=asked.name,
                min_free_gb=args.min_free_gb,
                limit=args.limit,
            )
        try:
            with patch("revcite_judge.chain.PROMPT", args.prompt):
                run = decide_links(
                    registry,
                    settings=Settings(
                        mode="record", local=model, min_confidence=args.min_confidence
                    ),
                    text_of=lambda _namespace, doc_id: texts[doc_id],
                    namespace=m6_data.NAMESPACE,
                )
        except KeyboardInterrupt:
            print(f"stopped after {model.asked} questions", flush=True)
            return 0
    finally:
        system.close()

    records = {
        pair.link_id: model.by_names[pair.newer, pair.older]
        for pair in run.pairs
        if (pair.newer, pair.older) in model.by_names
    }
    said = {link_id: read_answer(record["text"]) for link_id, record in records.items()}
    words = {key: "UNREADABLE" if a is None else a.value.upper() for key, a in said.items()}
    spread: dict[str, list[float]] = {}
    for link_id, word in words.items():
        right = word not in ("REVISION", "DIFFERENT") or (
            (word == "REVISION") == bool(info[link_id]["revision"])
        )
        spread.setdefault(word if right else f"{word} wrong", []).append(
            records[link_id]["confidence"]
        )
    seconds = [record["seconds"] for record in records.values()]
    report = {
        "seed": args.seed,
        "rules": CHAIN,
        "min_confidence": args.min_confidence,
        "questions_not_in_log": model.unknown,
        "model": model.name,
        "prompt": args.prompt,
        "queue": len(queue),
        "accuracy": accuracy(run, info),
        "asked": count([p for p in run.pairs if p.link_id in words], info, words),
        "not_asked": dict(Counter(p.outcome for p in run.pairs if p.link_id not in words)),
        "whole_queue": run.counts,
        "confidence": {word: confidences(found) for word, found in sorted(spread.items())},
        "seconds_median": round(statistics.median(seconds), 3),
        "seconds_p95": round(percentile(seconds, 0.95), 3),
        "tokens_max": max(record["tokens"] for record in records.values()),
        "wrong_pairs": [
            {
                "outcome": pair.outcome,
                "kind": info[pair.link_id]["kind"],
                "newer": pair.newer,
                "older": pair.older,
                "confidence": records[pair.link_id]["confidence"],
            }
            for pair in run.pairs
            if pair.outcome in ("link", "close")
            and (pair.outcome == "link") != info[pair.link_id]["revision"]
        ],
        "errors": run.errors,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
