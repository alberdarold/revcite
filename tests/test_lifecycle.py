# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Withdrawal, cancellation and purge (M4; ADR 0002, ADR 0003, ADR 0005), on an in-memory store."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest

from revcite import (
    CitationStatus,
    Decision,
    HistoryConflict,
    InvalidValidity,
    Locator,
    ManualClock,
    Registry,
    ReplaceInProgress,
    Revision,
    SharedContent,
    Status,
    SwitchAborted,
    SwitchIncomplete,
    filters,
)
from revcite.adapters import MemoryAdapter
from revcite.clock import from_ms
from revcite.units import DOC

from .conftest import DAY, SECOND

DELAY = 2 * SECOND


class Crash(BaseException):
    """A simulated process death."""


@pytest.fixture
def reg(tmp_path: Path, clock: ManualClock) -> Registry:
    return Registry.open(tmp_path / "r", clock=clock, switch_delay_ms=DELAY)


@pytest.fixture
def store() -> MemoryAdapter:
    return MemoryAdapter("text")


def _release(
    reg: Registry,
    store: MemoryAdapter,
    data: bytes,
    label: str,
    *,
    doc_id: str = "spec",
    valid_from: int | None = None,
    units: int = 2,
) -> Revision:
    plan = reg.plan("kb", doc_id, data)
    txn = reg.begin(
        plan,
        data,
        [store],
        label=label,
        valid_from=None if valid_from is None else from_ms(valid_from),
        confirm=True,
    )
    for index in range(units):
        unit = txn.unit_payload(Locator(page=1, chunk=index), unit_hash=f"{label}-{index}")
        store.write(unit.unit_id, {"text": f"{label} chunk {index}", **unit.fields})
    return txn.commit()


def _visible(reg: Registry, store: MemoryAdapter, **kwargs: object) -> list[int]:
    """Revision numbers the store returns for a registry filter."""
    rf = reg.filter(**kwargs)  # type: ignore[arg-type]
    return sorted({int(str(p["rc_seq"])) for p in store.scan(rf.expr, ["rc_seq"])})


def _resolved(reg: Registry, **kwargs: object) -> list[int]:
    found = reg.resolve("kb", "spec", **kwargs)  # type: ignore[arg-type]
    return [] if found is None else [found.seq]


def _agree(reg: Registry, store: MemoryAdapter, times: Sequence[int]) -> None:
    """The store and the registry agree in every mode at these times."""
    assert _visible(reg, store) == _resolved(reg)
    for t in times:
        for mode in ("valid", "recorded"):
            when = from_ms(t)
            expected = _resolved(reg, at=when, time=mode)
            assert _visible(reg, store, as_of=when, time=mode) == expected, (t, mode)


# -- withdrawal -----------------------------------------------------------------------------


def test_withdraw_now(reg: Registry, store: MemoryAdapter, clock: ManualClock) -> None:
    rev = _release(reg, store, b"v1", "Rev.A")
    before = clock.now_ms()
    clock.advance(DAY)
    citation = reg.pin(next(iter(store.points.values())))
    withdrawn = reg.withdraw("kb", "spec", [store])
    assert withdrawn.seq == rev.seq
    assert withdrawn.valid_to_reason == "withdrawn"
    assert reg.status(withdrawn) == Status.WITHDRAWN
    assert reg.resolve("kb", "spec") is None
    assert _visible(reg, store) == []
    _agree(reg, store, [before, before + DAY // 2, clock.now_ms() - 1, clock.now_ms() + DAY])
    result = reg.check(citation)
    assert result.status is CitationStatus.WITHDRAWN
    assert result.current_seq is None
    assert reg.pending_operations() == []
    assert reg.verify_log().ok
    assert any(event.type == "rev.withdrawn" for event in reg.log())


def test_backdated_and_future_withdrawals(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    released = _release(reg, store, b"v1", "Rev.A").recorded_at
    clock.advance(10 * DAY)
    asked = clock.now_ms()
    reg.withdraw("kb", "spec", [store], at=from_ms(asked - 3 * DAY))  # backdated
    assert _resolved(reg, at=from_ms(asked - 4 * DAY), time="valid") == [1]
    assert _resolved(reg, at=from_ms(asked - 2 * DAY), time="valid") == []
    # What revcite answered two days ago, before the withdrawal was recorded:
    assert _resolved(reg, at=from_ms(asked - 2 * DAY), time="recorded") == [1]
    _agree(reg, store, [released, asked - 4 * DAY, asked - 2 * DAY, asked, clock.now_ms()])

    _release(reg, store, b"v2", "Rev.B", doc_id="other")
    effective = clock.now_ms() + 5 * DAY
    future = reg.withdraw("kb", "other", [store], at=from_ms(effective))
    assert reg.status(future) == Status.CURRENT
    clock.set(effective)
    assert reg.status(reg.revisions("kb", "other")[0]) == Status.WITHDRAWN
    assert reg.verify_log().ok


def test_withdrawal_rules(reg: Registry, store: MemoryAdapter, clock: ManualClock) -> None:
    with pytest.raises(ValueError, match="unknown document"):
        reg.withdraw("kb", "spec", [store])
    first = _release(reg, store, b"v1", "Rev.A").recorded_at
    with pytest.raises(HistoryConflict, match="took effect after the withdrawal date"):
        reg.withdraw("kb", "spec", [store], at=from_ms(first - DAY))
    with pytest.raises(ValueError, match="pass the stores"):
        reg.withdraw("kb", "spec", [])
    clock.advance(DAY)
    second = _release(reg, store, b"v2", "Rev.B").recorded_at
    with pytest.raises(HistoryConflict, match="took effect after the withdrawal date"):
        reg.withdraw("kb", "spec", [store], at=from_ms(second - 1))
    effective = clock.now_ms() + 7 * DAY
    _release(reg, store, b"v3", "Rev.C", valid_from=effective)
    with pytest.raises(HistoryConflict, match="cancel it first"):
        reg.withdraw("kb", "spec", [store])
    withdrawn = reg.withdraw("kb", "spec", [store], cancel_scheduled=True)
    assert withdrawn.seq == 2
    statuses = {rev.label: reg.status(rev) for rev in reg.revisions("kb", "spec")}
    assert statuses == {
        "Rev.A": Status.SUPERSEDED,
        "Rev.B": Status.WITHDRAWN,
        "Rev.C": Status.CANCELLED,
    }
    _agree(reg, store, [first, second, clock.now_ms(), effective + DAY])
    with pytest.raises(InvalidValidity, match="no revision is in force"):
        reg.withdraw("kb", "spec", [store])
    assert reg.verify_log().ok


def test_registry_only_documents(reg: Registry, clock: ManualClock) -> None:
    reg.register(reg.plan("kb", "memo", b"m1"), b"m1", label="1")
    clock.advance(DAY)
    assert reg.withdraw("kb", "memo").valid_to_reason == "withdrawn"
    assert reg.resolve("kb", "memo") is None
    assert reg.verify_log().ok


def test_a_failed_withdrawal_is_undone(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    _release(reg, store, b"v1", "Rev.A")
    clock.advance(DAY)

    def broken(step: str) -> None:
        if step == "withdraw:1:text":
            raise OSError("store unreachable")

    reg._hook = broken
    with pytest.raises(SwitchAborted, match="undone"):
        reg.withdraw("kb", "spec", [store])
    reg._hook = lambda _step: None
    assert reg.status(reg.revisions("kb", "spec")[0]) == Status.CURRENT
    assert _visible(reg, store) == [1]
    assert reg.pending_operations() == []
    assert [event.type for event in reg.log()][-1] == "op.undone"
    assert reg.verify_log().ok
    reg.withdraw("kb", "spec", [store])  # the lease was released
    assert reg.resolve("kb", "spec") is None


def test_a_failed_undo_is_finished_by_recover(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    _release(reg, store, b"v1", "Rev.A")
    clock.advance(DAY)

    def broken(step: str) -> None:
        if step in ("withdraw:1:text", "undo-withdraw:1:text"):
            raise OSError("store unreachable")

    reg._hook = broken
    with pytest.raises(SwitchIncomplete, match="run recover"):
        reg.withdraw("kb", "spec", [store])
    reg._hook = lambda _step: None
    (pending,) = reg.pending_operations()
    assert (pending.op, pending.status) == ("withdraw", "undoing")
    with pytest.raises(ReplaceInProgress, match="pending"):
        reg.begin(reg.plan("kb", "spec", b"v2"), b"v2", [store])
    report = reg.recover([store])
    assert report.operations_undone == ((pending.doc_key, "withdraw"),)
    assert reg.status(reg.revisions("kb", "spec")[0]) == Status.CURRENT
    assert _visible(reg, store) == [1]
    assert reg.verify_log().ok


def test_a_crash_after_recording_is_rolled_forward(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    doc_key = _release(reg, store, b"v1", "Rev.A").doc_key
    clock.advance(DAY)

    def crash(step: str) -> None:
        if step == "withdraw:1:text":
            raise Crash

    reg._hook = crash
    with pytest.raises(Crash):
        reg.withdraw("kb", "spec", [store])
    reg._hook = lambda _step: None
    assert len(reg.pending_operations()) == 1
    assert reg.recover([MemoryAdapter("other")]).skipped  # the text store is needed
    clock.advance(DAY)  # recovery comes late: the stores catch up after T
    report = reg.recover([store])
    assert report.operations == ((doc_key, "withdraw"),)
    assert reg.pending_operations() == []
    assert _visible(reg, store) == []
    assert any(event.type == "op.late" for event in reg.log())
    assert reg.verify_log().ok


# -- cancellation ---------------------------------------------------------------------------


def test_cancel_a_scheduled_revision(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    _release(reg, store, b"v1", "Rev.A")
    clock.advance(DAY)
    released_b = clock.now_ms()
    effective = clock.now_ms() + 7 * DAY
    _release(reg, store, b"v2", "Rev.B", valid_from=effective)
    pinned = reg.pin(next(p for p in store.points.values() if p["rc_seq"] == 2))
    clock.advance(DAY)
    cancelled = reg.cancel("kb", "spec", "Rev.B", [store])
    assert reg.status(cancelled) == Status.CANCELLED
    assert reg.check(pinned).status is CitationStatus.CANCELLED
    current = reg.revisions("kb", "spec")[0]
    assert reg.status(current) == Status.CURRENT
    assert current.valid_to_reason is None
    clock.set(effective + DAY)
    assert _resolved(reg) == [1]
    _agree(reg, store, [released_b + 1, effective, effective + DAY, clock.now_ms() + DAY])
    # Rescheduling is cancel plus a new release of the same file.
    _release(reg, store, b"v2", "Rev.B2", valid_from=clock.now_ms() + DAY)
    assert reg.verify_log().ok


def test_cancellation_rules(reg: Registry, store: MemoryAdapter, clock: ManualClock) -> None:
    _release(reg, store, b"v1", "Rev.A")
    with pytest.raises(ValueError, match="no revision 9"):
        reg.cancel("kb", "spec", 9, [store])
    reg.begin(reg.plan("kb", "spec", b"draft"), b"draft", [store]).abort()
    with pytest.raises(InvalidValidity, match="not a released revision"):
        reg.cancel("kb", "spec", 2, [store])
    with pytest.raises(ValueError, match=r"no revision 'Rev\.Z'"):
        reg.cancel("kb", "spec", "Rev.Z", [store])
    with pytest.raises(HistoryConflict, match="before the cancellation"):
        reg.cancel("kb", "spec", "Rev.A", [store])  # already in force
    # Takes effect 3 s from now; the release itself waits 2 s, so a cancellation planned then
    # would only switch after the revision took effect.
    _release(reg, store, b"v2", "Rev.B", valid_from=clock.now_ms() + DELAY + SECOND)
    with pytest.raises(HistoryConflict, match="before the cancellation"):
        reg.cancel("kb", "spec", "Rev.B", [store])  # takes effect within the switch delay
    assert reg.verify_log().ok


def test_cancel_between_two_scheduled_revisions(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    _release(reg, store, b"v1", "Rev.A")
    first = clock.now_ms() + 5 * DAY
    second = clock.now_ms() + 10 * DAY
    _release(reg, store, b"v2", "Rev.B", valid_from=first)
    _release(reg, store, b"v3", "Rev.C", valid_from=second)
    reg.cancel("kb", "spec", "Rev.B", [store])
    revs = {rev.label: rev for rev in reg.revisions("kb", "spec")}
    assert revs["Rev.A"].valid_to == second  # Rev.A now runs until Rev.C takes effect
    assert revs["Rev.A"].valid_to_reason == "superseded"
    _agree(reg, store, [first - 1, first, second - 1, second, second + DAY])
    assert reg.verify_log().ok


# -- purge ----------------------------------------------------------------------------------


def test_purge_removes_everything(reg: Registry, store: MemoryAdapter, clock: ManualClock) -> None:
    _release(reg, store, b"secret v1", "Rev.A", doc_id="cv-person.pdf")
    clock.advance(DAY)
    second = _release(reg, store, b"secret v2", "Rev.B", doc_id="cv-person.pdf")
    keep_key = _release(reg, store, b"other", "1", doc_id="keep.pdf").doc_key
    keep_points = {k for k, v in store.points.items() if v[DOC] == keep_key}
    citation = reg.pin(next(p for p in store.points.values() if p["rc_seq"] == 2))
    blobs = [rev.rev_id for rev in reg.revisions("kb", "cv-person.pdf")]
    doc_key = second.doc_key

    report = reg.purge("kb", "cv-person.pdf", [store])
    assert (report.doc_key, report.revisions, report.blobs_deleted) == (doc_key, 2, 2)
    assert report.units == {"text": 4}
    assert len(report.unit_ids["text"]) == 4
    assert store.count(filters.document(doc_key)) == 0
    assert all(p.get(DOC) != doc_key for p in store.points.values())
    assert all(k in store.points for k in keep_points)
    assert all(not reg.blobs.exists(str(rev_id)) for rev_id in blobs)
    assert reg.document("kb", "cv-person.pdf") is None
    assert reg.revisions("kb", "cv-person.pdf") == []
    assert reg.check(citation).status is CitationStatus.PURGED
    assert reg.verify_log().ok
    # Nothing that names the document remains in the registry file or its log.
    with sqlite3.connect(reg.root / "registry.sqlite") as conn:
        dump = "\n".join(conn.iterdump())
    assert "cv-person" not in dump
    assert "Rev.A" not in dump
    tombstone = [event for event in reg.log() if event.type == "doc.purged"]
    assert tombstone[0].body["reason"] == "erasure-request"
    assert json.dumps(tombstone[0].body).count("cv-person") == 0
    # The same id can be used again: it is a new document.
    assert reg.plan("kb", "cv-person.pdf", b"secret v1").decision == Decision.NEW_DOCUMENT


def test_purge_and_shared_files(reg: Registry, clock: ManualClock) -> None:
    reg.register(reg.plan("kb", "a", b"same bytes"), b"same bytes")
    duplicate = reg.plan("kb", "b", b"same bytes")
    assert duplicate.decision == Decision.DUPLICATE_OF
    reg.register(duplicate, b"same bytes", confirm=True)
    shared = reg.revisions("kb", "a")[0].rev_id
    assert shared is not None
    with pytest.raises(SharedContent, match="kb/b") as refused:
        reg.purge("kb", "a")
    assert refused.value.documents == (("kb", "b"),)
    assert refused.value.rev_ids == (shared,)
    assert shared in str(refused.value)
    report = reg.purge("kb", "a", include_duplicates=True)
    assert report.also_purged == (("kb", "b"),)
    assert report.shared_files == (shared,)
    assert report.blobs_deleted == 1
    assert reg.document("kb", "b") is None
    assert list(reg.blobs.ids()) == []
    assert reg.verify_log().ok


def test_purge_rules(reg: Registry, store: MemoryAdapter) -> None:
    _release(reg, store, b"v1", "Rev.A")
    with pytest.raises(ValueError, match="short code"):
        reg.purge("kb", "spec", [store], reason="Mario asked us to delete it")
    with pytest.raises(ValueError, match="pass the stores"):
        reg.purge("kb", "spec", [])
    txn = reg.begin(reg.plan("kb", "spec", b"v2"), b"v2", [store])
    with pytest.raises(ReplaceInProgress):
        reg.purge("kb", "spec", [store])
    txn.abort()
    assert reg.purge("kb", "spec", [store], reason="retention-expired").revisions == 2


def test_a_crashed_purge_is_finished_by_recover(reg: Registry, store: MemoryAdapter) -> None:
    doc_key = _release(reg, store, b"v1", "Rev.A").doc_key

    def crash(step: str) -> None:
        if step == "purge:text":
            raise Crash

    reg._hook = crash
    with pytest.raises(Crash):
        reg.purge("kb", "spec", [store])
    reg._hook = lambda _step: None
    with pytest.raises(ReplaceInProgress):
        reg.withdraw("kb", "spec", [store])
    report = reg.recover([store])
    assert report.operations == ((doc_key, "purge"),)
    assert reg.document("kb", "spec") is None
    tombstone = next(event for event in reg.log() if event.type == "doc.purged")
    assert tombstone.body["reason"] == "erasure-request"
    assert tombstone.body["recovered"] is True
    assert reg.verify_log().ok
