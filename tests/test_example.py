# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The offline example (``examples/versioned_qa.py``) runs and tells the story it promises."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

pytest.importorskip("qdrant_client")

from revcite import CitationStatus

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "versioned_qa.py"


def _load(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("versioned_qa", EXAMPLE)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "versioned_qa", module)  # dataclasses look the module up
    spec.loader.exec_module(module)
    return module


def test_the_story(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = _load(monkeypatch).run(tmp_path)
    expected = {
        "day 0: current": ("Rev.A", "12 Nm"),
        "day 10: current (Rev.B released, not yet in force)": ("Rev.A", "12 Nm"),
        "day 10: as of day 20": ("Rev.B", "14 Nm"),
        "day 17: current": ("Rev.B", "14 Nm"),
        "day 19: current": ("Rev.B", "14 Nm"),
        "day 20: current": ("Rev.C", "15 Nm"),
        "day 20: what applied on day 19, as known now": ("Rev.C", "15 Nm"),
        "day 20: what was answered on day 19": ("Rev.B", "14 Nm"),
        "day 20: Rev.A by its label": ("Rev.A", "12 Nm"),
    }
    assert list(result.answers) == list(expected)
    for step, (label, value) in expected.items():
        answer = result.answers[step]
        assert answer.citation.label == label, step
        assert value in answer.text, step
        assert answer.page == 4
    check = result.check
    assert check.status is CitationStatus.SUPERSEDED
    assert check.current_label == "Rev.C"
    assert check.text_still_present is False
    assert check.was_current_when_cited is True
    assert result.context == [
        "Tighten the M8 flange bolts to 15 Nm in a cross pattern.",
        "Use a calibrated torque wrench and check each bolt twice.",
    ]


def test_main_prints_the_walkthrough(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _load(monkeypatch).main() == 0
    out = capsys.readouterr().out
    assert out.startswith("Q: What torque for the M8 flange bolts?")
    assert "checked on day 20: superseded; now in force: Rev.C" in out
    assert "revcite:manuals/pump-housing.pdf@1?at=" in out
