# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The replay of logged answers through the chain (``bench/m8_replay.py``), on a small corpus."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def test_the_replay_runs_on_a_logged_queue(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    sys.path.insert(0, str(ROOT / "bench"))
    import m7_select
    import m8_replay

    log, out = tmp_path / "links.jsonl", tmp_path / "replay.json"
    args = ["--fake", "--small", "--links", "40", "--out", str(out), "--log", str(log)]
    assert m7_select.main(args) == 0
    replay = ["--small", "--model", "fake", "--out", str(out), "--log", str(log)]
    assert m8_replay.main(replay) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert (report["seed"], report["prompt_of_the_answers"], report["errors"]) == (41, "p1", [])
    sampled = report["sampled"]
    assert sampled["pairs"] == sum(sampled["model_alone"].values()) == 40
    assert sampled["pairs"] == sum(sampled["outcomes"].values())
    assert 0 < report["certain"]["pairs"] <= 40
    # The chain never links or closes against the words it was given.
    words = sampled["model_alone"]
    assert sampled["outcomes"].get("link", 0) <= sum(
        n for word, n in words.items() if word.startswith("REVISION")
    )

    lines = log.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[0])
    log.write_text("\n".join([json.dumps({**record, "family": -7}), *lines[1:]]), encoding="utf-8")
    with pytest.raises(SystemExit, match="does not belong"):
        m8_replay.main(replay)


def test_the_development_run_can_be_stopped_and_resumed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    sys.path.insert(0, str(ROOT / "bench"))
    import m8_dev_run

    log, out = tmp_path / "answers.jsonl", tmp_path / "run.json"
    args = ["--fake", "--small", "--log", str(log), "--out", str(out)]
    assert m8_dev_run.main([*args, "--limit", "3"]) == 0
    assert not out.exists()
    first = log.read_text(encoding="utf-8").splitlines()
    assert len(first) == 3
    assert m8_dev_run.main(args) == 0
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[:3] == first
    assert len({json.loads(line)["question"] for line in lines}) == len(lines) > 3
    report = json.loads(out.read_text(encoding="utf-8"))
    assert (report["prompt"], report["errors"]) == ("p2", [])
    assert report["asked"]["pairs"] + sum(report["not_asked"].values()) == report["queue"]
    monkeypatch.setattr(m8_dev_run, "free_gb", lambda: 1.0)
    log.unlink()
    with pytest.raises(SystemExit, match="memory"):
        m8_dev_run.main(args)
    with pytest.raises(SystemExit, match="--model"):
        m8_dev_run.main(["--log", str(log), "--out", str(out)])


def test_a_development_run_on_another_seed_is_replayed_from_its_log(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    sys.path.insert(0, str(ROOT / "bench"))
    import m8_dev_run

    log, out, again = (tmp_path / name for name in ("answers.jsonl", "run.json", "replay.json"))
    args = ["--small", "--seed", "47", "--log", str(log), "--out"]
    assert m8_dev_run.main([*args, str(out), "--fake"]) == 0
    first = json.loads(out.read_text(encoding="utf-8"))
    logged = log.read_text(encoding="utf-8")
    assert m8_dev_run.main([*args, str(again), "--replay", first["model"]]) == 0
    assert json.loads(again.read_text(encoding="utf-8")) == first
    assert (first["seed"], first["rules"], first["questions_not_in_log"]) == (47, "chain/2", 0)
    for part in first["accuracy"].values():
        low, high = part["wilson95_pct"]
        assert 0 <= low <= high <= 100
        assert sum(part["by_kind"].values()) == part["n"] <= part["of"]
    # Another prompt is another question: the log does not answer it.
    assert m8_dev_run.main([*args, str(again), "--fake", "--prompt", "p3"]) == 0
    assert json.loads(again.read_text(encoding="utf-8"))["prompt"] == "p3"
    both = log.read_text(encoding="utf-8")
    assert len(both.splitlines()) == 2 * len(logged.splitlines())
    # The stand-in model gives no confidence that high, so nothing is linked any more.
    strict = [*args, str(again), "--replay", first["model"], "--min-confidence", "1"]
    assert m8_dev_run.main(strict) == 0
    assert json.loads(again.read_text(encoding="utf-8"))["accuracy"]["wrong_links"]["of"] == 0
    assert log.read_text(encoding="utf-8") == both
    for seed in ("20261211", "20261212"):
        with pytest.raises(SystemExit, match="registered test"):
            m8_dev_run.main(["--fake", "--seed", seed, "--log", str(log), "--out", str(out)])


def test_the_contention_benchmark_runs_without_models(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    sys.path.insert(0, str(ROOT / "bench"))
    import m8_contention

    out = tmp_path / "contention.json"
    args = ["--fake", "--seconds", "0.3", "--rounds", "1", "--out", str(out)]
    assert m8_contention.main(args) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    for name in ("encoder-gpu", "encoder-cpu", "register"):
        assert report[name]["alone_ms"]["n"] > 0
        assert report[name]["question_seconds"] > 0
    with pytest.raises(SystemExit, match="--judge"):
        m8_contention.main(["--out", str(out)])
