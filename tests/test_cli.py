# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from revcite.cli import main

SPEC = " ".join(
    f"clause {i} the fastener torque for joint {i} shall be {i % 17} newton metres"
    for i in range(60)
)


def _run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    code = main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture
def files(tmp_path: Path) -> dict[str, Path]:
    rev_a = tmp_path / "Spec-RevA.pdf"
    rev_a.write_bytes(b"%PDF rev A")
    rev_b = tmp_path / "Spec-RevB.pdf"
    rev_b.write_bytes(b"%PDF rev B")
    text_a = tmp_path / "a.txt"
    text_a.write_text(SPEC, encoding="utf-8")
    text_b = tmp_path / "b.txt"
    text_b.write_text(SPEC.replace("joint 30 shall", "joint 30 must"), encoding="utf-8")
    return {"a": rev_a, "b": rev_b, "text_a": text_a, "text_b": text_b}


def test_plan_register_revisions_and_log(
    tmp_path: Path, files: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    reg = str(tmp_path / "reg")
    code, out, _ = _run(capsys, "--registry", reg, "plan", str(files["a"]), "--json")
    assert code == 0
    assert json.loads(out)["decision"] == "new_document"

    code, out, _ = _run(
        capsys,
        "--registry", reg, "register", str(files["a"]), "-d", "SPEC-1", "--label", "Rev.A",
        "--valid-from", "2026-01-01T00:00:00Z", "--text", str(files["text_a"]),
        "--actor", "u:1", "--title", "Fastener spec",
    )  # fmt: skip
    assert code == 0
    assert "new_document: default/SPEC-1 revision 1 (Rev.A)" in out

    code, out, _ = _run(
        capsys, "--registry", reg, "register", str(files["b"]), "-d", "SPEC-1",
        "--label", "Rev.B", "--json",
    )  # fmt: skip
    assert code == 0
    payload = json.loads(out)
    assert payload["decision"] == "new_revision"
    assert payload["revision"]["status"] == "current"

    code, out, _ = _run(capsys, "--registry", reg, "revisions", "-d", "SPEC-1")
    assert code == 0
    assert "Rev.A" in out
    assert "superseded" in out
    code, out, _ = _run(capsys, "--registry", reg, "revisions", "-d", "SPEC-1", "--json")
    assert [row["label"] for row in json.loads(out)] == ["Rev.A", "Rev.B"]

    code, out, _ = _run(capsys, "--registry", reg, "log", "--verify")
    assert code == 0
    assert "rev.registered" in out
    assert "verify: ok (4 events" in out
    code, out, _ = _run(capsys, "--registry", reg, "log", "--json", "--verify", "--limit", "2")
    payload = json.loads(out)
    assert len(payload["events"]) == 2
    assert payload["verify"]["ok"] is True
    code, out, _ = _run(capsys, "--registry", reg, "log", "--json")
    assert "verify" not in json.loads(out)


def test_plan_output_explains_matches(
    tmp_path: Path, files: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    reg = str(tmp_path / "reg")
    assert _run(capsys, "--registry", reg, "register", str(files["a"]), "--text",
                str(files["text_a"]))[0] == 0  # fmt: skip
    # Same bytes under another name: a duplicate.
    copy = tmp_path / "copy.pdf"
    copy.write_bytes(files["a"].read_bytes())
    code, out, _ = _run(capsys, "--registry", reg, "plan", str(copy))
    assert code == 0
    assert "decision: duplicate_of" in out
    assert "same bytes as: default/Spec-RevA.pdf revision 1" in out
    assert "warning:" in out
    # A renamed, slightly edited file: its text alone is close enough to continue the document
    # (two-way containment at least 0.94, ADR 0007). By default the link stays pending.
    code, out, _ = _run(
        capsys, "--registry", reg, "plan", str(files["b"]), "--text", str(files["text_b"])
    )
    assert "decision: unsure (outcome: unsure)" in out
    assert "pending link to: default/Spec-RevA.pdf revision 1" in out
    # With --auto-link, it continues the document automatically.
    code, out, _ = _run(
        capsys, "--registry", reg, "plan", str(files["b"]), "--text", str(files["text_b"]),
        "--auto-link",
    )  # fmt: skip
    assert "decision: new_revision (outcome: new_revision)" in out
    assert "continues: default/Spec-RevA.pdf revision 1, rule content" in out
    # The same file planned under the existing id: a new revision, with its similarity.
    code, out, _ = _run(
        capsys, "--registry", reg, "plan", str(files["b"]), "-d", "Spec-RevA.pdf",
        "--text", str(files["text_b"]),
    )  # fmt: skip
    assert "decision: new_revision" in out
    assert "compared with revision 1" in out
    assert "similarity to revision 1" in out
    # Registering it with --auto-link links the two documents: only the new one is in force.
    code, out, _ = _run(
        capsys, "--registry", reg, "register", str(files["b"]), "--text", str(files["text_b"]),
        "--auto-link",
    )  # fmt: skip
    assert code == 0
    assert out.startswith("new_revision: default/Spec-RevB.pdf revision 1")
    code, out, _ = _run(capsys, "--registry", reg, "revisions", "-d", "Spec-RevA.pdf")
    assert "superseded" in out
    # Registering a duplicate without --confirm fails.
    code, _, err = _run(capsys, "--registry", reg, "register", str(copy))
    assert code == 1
    assert "confirm" in err


def test_verify_failure_exit_code(
    tmp_path: Path, files: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    reg = tmp_path / "reg"
    assert _run(capsys, "--registry", str(reg), "register", str(files["a"]))[0] == 0
    with sqlite3.connect(reg / "registry.sqlite") as conn:
        conn.execute("DROP TRIGGER events_no_update")
        conn.execute("UPDATE events SET actor = 'mallory' WHERE seq = 2")
    code, out, _ = _run(capsys, "--registry", str(reg), "log", "--verify", "--shallow")
    assert code == 3
    assert "verify: FAILED" in out
    assert "problem: event 2" in out


def test_errors_are_reported(
    tmp_path: Path, files: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    missing = str(tmp_path / "missing")
    code, _, err = _run(capsys, "--registry", missing, "log")
    assert code == 1
    assert "no revcite registry" in err
    reg = str(tmp_path / "reg")
    code, _, err = _run(capsys, "--registry", reg, "plan", str(tmp_path / "nope.pdf"))
    assert code == 1
    assert "revcite: error" in err
    assert _run(capsys, "--registry", reg, "register", str(files["a"]))[0] == 0
    code, _, err = _run(capsys, "--registry", reg, "revisions", "-d", "unknown")
    assert code == 1
    assert "no document default/unknown" in err


def test_registry_from_environment(
    tmp_path: Path,
    files: dict[str, Path],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REVCITE_REGISTRY", str(tmp_path / "env-reg"))
    assert _run(capsys, "register", str(files["a"]))[0] == 0
    assert (tmp_path / "env-reg" / "registry.sqlite").exists()


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert "revcite 0.1.0" in capsys.readouterr().out
