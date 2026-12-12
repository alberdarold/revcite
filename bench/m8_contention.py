# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""How much does deciding slow ingestion down when both run on one machine? (M8 development)

Three kinds of ingestion work are timed, each alone and next to the decision model:

- ``encoder-gpu``: a transformer encoder on the GPU the decision model uses, as a stand-in for a
  host that computes embeddings there;
- ``encoder-cpu``: the same encoder on three CPU threads;
- ``register``: revcite's own part, ``plan`` and ``register`` of new files in a registry.

The decision model runs in another process, as a background worker would, and answers questions of
a realistic length without a pause. Short blocks alternate off, on, on, off, so that a drift of the
machine hits both sides. While a block is "off" the model stays loaded and idle. The encoder is a
stand-in: a host must measure its own pipeline.

Usage (on a machine with a supported GPU)::

    PYTHONPATH=src:addons/revcite-judge/src python bench/m8_contention.py \\
        --judge ~/models/gemma-4-E4B-it-int4-ov --encoder ~/models/encoder --out contention.json
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import random
import statistics
import tempfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any

from m7_pilot import percentile
from m8_dev_run import free_gb

from revcite import Registry

PATTERN = (False, True, True, False)
QUESTION_WORDS = 1_900
"""About 3,000 tokens, the length of the questions on seed 41."""
ENCODER_TOKENS = 512
PARTS = ("encoder-gpu", "encoder-cpu", "register")
LOW = {"GPU_QUEUE_PRIORITY": "LOW", "GPU_QUEUE_THROTTLE": "LOW"}

_WORDS = (
    "pump", "valve", "torque", "housing", "bolt", "limit",
    "record", "scheduler", "humidity", "table", "drawing", "check",
)  # fmt: skip


def _text(rng: random.Random, words: int) -> str:
    return " ".join(f"{rng.choice(_WORDS)} {rng.randrange(1000)}" for _ in range(words // 2))


def _judge(
    folder: str | None, device: str, low: bool, go: Any, stop: Any, ready: Any, seconds: Any
) -> None:
    """The background process: answers questions while ``go`` is set. Lowest CPU priority."""
    os.nice(19)
    ask: Callable[[str], object]
    if folder is None:
        ask = lambda _question: time.sleep(0.01)  # noqa: E731
    else:
        import openvino_genai as ov_genai

        pipe = ov_genai.VLMPipeline(folder, device, **(LOW if low else {}))
        config = ov_genai.GenerationConfig()
        config.max_new_tokens = 8
        config.apply_chat_template = False

        ask = partial(pipe.generate, generation_config=config)

    rng = random.Random(1)
    ask(_text(rng, QUESTION_WORDS))  # the first answer is slow
    ready.set()
    while not stop.is_set():
        if not go.wait(0.2):
            continue
        started = time.perf_counter()
        ask(_text(rng, QUESTION_WORDS))
        seconds.put(time.perf_counter() - started)


def encoder(folder: Path | None, device: str) -> Callable[[], None]:
    """One forward pass over 512 tokens."""
    if folder is None:
        return lambda: time.sleep(0.005)
    import numpy as np
    import openvino as ov

    options = {"INFERENCE_NUM_THREADS": 3} if device == "CPU" else {}
    model = ov.Core().compile_model(str(folder / "openvino_model.xml"), device, options)
    request = model.create_infer_request()
    rng = np.random.default_rng(1)

    def step() -> None:
        shape = (1, ENCODER_TOKENS)
        values = {
            "input_ids": rng.integers(1_000, 50_000, shape),
            "attention_mask": np.ones(shape, dtype=np.int64),
            "position_ids": np.arange(ENCODER_TOKENS)[None, :],
        }
        names = {name for port in model.inputs for name in port.get_names()}
        request.infer({name: value for name, value in values.items() if name in names})

    return step


@contextmanager
def registering() -> Iterator[Callable[[], None]]:
    """Plan and register one new file of 900 words per step."""
    rng = random.Random(2)
    with tempfile.TemporaryDirectory() as folder, Registry.open(Path(folder) / "r") as registry:
        count = iter(range(10**9))

        def step() -> None:
            text = _text(rng, 900)
            name = f"file-{next(count)}.txt"
            plan = registry.plan("bench", name, text.encode(), text=text)
            registry.register(plan, text.encode())

        yield step


def block(step: Callable[[], None], seconds: float) -> list[float]:
    """Run a step again and again; the time of each."""
    out = []
    end = time.perf_counter() + seconds
    while (started := time.perf_counter()) < end:
        step()
        out.append(time.perf_counter() - started)
    return out


def _drain(queue: Any) -> list[float]:
    out = []
    while not queue.empty():
        out.append(float(queue.get()))
    return out


def measure(
    step: Callable[[], None], go: Any, asked: Any, *, seconds: float, rounds: int, min_free: float
) -> dict[str, Any]:
    """Alternate blocks with and without the decision model."""
    times: dict[bool, list[float]] = {False: [], True: []}
    answers: list[float] = []
    ratios = []
    for _ in range(rounds):
        medians: dict[bool, list[float]] = {False: [], True: []}
        for on in PATTERN:
            free = free_gb()
            if free is not None and free < min_free:
                raise SystemExit(f"stopped: only {free:.1f} GB of memory left on this machine")
            (go.set if on else go.clear)()
            time.sleep(min(3.0, seconds / 4))  # let the last question end, or the first begin
            _drain(asked)
            found = block(step, seconds)
            times[on] += found
            medians[on].append(statistics.fmean(found))
            if on:
                answers += _drain(asked)
        ratios.append(statistics.fmean(medians[True]) / statistics.fmean(medians[False]))
    go.clear()
    return {
        "alone_ms": _spread(times[False]),
        "together_ms": _spread(times[True]),
        "slowdown": round(statistics.fmean(times[True]) / statistics.fmean(times[False]), 3),
        "slowdown_by_round": [round(value, 3) for value in ratios],
        "question_seconds": round(statistics.fmean(answers), 3) if answers else None,
    }


def _spread(values: Sequence[float]) -> dict[str, float]:
    return {
        "n": len(values),
        "mean": round(1000 * statistics.fmean(values), 2),
        "p50": round(1000 * statistics.median(values), 2),
        "p95": round(1000 * percentile(values, 0.95), 2),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--judge", type=Path)
    parser.add_argument("--judge-device", default="GPU")
    parser.add_argument("--low", action="store_true", help="low GPU queue priority for the judge")
    parser.add_argument("--encoder", type=Path)
    parser.add_argument("--fake", action="store_true", help="no models (tests)")
    parser.add_argument("--parts", nargs="+", choices=PARTS, default=PARTS)
    parser.add_argument("--seconds", type=float, default=20.0, help="length of a block")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--min-free-gb", type=float, default=4.0)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    encoders = [part for part in args.parts if part != "register"]
    if not args.fake and (args.judge is None or (encoders and args.encoder is None)):
        raise SystemExit("--judge and --encoder are needed unless --fake")

    context = mp.get_context("spawn")
    go, stop, ready = context.Event(), context.Event(), context.Event()
    asked = context.Queue()
    folder = None if args.fake else str(args.judge)
    worker = context.Process(
        target=_judge, args=(folder, args.judge_device, args.low, go, stop, ready, asked)
    )
    worker.start()
    report: dict[str, Any] = {
        "judge": None if args.fake else args.judge.name,
        "judge_device": args.judge_device,
        "judge_low_priority": args.low,
        "encoder": args.encoder.name if args.encoder else None,
        "block_seconds": args.seconds,
        "rounds": args.rounds,
    }
    try:
        while not ready.wait(1.0):
            if not worker.is_alive():
                raise SystemExit("the decision model could not be loaded")
        go.set()
        time.sleep(args.seconds)
        go.clear()
        alone = _drain(asked)
        report["question_seconds_alone"] = round(statistics.fmean(alone), 3) if alone else None
        options = {"seconds": args.seconds, "rounds": args.rounds, "min_free": args.min_free_gb}
        for name in encoders:
            step = encoder(None if args.fake else args.encoder, name[-3:].upper())
            step()
            report[name] = measure(step, go, asked, **options)
            print(name, json.dumps(report[name]), flush=True)
            del step
        if "register" in args.parts:
            with registering() as step:
                report["register"] = measure(step, go, asked, **options)
            print("register", json.dumps(report["register"]), flush=True)
    finally:
        stop.set()
        worker.join(30)
        if worker.is_alive():
            worker.terminate()
            worker.join()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
