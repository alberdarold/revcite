# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The benchmark harness runs on a tiny corpus and its ground truth is consistent (M5)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))

import scenarios
import workload
from embedder import DIM, embed
from run import render, verdict


def test_the_embedder_is_deterministic() -> None:
    first, second = embed("The torque shall be 12 Nm."), embed("The torque shall be 12 Nm.")
    assert first.shape == (DIM,)
    assert (first == second).all()
    assert abs(float(first @ first) - 1.0) < 1e-5


def test_the_ground_truth_is_consistent() -> None:
    load = workload.generate(5, 30)
    workload.questions(load, 5)
    for doc in load.documents:
        starts = [rev.valid_from for rev in doc.revisions]
        assert starts == sorted(starts)
        assert workload.in_force(doc, workload.T0, workload.T0) is None  # before anything
    for question in load.questions:
        if question.target is not None and question.kind != "revision":
            doc = next(d for d in load.documents if d.number == question.number)
            assert question.at is not None
            r = workload.NOW if question.kind in ("current", "valid") else question.at
            found = workload.in_force(doc, r, question.at)
            assert found is not None
            assert found.seq == question.target


def test_the_harness_runs_and_revcite_handles_versions() -> None:
    load = workload.generate(5, 30)
    workload.questions(load, 5)
    results = scenarios.run(load)
    mine = scenarios.pooled(results, "R revcite")
    assert mine["questions"] > 0
    assert mine["stale_answer_rate"] == 0
    assert mine["version_mixing_rate"] == 0
    flag = scenarios.pooled(results, "B3 latest-only flag")
    assert flag["questions"] == mine["questions"]
    assert set(results.availability["R revcite"]) == {"one revision, complete"}
    assert set(results.failure["R revcite"]) <= {"previous revision, complete"}
    decision = verdict(results, None)
    assert decision["decision"] == "INCOMPLETE"  # latency not measured
    data = {
        "generated": "now",
        "commit": "x",
        "seed": 5,
        "documents": 30,
        "environment": "test",
        "corpus": {"documents": 30},
        "verdict": decision,
        "latency": None,
        "storage": None,
        "results": {
            "retrieval": {
                s: {n: t.rates() for n, t in by.items()} for s, by in results.retrieval.items()
            },
            "pooled": {
                name: scenarios.pooled(results, name)
                for name in (
                    "B0 naive overwrite",
                    "B1 wipe and re-index",
                    "B2 keep all",
                    "B3 latest-only flag",
                    "R revcite",
                    "R revcite (hint ignored)",
                )
            },
            "changes": results.changes,
            "availability": {n: dict(c) for n, c in results.availability.items()},
            "windows": results.windows,
            "failure": {n: dict(c) for n, c in results.failure.items()},
            "cost": results.cost,
        },
    }
    report = render(data)
    assert "## Verdict" in report
    assert "R revcite" in report
