# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""J3, the local-model judge, with a fake backend (no model, no OpenVINO), and the M7 pilot."""

from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.test_links import NS, Host, _unsure_pair

from revcite.judging import DocSide, PairView, rank_queue
from revcite_judge.local_llm import (
    PROMPT_VERSION,
    Generation,
    LocalModelJudge,
    parse_answer,
    render_question,
)

ROOT = Path(__file__).resolve().parents[3]


@dataclass
class Scripted:
    """A fake backend that answers from a script and records the prompts."""

    answers: list[tuple[str, float]]
    model: str = "scripted"
    prompts: list[str] = field(default_factory=list)

    def generate(self, prompt: str, *, max_new_tokens: int) -> Generation:
        assert max_new_tokens == 4
        self.prompts.append(prompt)
        text, confidence = self.answers[len(self.prompts) - 1]
        return Generation(text, confidence, len(prompt.split()), 0.01)


def _view(link_id: str = "l1", excerpts: bool = True) -> PairView:
    older = DocSide("spec-104.pdf", "Pump housing", "SPEC-104", "A")
    newer = DocSide("pump housing new.pdf", None, None, None)
    view = PairView(
        link_id,
        NS,
        older,
        newer,
        {"doc_number": "absent", "revision": "absent", "text_score": 0.71, "vector_score": None},
        ("identifier-absent",),
    )
    return view.with_excerpts(["SPEC-104 Rev A", "12 Nm"], ["14 Nm"]) if excerpts else view


@pytest.mark.parametrize(
    ("text", "word"),
    [
        ("REVISION", "REVISION"),
        (" revision.", "REVISION"),
        ("**Different**", "DIFFERENT"),
        ("UNSURE", "UNSURE"),
        ("Rev", "UNSURE"),
        ("", "UNSURE"),
        ("maybe", "UNSURE"),
    ],
)
def test_answers_are_parsed(text: str, word: str) -> None:
    assert parse_answer(text) == word


def test_the_question_shows_the_view() -> None:
    question = render_question(_view())
    assert "file: spec-104.pdf" in question
    assert "title: unknown" in question
    assert "document number: none found" in question
    assert "> 12 Nm" in question
    assert "shared text (0 to 1): 0.71" in question
    assert "shared passages by meaning (0 to 1): unknown" in question
    assert "why the system is unsure: identifier-absent" in question
    bare = render_question(_view(excerpts=False))
    assert "excerpts" not in bare


def test_scores_follow_the_answer_and_its_confidence() -> None:
    backend = Scripted([("REVISION", 0.8), ("DIFFERENT", 0.6), ("UNSURE", 0.99), ("REVISION", 3.0)])
    judge = LocalModelJudge(backend, "qwen", revision_at=0.85, different_at=0.25)
    views = [_view(f"l{i}") for i in range(4)]
    out = judge.judge(views)
    assert [s.score for s in out] == pytest.approx([0.9, 0.2, 0.5, 1.0])
    assert [s.verdict for s in out] == [
        "likely-revision",
        "likely-different",
        "dont-know",
        "likely-revision",
    ]
    assert out[0].reason == "model said REVISION (confidence 0.80)"
    assert judge.name == f"j3-scripted@{PROMPT_VERSION}"
    assert len(judge.last) == 4
    assert backend.prompts[0].startswith("<|im_start|>user\n")
    assert backend.prompts[0].endswith("<think>\n\n</think>\n\n")


def test_without_thresholds_the_judge_only_orders() -> None:
    judge = LocalModelJudge(Scripted([("REVISION", 1.0)]), "gemma")
    (suggestion,) = judge.judge([_view()])
    assert (suggestion.verdict, suggestion.score) == ("dont-know", 1.0)
    assert judge.prompt(_view()).startswith("<|turn>user\n")


def test_settings_are_checked() -> None:
    with pytest.raises(ValueError, match="family"):
        LocalModelJudge(Scripted([]), "llama")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="below"):
        LocalModelJudge(Scripted([]), "qwen", revision_at=0.4, different_at=0.6)


def test_the_judge_ranks_a_real_queue(host: Host) -> None:
    _unsure_pair(host)
    judge = LocalModelJudge(Scripted([("DIFFERENT", 0.7)]), "qwen")
    (suggestion,) = rank_queue(host.registry, judge)
    assert suggestion.score == pytest.approx(0.15)


def test_the_openvino_backend_needs_openvino(tmp_path: Path) -> None:
    from revcite_judge.local_llm import OpenVinoBackend

    try:
        import openvino_genai  # noqa: F401
    except ImportError:
        with pytest.raises(ImportError):
            OpenVinoBackend(tmp_path)
    else:  # pragma: no cover - only where OpenVINO is installed
        with pytest.raises(RuntimeError):
            OpenVinoBackend(tmp_path, "CPU")


def test_the_openvino_backend_asks_for_the_log_probability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OpenVINO GenAI returns a log-probability of 0.0 while ``logprobs`` is 0, its default, and
    exp(0) is 1: every answer looked certain (M8, F7). The fake below copies that behaviour; the
    real library is not exercised here."""
    from revcite_judge.local_llm import OpenVinoBackend

    class Config:
        logprobs = 0
        do_sample = True
        max_new_tokens = 0
        apply_chat_template = True

    class Pipeline:
        def __init__(self, path: str, device: str) -> None:
            self.where = (path, device)

        def get_tokenizer(self) -> SimpleNamespace:
            data = SimpleNamespace(data=[[1, 2, 3]])
            return SimpleNamespace(encode=lambda _: SimpleNamespace(input_ids=data))

        def generate(self, prompt: str, *, generation_config: Config) -> SimpleNamespace:
            assert prompt == "question"
            assert not generation_config.do_sample
            score = math.log(0.7) if generation_config.logprobs >= 1 else 0.0
            return SimpleNamespace(texts=["REVISION"], scores=[score])

    fake = SimpleNamespace(VLMPipeline=Pipeline, GenerationConfig=Config)
    monkeypatch.setitem(sys.modules, "openvino_genai", fake)
    answer = OpenVinoBackend(tmp_path, "CPU").generate("question", max_new_tokens=4)
    assert (answer.text, answer.prompt_tokens) == ("REVISION", 3)
    assert answer.confidence == pytest.approx(0.7)


def test_the_pilot_runs_with_a_fake_model(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    sys.path.insert(0, str(ROOT / "bench"))
    import m7_pilot

    out = tmp_path / "pilot.json"
    assert m7_pilot.main(["--fake", "--small", "--links", "20", "--out", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert (report["seed"], report["size"], report["sampled_links"]) == (41, "small", 20)
    fake = report["models"]["fake"]
    assert fake["links"] == 20
    assert fake["decided_right"] + fake["decided_wrong"] == 20
    assert "host" not in report
    with pytest.raises(SystemExit, match="not for the pilot"):
        m7_pilot.main(["--fake", "--seed", "20261211", "--out", str(out)])
    assert m7_pilot.percentile([3.0, 1.0, 2.0], 0.5) == 2.0
    assert m7_pilot.sample_links([], 5, 1) == []


def test_model_choice_runs_with_a_fake_model(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    sys.path.insert(0, str(ROOT / "bench"))
    import m7_select

    out, log = tmp_path / "select.json", tmp_path / "links.jsonl"
    args = ["--fake", "--small", "--links", "40", "--out", str(out), "--log", str(log)]
    assert m7_select.main(args) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["selected"] == "fake"
    assert report["selected_beats_reference"] is False
    assert set(report["baselines"]) == {"J0", "J1", "J2a", "J2b"}
    assert report["reference"] in {"J2a", "J2b"}
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 40
    assert {"kind", "revision", "word", "seconds"} <= set(json.loads(lines[0]))


def test_review_effort_and_selection() -> None:
    pytest.importorskip("numpy")
    sys.path.insert(0, str(ROOT / "bench"))
    import m7_select

    truth = {"a": True, "b": False, "c": True, "d": False}
    queue = ["a", "b", "c", "d"]
    assert m7_select.order_by({"a": 0.1, "b": 0.9, "c": 0.5, "d": 0.5}, queue) == [
        "b",
        "c",
        "d",
        "a",
    ]
    assert m7_select.effort(["a", "c", "b", "d"], truth, 0.9) == 0.5
    assert m7_select.effort(["b", "d", "a", "c"], truth, 0.5) == 0.75
    assert m7_select.effort(queue, dict.fromkeys(queue, False), 0.9) == 0.0
    models = {
        "slow": {"effort_90": 0.1, "seconds_mean": 9.0, "projected_hours_at_3x": 10.0},
        "ok": {"effort_90": 0.4, "seconds_mean": 2.0, "projected_hours_at_3x": 2.2},
        "best": {"effort_90": 0.3, "seconds_mean": 3.0, "projected_hours_at_3x": 3.3},
    }
    assert m7_select.select(models) == "best"
    assert m7_select.select({"slow": models["slow"]}) is None


def test_phase_a_thresholds_folds_and_sample_size() -> None:
    pytest.importorskip("sklearn")
    sys.path.insert(0, str(ROOT / "bench"))
    import m7_phase_a as pa

    folds = pa.folds_by_family([1, 1, 2, 3, 3, 4], 2, seed=7)
    assert folds[0] == folds[1]
    assert folds[3] == folds[4]
    assert pa.needed_links() == 253  # the fewest links whose bound with none false is <= 1.5%
    clean = [1.0] * 300 + [0.0] * 300
    truth = [True] * 300 + [False] * 300
    result = pa.sweep(clean, truth)
    assert result["likely_revision"]["links"] == 300
    assert result["likely_different"]["links"] == 300
    assert pa.sweep([0.5] * 10, [True] * 5 + [False] * 5)["likely_revision"] is None
    assert pa.false_at_top([0.9, 0.8, 0.1], [False, True, True], 2) == 1


def test_phase_a_runs_with_a_fake_model(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    sys.path.insert(0, str(ROOT / "bench"))
    import m7_phase_a

    out, log = tmp_path / "phase-a.json", tmp_path / "links.jsonl"
    args = ["--fake", "--small", "--links", "60", "--out", str(out), "--log", str(log)]
    assert m7_phase_a.main(args) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert set(report["effort"]) == {"J1", "J2a", "J2b", "J3", "J4"}
    assert report["reference"] in {"J2a", "J2b"}
    assert report["bars"]["cost_hours"] == 8.0
    assert report["j2a_model"]
    assert len(log.read_text(encoding="utf-8").splitlines()) == 60


def test_the_registered_test_harness_dry_run(tmp_path: Path) -> None:
    pytest.importorskip("numpy")
    pytest.importorskip("sklearn")
    sys.path.insert(0, str(ROOT / "bench"))
    import m7_test

    out, log, md = tmp_path / "t.json", tmp_path / "t.jsonl", tmp_path / "t.md"
    args = ["--dry-run", "--small", "--fake", "--links", "50", "--out", str(out), "--log", str(log)]
    assert m7_test.main([*args, "--report", str(md)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["registered"] is False
    assert report["test_seed"] == m7_test.DRY_TEST_SEED
    assert set(report["bars"]) == {"usefulness", "sample", "safety", "stress", "stability", "cost"}
    assert "Verdict by the registered rules" in md.read_text(encoding="utf-8")
    with pytest.raises(SystemExit):
        m7_test.main(["--registered", "--small", "--out", str(out), "--log", str(log)])


def test_the_registered_decision_rules() -> None:
    sys.path.insert(0, str(ROOT / "bench"))
    import m7_test

    good = {
        "gain_effort_90": 0.02, "gain_interval_low": 0.01, "suggested": 1300, "false": 0,
        "false_upper": 0.003, "reference_false_at_same_n": 50, "stress_false": 0,
        "reference_stress_false": 3, "agreement": 0.99, "hours_for_queue": 2.1,
    }  # fmt: skip
    assert m7_test.decide(good)["verdict"] == "GO"
    assert m7_test.decide({**good, "gain_interval_low": -0.001})["verdict"] == "KILL"
    assert m7_test.decide({**good, "hours_for_queue": 9.0})["verdict"] == "KILL"
    assert m7_test.decide({**good, "false": 20, "false_upper": 0.024})["verdict"] == "ORDER-ONLY"
    few = m7_test.decide({**good, "suggested": 100})["verdict"]
    assert few == "ORDER-ONLY (too few suggestions to certify)"
