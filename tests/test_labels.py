# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Revision labels in file names, and the suggestions ``plan()`` makes from them (M4)."""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from revcite import Decision, ManualClock, Registry, parse_label
from revcite.cli import main

CASES = [
    # name, stem, label, date
    (
        "ECSS-Q-ST-70-60C-Rev.1(30April2025).pdf",
        "ECSS-Q-ST-70-60",
        "Issue C Rev.1",
        date(2025, 4, 30),
    ),
    ("ECSS-E-ST-10-03C.pdf", "ECSS-E-ST-10-03", "Issue C", None),
    ("SPEC-104 Issue 2 Rev 1.pdf", "SPEC-104", "Issue 2 Rev.1", None),
    ("Pump manual Rev.B.pdf", "Pump manual", "Rev.B", None),
    ("report_v1.2_2025-04-30.docx", "report", "v1.2", date(2025, 4, 30)),
    ("datasheet_revA_2023_10_01.pdf", "datasheet", "Rev.A", date(2023, 10, 1)),
    ("Manuale pompa rev. 3 (12 marzo 2024).pdf", "Manuale pompa", "Rev.3", date(2024, 3, 12)),
    ("Procedura_qualita_REV05.docx", "Procedura_qualita", "Rev.05", None),
    ("Revisione 3 procedura.pdf", "procedura", "Rev.3", None),
    ("ed.2 manuale.pdf", "manuale", "Issue 2", None),
    ("minutes 2024-02-30.txt", "minutes 2024-02-30", None, None),  # no such date
    ("Notes 2024-05-06.txt", "Notes", "2024-05-06", date(2024, 5, 6)),
    # Words that only look like labels:
    ("Reverse osmosis manual.pdf", "Reverse osmosis manual", None, None),
    ("Previous version notes.txt", "Previous version notes", None, None),
    ("Edition note.pdf", "Edition note", None, None),
    ("invoice-2024.pdf", "invoice-2024", None, None),
    ("Pump manual Rev.C", "Pump manual", "Rev.C", None),  # a title: ".C" is no extension
    ("Drawing 4711 Rev.AB.DWG", "Drawing 4711", "Rev.AB", None),
]


@pytest.mark.parametrize(("name", "stem", "label", "when"), CASES)
def test_parse_label(name: str, stem: str, label: str | None, when: date | None) -> None:
    info = parse_label(name)
    assert (info.stem, info.label, info.date) == (stem, label, when)
    assert info.found == (label is not None)


def test_the_base_ignores_case_and_separators() -> None:
    assert parse_label("Pump_Manual-Rev.B.pdf").base == parse_label("pump manual Rev.C").base
    assert parse_label("ECSS-Q-ST-70-60C.pdf").base == parse_label("ecss q st 70 60 rev 2").base


@given(st.text(max_size=60))
def test_any_name_parses(name: str) -> None:
    info = parse_label(name)
    assert info.base == info.base.strip("-")
    assert info.label is None or info.found


def test_plan_suggests_a_revision_by_name(tmp_path: Path, clock: ManualClock) -> None:
    with Registry.open(tmp_path / "r", clock=clock) as reg:
        reg.register(reg.plan("specs", "Pump manual Rev.A.pdf", b"a"), b"a", label="Rev.A")
        reg.register(reg.plan("other", "Pump manual Rev.A.pdf", b"x"), b"x", label="Rev.A")
        plan = reg.plan("specs", "Pump manual Rev.B.pdf", b"b")
        # A name alone is never enough for a link: the file is unsure (ADR 0007).
        assert plan.decision == Decision.UNSURE
        assert plan.evidence is not None
        assert plan.evidence.reasons == ("name-only",)
        assert [(m.namespace, m.doc_id, m.label) for m in plan.candidates] == [
            ("specs", "Pump manual Rev.A.pdf", "Rev.A")
        ]
        assert plan.label_hint is not None
        assert plan.label_hint.label == "Rev.B"
        assert "probably related to specs/Pump manual Rev.A.pdf (name-only)" in plan.warnings[0]
        assert plan.to_dict()["label_hint"] == {
            "label": "Rev.B",
            "stem": "Pump manual",
            "issue": None,
            "revision": "B",
            "version": None,
            "date": None,
        }
        # Without detection, names are still shown as candidates, across namespaces on request.
        names = reg.plan("specs", "Pump manual Rev.B.pdf", b"b", scope="registry", detect=False)
        assert names.decision == Decision.NEW_DOCUMENT
        assert len(names.candidates) == 2
        # Never linked by itself: the documents stay apart, with a pending link.
        reg.register(plan, b"b")
        assert len(reg.revisions("specs", "Pump manual Rev.A.pdf")) == 1
        assert [link.state.value for link in reg.links("specs", "Pump manual Rev.B.pdf")] == [
            "pending"
        ]
        unrelated = reg.plan("specs", "Valve datasheet.pdf", b"v")
        assert (unrelated.decision, unrelated.label_hint) == (Decision.NEW_DOCUMENT, None)


def test_the_label_hint_falls_back_to_the_file_name(tmp_path: Path, clock: ManualClock) -> None:
    source = tmp_path / "Spec Rev.C.pdf"
    source.write_bytes(b"c")
    with Registry.open(tmp_path / "r", clock=clock) as reg:
        plan = reg.plan("specs", "SPEC-1", source)
    assert plan.label_hint is not None
    assert plan.label_hint.label == "Rev.C"


def test_cli_plan_shows_the_label_and_export_writes_the_register(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    registry = str(tmp_path / "reg")
    first = tmp_path / "Pump manual Rev.A.pdf"
    second = tmp_path / "Pump manual Rev.B.pdf"
    first.write_bytes(b"a")
    second.write_bytes(b"b")
    assert main(["--registry", registry, "register", str(first), "--label", "Rev.A"]) == 0
    capsys.readouterr()
    assert main(["--registry", registry, "plan", str(second)]) == 0
    out = capsys.readouterr().out
    assert "label in the name: Rev.B (document part: Pump manual)" in out
    assert "pending link to: default/Pump manual Rev.A.pdf revision 1" in out
    assert main(["--registry", registry, "export"]) == 0
    rows = list(csv.DictReader(io.StringIO(capsys.readouterr().out)))
    assert [(row["doc_id"], row["label"]) for row in rows] == [("Pump manual Rev.A.pdf", "Rev.A")]
    target = tmp_path / "register.json"
    assert main(["--registry", registry, "export", "--format", "json", "-o", str(target)]) == 0
    assert json.loads(target.read_text(encoding="utf-8"))["revisions"][0]["label"] == "Rev.A"
