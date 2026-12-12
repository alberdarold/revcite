# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""M7 step 4: timing pilot of the local-model judges on a development seed (not a verdict).

Builds the review queue of D4 with automatic links off on development seed 41 (full size), draws
a fixed sample of pending links, and times each candidate model on the same links, one link at a
time, as the night run would. Also reports, for orientation only, how often each model's word
matches the ground truth: this is development data, and no threshold is chosen here.

Usage (on a machine with the models and an Intel GPU)::

    python bench/m7_pilot.py --models <workdir>/models --out results/m7-pilot.json

``--fake`` runs the whole pipeline with a stand-in model (for tests and dry runs).
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import statistics
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import m6_data
from m6_configs import D4
from m6_systems import Embeddings, LayeredOff, Run

from revcite import Link
from revcite_judge.baselines import LayerScore
from revcite_judge.local_llm import (
    Backend,
    Family,
    Generation,
    LocalModelJudge,
    OpenVinoBackend,
)
from revcite_judge.views import text_view

DEV_SEED = 41
CANDIDATES: tuple[tuple[str, str], ...] = (
    ("Qwen3.5-4B-int4-ov", "qwen"),
    ("gemma-4-E4B-it-int4-ov", "gemma"),
    ("Qwen3.5-9B-int4-ov", "qwen"),
)
QUEUE_AT_3X = 4_000
"""Pending links expected in the test queue at three times M6's size (plan, section 7)."""
BUDGET_HOURS = 8.0


class FakeBackend:
    """A stand-in model: says REVISION when the two titles match, else DIFFERENT."""

    model = "fake"

    def generate(self, prompt: str, *, max_new_tokens: int) -> Generation:
        titles = [line for line in prompt.splitlines() if line.startswith("- title:")]
        same = len(titles) == 2 and titles[0] == titles[1]
        return Generation("REVISION" if same else "DIFFERENT", 0.9, len(prompt.split()), 0.0)


def _loadavg() -> float | None:
    try:
        return float(Path("/proc/loadavg").read_text(encoding="utf-8").split()[0])
    except OSError:
        return None


def build_queue(seed: int, sizes: m6_data.Sizes) -> tuple[LayeredOff, dict[str, str]]:
    """Ingest a corpus into D4 with links off; return the system and each doc id's latest text."""
    corpus = m6_data.generate(seed, sizes)
    system = LayeredOff(corpus, D4)
    run = Run(corpus, [system], embeddings=Embeddings())
    texts: dict[str, str] = {}
    for night in range(len(corpus.nights)):
        for spec in corpus.night_files(night):
            texts[spec.doc_id] = m6_data.render(spec)[0]
    run.ingest()
    return system, texts


def sample_links(links: Sequence[Link], n: int, seed: int) -> list[Link]:
    """A fixed sample, in queue order."""
    if len(links) <= n:
        return list(links)
    chosen = set(random.Random(seed).sample(range(len(links)), n))
    return [link for i, link in enumerate(links) if i in chosen]


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def time_judge(
    judge: LocalModelJudge, views: Sequence[Any], truth: Sequence[bool]
) -> dict[str, Any]:
    """Judge the views one at a time; timings, answers, and agreement with the ground truth."""
    seconds: list[float] = []
    tokens: list[int] = []
    answers: dict[str, int] = {}
    right = wrong = 0
    load_before = _loadavg()
    for view, is_revision in zip(views, truth, strict=True):
        started = time.perf_counter()
        (suggestion,) = judge.judge([view])
        seconds.append(time.perf_counter() - started)
        tokens.append(judge.last[0].prompt_tokens)
        word = suggestion.reason.split()[2]
        answers[word] = answers.get(word, 0) + 1
        if word != "UNSURE":
            right += int((word == "REVISION") == is_revision)
            wrong += int((word == "REVISION") != is_revision)
    median = statistics.median(seconds)
    mean = statistics.fmean(seconds)
    return {
        "links": len(views),
        "seconds_median": round(median, 3),
        "seconds_p95": round(percentile(seconds, 0.95), 3),
        "seconds_mean": round(mean, 3),
        "seconds_first": round(seconds[0], 3),
        "prompt_tokens_median": statistics.median(tokens),
        "prompt_tokens_max": max(tokens),
        "projected_hours_at_3x": round(mean * QUEUE_AT_3X / 3600, 2),
        "fits_budget": mean * QUEUE_AT_3X / 3600 <= BUDGET_HOURS,
        "answers": answers,
        "decided_right": right,
        "decided_wrong": wrong,
        "loadavg_before": load_before,
        "loadavg_after": _loadavg(),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, help="folder holding the candidate model folders")
    parser.add_argument("--device", default="GPU")
    parser.add_argument("--links", type=int, default=200)
    parser.add_argument("--seed", type=int, default=DEV_SEED)
    parser.add_argument("--small", action="store_true", help="small corpus (dry runs)")
    parser.add_argument("--fake", action="store_true", help="stand-in model, no OpenVINO")
    parser.add_argument("--only", nargs="*", help="model folder names to run (default: all)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.seed in {20261211, 20261212}:
        raise SystemExit("the test and calibration seeds are not for the pilot")

    started = time.perf_counter()
    sizes = m6_data.SMALL if args.small else m6_data.Sizes()
    system, texts = build_queue(args.seed, sizes)
    queue = system.registry.pending_links(m6_data.NAMESPACE)
    links = sample_links(queue, args.links, args.seed)
    view = text_view(system.registry, lambda _ns, doc_id: texts[doc_id])
    views = [view(link) for link in links]
    truth = [
        system.family_of_doc.get(link.newer_key) == system.family_of_doc.get(link.older_key)
        for link in links
    ]
    j1 = {s.link_id: s.score for s in LayerScore().judge(views)}
    report: dict[str, Any] = {
        "seed": args.seed,
        "size": "small" if args.small else "full",
        "queue_links": len(queue),
        "sampled_links": len(links),
        "sampled_revisions": sum(truth),
        "build_seconds": round(time.perf_counter() - started, 1),
        "device": args.device,
        "machine": platform.machine(),
        "j1_mean_score_revisions": statistics.fmean(
            [j1[v.link_id] for v, t in zip(views, truth, strict=True) if t] or [0.0]
        ),
        "models": {},
    }
    candidates = [("fake", "qwen")] if args.fake else list(CANDIDATES)
    if args.only:
        candidates = [c for c in candidates if c[0] in args.only]
    for name, family in candidates:
        backend: Backend
        if args.fake:
            backend = FakeBackend()
            load = 0.0
        else:
            if args.models is None:
                raise SystemExit("--models is needed unless --fake")
            ov = OpenVinoBackend(args.models / name, args.device)
            backend, load = ov, ov.load_seconds
        judge = LocalModelJudge(backend, cast("Family", family))
        result = time_judge(judge, views, truth)
        report["models"][name] = {"load_seconds": round(load, 1), **result}
        print(name, json.dumps(report["models"][name]), flush=True)
        del judge, backend
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    system.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
