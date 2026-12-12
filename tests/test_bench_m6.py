# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The M6 harness runs on a small corpus, and its ground truth is consistent."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))

import m6_data
import m6_eval
import m6_followup
import m6_run
from m6_configs import CONFIGS
from m6_systems import IdOnly, LatestFlag, Layered, LayeredOff, Oracle, Run

from revcite import extract_identifiers


def test_the_generator_is_deterministic_and_labelled() -> None:
    first, second = m6_data.generate(11, m6_data.SMALL), m6_data.generate(11, m6_data.SMALL)
    assert [s.doc_id for s in first.files] == [s.doc_id for s in second.files]
    assert m6_data.render(first.files[5])[0] == m6_data.render(second.files[5])[0]
    for family in first.families.values():
        assert [spec.seq for spec in family.revisions] == list(range(1, len(family.revisions) + 1))
        assert family.revisions[0].kind in ("first", "hard-negative")
        assert all(spec.kind == "revision" for spec in family.revisions[1:])
    groups = {f.group for f in first.families.values() if f.group is not None}
    for group in groups:
        members = [f for f in first.families.values() if f.group == group]
        firsts = [f.revisions[0].kind for f in members]
        assert firsts.count("first") == 1, firsts
    sizes = [len(night) for night in first.nights]
    assert sum(sizes) == len(first.files)


def test_edit_buckets_follow_the_measured_share() -> None:
    corpus = m6_data.generate(12, m6_data.SMALL)
    for spec in corpus.files:
        if spec.kind == "revision":
            assert spec.edit_fraction is not None
            assert m6_data._bucket(spec.edit_fraction) == spec.bucket


def test_headers_carry_identifiers_as_generated() -> None:
    corpus = m6_data.generate(13, m6_data.SMALL)
    for spec in corpus.files[:60]:
        found = extract_identifiers(m6_data.render(spec)[0])
        if spec.number is None or spec.header_style == "embedded":
            assert "doc_number" not in found
        else:
            assert found.get("doc_number") == spec.number
            assert found.get("rev") == spec.rev_code


def test_the_harness_scores_the_oracle_perfectly() -> None:
    corpus = m6_data.generate(14, m6_data.SMALL)
    oracle, id_only, layered = Oracle(corpus), IdOnly(corpus), Layered(corpus, CONFIGS["D4"])
    baseline = LatestFlag(corpus)
    run = Run(corpus, [oracle, id_only, layered], baseline)
    run.ingest()
    cases = m6_eval.cases(corpus)
    perfect = m6_eval.detection(cases, oracle)["groups"]["overall"]  # type: ignore[index]
    assert perfect["false_auto_links"] == 0
    assert perfect["auto_link_recall"] == 1.0
    plain = m6_eval.detection(cases, id_only)["groups"]["overall"]  # type: ignore[index]
    assert plain["auto_links"] == plain["false_auto_links"] == 0 or plain["false_auto_links"] == 0
    questions = m6_eval.questions(corpus, 14)
    answers = m6_eval.Answers()
    m6_eval.answer(questions, [oracle, id_only, layered, baseline], run.embeddings, answers)
    pooled = answers.tallies[oracle.name]["pooled"].rates()
    assert pooled["stale_answer_rate"] == 0.0
    assert pooled["version_mixing_rate"] == 0.0
    assert answers.tallies[id_only.name]["pooled"].questions == len(questions)
    for closing in (oracle, id_only, layered):
        closing.close()


def test_d4_with_automatic_links_off_links_nothing() -> None:
    corpus = m6_data.generate(14, m6_data.SMALL)
    on, off = Layered(corpus, CONFIGS["D4"]), LayeredOff(corpus, CONFIGS["D4"])
    Run(corpus, [on, off]).ingest()
    cases = m6_eval.cases(corpus)
    linked = m6_eval.detection(cases, on)["groups"]["overall"]  # type: ignore[index]
    result = m6_eval.detection(cases, off)
    pending = result["groups"]["overall"]  # type: ignore[index]
    assert linked["auto_links"] > 0
    # No automatic link; the eval still counts files filed under an id already in use.
    assert all(outcome.linked_to is None for outcome in off.outcomes.values())
    assert m6_followup.filings(cases, off)["automatic_links"] == 0
    assert pending["auto_links"] == m6_followup.filings(cases, off)["known_id"]
    assert pending["unsure_files"] > linked["unsure_files"]
    queue = m6_followup.queue(result)
    assert queue["files"] == pending["unsure_files"]
    sizes = queue["class_sizes"]
    same = m6_followup.what_if(queue, sizes["hard negative"] / sum(sizes.values()))
    assert same["queue_share"] == pytest.approx(queue["share_of_files"])
    assert same["revision_share"] == pytest.approx(queue["revision_share"])
    for system in (on, off):
        system.close()


def test_the_wilson_interval_and_the_verdict_rules() -> None:
    low, high = m6_eval.wilson(0, 500)
    assert low == 0.0
    assert 0.007 < high < 0.008
    assert m6_eval.wilson(0, 0) == (0.0, 1.0)
    checks = m6_run.speed_checks(
        {
            "detection": [
                {
                    "pages": 200,
                    "live": 10_000,
                    "page_p50_ms": 1.0,
                    "page_p95_ms": 2.0,
                    "plan_p95_ms": 400.0,
                    "probe_calls_max": 1,
                    "samples": 20,
                },
            ],
            "filters": [
                {
                    "filter": "F2 x",
                    "key": "F2",
                    "units": 100_000,
                    "added_p50_ms": 0.1,
                    "added_p95_ms": 11.0,
                    "samples": 1500,
                },
            ],
        }
    )
    assert [check["pass"] for check in checks] == [True, True, True, False]
