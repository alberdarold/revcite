# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The hash-chained audit log: any edit must be detected."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from revcite import ManualClock, Registry
from revcite.events import event_hash, genesis_hash, verify_chain
from revcite.model import Event

from .conftest import SECOND, T0

FIELDS = ["at", "actor", "type", "doc_key", "rev_seq", "body", "prev_hash", "hash"]


def _populate(root: Path, clock: ManualClock) -> int:
    with Registry.open(root, clock=clock) as reg:
        for index in range(4):
            clock.advance(SECOND)
            data = f"version {index}".encode()
            doc = f"doc-{index % 2}.pdf"
            reg.register(reg.plan("ns", doc, data), data, label=f"L{index}", actor="u:1")
        return len(reg.log())


@contextmanager
def _connect(root: Path) -> Iterator[sqlite3.Connection]:
    """Open the database the way an attacker with file access would, without the guards."""
    with closing(sqlite3.connect(root / "registry.sqlite")) as conn, conn:
        conn.execute("DROP TRIGGER IF EXISTS events_no_update")
        conn.execute("DROP TRIGGER IF EXISTS events_no_delete")
        yield conn


def _tamper(root: Path, seq: int, field: str) -> None:
    with _connect(root) as conn:
        if field == "body":
            (body,) = conn.execute("SELECT body FROM events WHERE seq = ?", (seq,)).fetchone()
            changed = json.loads(body)
            changed["tampered"] = True
            conn.execute("UPDATE events SET body = ? WHERE seq = ?", (json.dumps(changed), seq))
        elif field in ("prev_hash", "hash"):
            conn.execute(f"UPDATE events SET {field} = ? WHERE seq = ?", ("0" * 64, seq))  # noqa: S608
        else:
            statements = {
                "at": "UPDATE events SET at = at + 1 WHERE seq = ?",
                "actor": "UPDATE events SET actor = 'mallory' WHERE seq = ?",
                "type": "UPDATE events SET type = type || '.x' WHERE seq = ?",
                "doc_key": "UPDATE events SET doc_key = 'f00d' WHERE seq = ?",
                "rev_seq": "UPDATE events SET rev_seq = COALESCE(rev_seq, 0) + 1 WHERE seq = ?",
            }
            conn.execute(statements[field], (seq,))


def test_a_fresh_log_verifies(registry: Registry, clock: ManualClock) -> None:
    clock.advance(SECOND)
    registry.register(registry.plan("ns", "a", b"1"), b"1")
    report = registry.verify_log()
    assert report.ok
    assert report.events == 3
    assert report.head == registry.head()
    assert report.problems == ()


@settings(max_examples=60, deadline=None)
@given(st.data())
def test_any_edit_of_any_event_is_detected(data: st.DataObject) -> None:
    clock = ManualClock(T0)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        total = _populate(root, clock)
        seq = data.draw(st.integers(min_value=1, max_value=total), label="event")
        field = data.draw(st.sampled_from(FIELDS), label="field")
        _tamper(root, seq, field)
        with Registry.open(root, clock=clock, create=False) as reg:
            report = reg.verify_log(deep=False)
        assert not report.ok
        assert report.first_bad_seq == seq


def test_recomputing_one_hash_breaks_the_next_link(tmp_path: Path, clock: ManualClock) -> None:
    _populate(tmp_path, clock)
    with Registry.open(tmp_path, clock=clock) as reg:
        event = reg.log()[1]
    forged = event_hash(
        event.prev_hash,
        seq=event.seq,
        at=event.at,
        actor="mallory",
        type_=event.type,
        doc_key=event.doc_key,
        rev_seq=event.rev_seq,
        body=event.body,
    )
    with _connect(tmp_path) as conn:
        conn.execute("UPDATE events SET actor = 'mallory', hash = ? WHERE seq = 2", (forged,))
    with Registry.open(tmp_path, clock=clock) as reg:
        report = reg.verify_log(deep=False)
    assert not report.ok
    assert report.first_bad_seq == 3
    assert "link" in report.problems[0]


def test_deleting_an_event_is_detected(tmp_path: Path, clock: ManualClock) -> None:
    _populate(tmp_path, clock)
    with _connect(tmp_path) as conn:
        conn.execute("DELETE FROM events WHERE seq = 3")
    with Registry.open(tmp_path, clock=clock) as reg:
        report = reg.verify_log()
    assert not report.ok
    assert report.first_bad_seq == 4
    assert "expected number 3" in report.problems[0]


def test_truncation_needs_an_expected_head(tmp_path: Path, clock: ManualClock) -> None:
    total = _populate(tmp_path, clock)
    with Registry.open(tmp_path, clock=clock) as reg:
        head = reg.head()
    with _connect(tmp_path) as conn:
        conn.execute("DELETE FROM events WHERE seq = ?", (total,))
    with Registry.open(tmp_path, clock=clock) as reg:
        assert reg.verify_log(deep=False).ok  # the shortened chain is consistent in itself
        report = reg.verify_log(expected_head=head)
    assert not report.ok
    assert "expected head" in report.problems[0]


def test_a_rebuilt_chain_is_caught_only_by_the_external_head(
    tmp_path: Path, clock: ManualClock
) -> None:
    _populate(tmp_path, clock)
    with Registry.open(tmp_path, clock=clock) as reg:
        head = reg.head()
        genesis = genesis_hash(reg.registry_id)
        events = reg.log()
    # An attacker edits event 2 and recomputes every hash after it.
    with _connect(tmp_path) as conn:
        prev = genesis
        for event in events:
            actor = "mallory" if event.seq == 2 else event.actor
            digest = event_hash(
                prev,
                seq=event.seq,
                at=event.at,
                actor=actor,
                type_=event.type,
                doc_key=event.doc_key,
                rev_seq=event.rev_seq,
                body=event.body,
            )
            conn.execute(
                "UPDATE events SET actor = ?, prev_hash = ?, hash = ? WHERE seq = ?",
                (actor, prev, digest, event.seq),
            )
            prev = digest
    with Registry.open(tmp_path, clock=clock) as reg:
        assert reg.verify_log().ok
        assert not reg.verify_log(expected_head=head).ok


@pytest.mark.parametrize(
    ("statement", "problem"),
    [
        ("UPDATE revisions SET valid_from = valid_from - 1 WHERE seq = 1", "valid_from"),
        ("UPDATE revisions SET label = 'forged' WHERE seq = 2", "label"),
        ("UPDATE revisions SET rev_id = 'sha256:' || substr(rev_id, 8) || '' WHERE 0", None),
        ("UPDATE documents SET doc_id = 'renamed.pdf' WHERE doc_id = 'doc-0.pdf'", "doc_id"),
        ("UPDATE documents SET namespace = 'other'", "namespace"),
        ("UPDATE documents SET salt = NULL", "salt"),
        ("UPDATE revisions SET valid_to_reason = NULL WHERE seq = 1", "valid_to_reason"),
        ("UPDATE revisions SET state = 'aborted' WHERE seq = 2", "state"),
        (
            "INSERT INTO revisions SELECT doc_key, 99, rev_id, size, mime, NULL, state, "
            "valid_from + 5, valid_to, valid_to_recorded_at, valid_to_prev, valid_to_reason, "
            "recorded_at, retired_at, supersedes, approved_by, approved_at, source_uri, "
            "created_by, created_at, change_note, unit_count, units_root, index_state, "
            "blob_present FROM revisions WHERE seq = 2",
            "no registration event",
        ),
        ("DELETE FROM revisions WHERE seq = 2", "missing from the table"),
    ],
)
def test_deep_verification_catches_table_edits(
    tmp_path: Path, clock: ManualClock, statement: str, problem: str | None
) -> None:
    _populate(tmp_path, clock)
    with sqlite3.connect(tmp_path / "registry.sqlite") as conn:
        conn.execute(statement)
    with Registry.open(tmp_path, clock=clock) as reg:
        assert reg.verify_log(deep=False).ok
        report = reg.verify_log()
    if problem is None:
        assert report.ok
    else:
        assert not report.ok
        assert any(problem in line for line in report.problems), report.problems


def test_deep_verification_catches_a_document_without_event(
    tmp_path: Path, clock: ManualClock
) -> None:
    _populate(tmp_path, clock)
    with sqlite3.connect(tmp_path / "registry.sqlite") as conn:
        conn.execute(
            "INSERT INTO documents (doc_key, namespace, doc_id, created_at, salt, next_seq) "
            "VALUES ('ghost', 'ns', 'ghost.pdf', 0, x'00', 1)"
        )
        conn.execute("UPDATE documents SET purged_at = 1 WHERE doc_key = 'ghost'")
    with Registry.open(tmp_path, clock=clock) as reg:
        report = reg.verify_log()
    assert not report.ok
    assert any("no creation event" in line for line in report.problems)


def test_the_library_cannot_change_events(tmp_path: Path, clock: ManualClock) -> None:
    _populate(tmp_path, clock)
    with sqlite3.connect(tmp_path / "registry.sqlite") as conn:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("UPDATE events SET actor = 'x' WHERE seq = 1")
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM events WHERE seq = 1")


def test_verify_chain_handles_garbage_hashes() -> None:
    event = Event(1, 0, None, "x", None, None, {}, "not-hex", "0" * 64)
    report = verify_chain([event], genesis="not-hex")
    assert not report.ok
    assert report.first_bad_seq == 1


def test_replay_reports_malformed_events(tmp_path: Path, clock: ManualClock) -> None:
    _populate(tmp_path, clock)
    with Registry.open(tmp_path, clock=clock) as reg:
        genesis = genesis_hash(reg.registry_id)
        events = reg.log()
    # Rebuild a consistent chain whose registration events lack a revision number or point
    # at an unknown revision: the chain verifies, the replay does not.
    with _connect(tmp_path) as conn:
        prev = genesis
        for event in events:
            body = dict(event.body)
            if event.type == "rev.registered" and event.seq == 3:
                body.pop("seq")
            ended_value = body.get("ended")
            if event.type == "rev.registered" and isinstance(ended_value, dict):
                ended = dict(ended_value)
                ended["seq"] = 77
                body["ended"] = ended
            digest = event_hash(
                prev,
                seq=event.seq,
                at=event.at,
                actor=event.actor,
                type_=event.type,
                doc_key=event.doc_key,
                rev_seq=event.rev_seq,
                body=body,
            )
            conn.execute(
                "UPDATE events SET body = ?, prev_hash = ?, hash = ? WHERE seq = ?",
                (json.dumps(body), prev, digest, event.seq),
            )
            prev = digest
    with Registry.open(tmp_path, clock=clock) as reg:
        report = reg.verify_log()
    assert not report.ok
    assert any("no revision number" in line for line in report.problems)
    assert any("unknown revision" in line for line in report.problems)
