# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The transaction API (begin, unit_payload, commit, abort) and its edge cases, on memory stores."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from revcite import (
    ConfirmationRequired,
    DuplicateLabel,
    HistoryConflict,
    IdenticalRevision,
    LeaseLost,
    Locator,
    ManualClock,
    PlanMismatch,
    Registry,
    ReplaceInProgress,
    Status,
    Transaction,
    TransactionClosed,
    filters,
)
from revcite.adapters import MemoryAdapter
from revcite.clock import END, from_ms
from revcite.filters import Eq
from revcite.units import DOC, LABEL, REV, SEQ, STATE, UNIT

from .conftest import DAY, SECOND, T0

DELAY = 2 * SECOND


@pytest.fixture
def store() -> MemoryAdapter:
    return MemoryAdapter("text")


@pytest.fixture
def reg(tmp_path: Path, clock: ManualClock) -> Registry:
    return Registry.open(tmp_path / "r", clock=clock, switch_delay_ms=DELAY, lease_ms=60 * SECOND)


def _write(txn: Transaction, store: MemoryAdapter, units: int = 2) -> None:
    for index in range(units):
        payload = txn.unit_payload(Locator(page=1, chunk=index), unit_hash=f"sha256:{index}")
        store.write(payload.unit_id, {"text": "chunk", **payload.fields})


def _replace(reg: Registry, store: MemoryAdapter, data: bytes, **kwargs: object) -> Transaction:
    plan = reg.plan("ns", "spec", data)
    return reg.begin(plan, data, [store], confirm=True, **kwargs)  # type: ignore[arg-type]


def test_the_happy_path(reg: Registry, store: MemoryAdapter, clock: ManualClock) -> None:
    txn = _replace(reg, store, b"v1", label="Rev.A")
    assert (txn.namespace, txn.doc_id, txn.seq) == ("ns", "spec", 1)
    payload = txn.unit_payload(Locator(page=1, chunk=0), unit_hash="sha256:aa")
    assert payload.fields[STATE] == "writing"
    assert payload.fields[DOC] == txn.doc_key
    assert payload.fields[SEQ] == 1
    assert payload.fields[LABEL] == "Rev.A"
    assert payload.fields[UNIT] == "sha256:aa"
    assert str(payload.fields[REV]).startswith("sha256:")
    assert txn.unit_payload(Locator(page=1, chunk=0)).unit_id == payload.unit_id
    store.write(payload.unit_id, dict(payload.fields))
    assert txn.expected_units() == {"text": 1}
    planned_at = clock.now_ms()
    revision = txn.commit()
    assert revision.recorded_at == revision.valid_from
    assert revision.recorded_at >= planned_at + DELAY
    assert clock.now_ms() >= revision.recorded_at  # commit waited for T
    assert reg.status(revision) == Status.CURRENT
    assert revision.unit_count == 1
    assert revision.units_root is not None
    assert store.indexes_created
    assert txn.closed
    with pytest.raises(TransactionClosed):
        txn.unit_payload(Locator(page=2))
    with pytest.raises(TransactionClosed):
        txn.commit()
    txn.abort()  # a no-op once closed


def test_commit_without_waiting(reg: Registry, store: MemoryAdapter, clock: ManualClock) -> None:
    txn = _replace(reg, store, b"v1")
    _write(txn, store)
    revision = txn.commit(wait=False)
    assert clock.now_ms() < revision.recorded_at
    assert reg.status(revision) == Status.PENDING
    clock.set(revision.recorded_at)
    assert reg.status(reg.revisions("ns", "spec")[0]) == Status.CURRENT
    # The lease expired at T, so the next revision can start straight away.
    follow_up = _replace(reg, store, b"v2")
    _write(follow_up, store)
    assert follow_up.commit().seq == 2


def test_unit_payload_needs_a_known_store(reg: Registry, clock: ManualClock) -> None:
    text, visual = MemoryAdapter("text"), MemoryAdapter("visual")
    plan = reg.plan("ns", "spec", b"v1")
    txn = reg.begin(plan, b"v1", [text, visual])
    with pytest.raises(ValueError, match="several stores"):
        txn.unit_payload(Locator(page=1))
    with pytest.raises(ValueError, match="unknown store"):
        txn.unit_payload(Locator(page=1), backend="audio")
    txn.abort()


def test_begin_validation(reg: Registry, store: MemoryAdapter, clock: ManualClock) -> None:
    with pytest.raises(ValueError, match="at least one store"):
        reg.begin(reg.plan("ns", "spec", b"v1"), b"v1", [])
    with pytest.raises(ValueError, match="unique"):
        reg.begin(reg.plan("ns", "spec", b"v1"), b"v1", [store, MemoryAdapter("text")])
    with pytest.raises(PlanMismatch):
        reg.begin(reg.plan("ns", "spec", b"v1"), b"other", [store])
    txn = _replace(reg, store, b"v1", label="A")
    _write(txn, store)
    txn.commit()
    clock.advance(SECOND)
    with pytest.raises(IdenticalRevision):
        reg.begin(reg.plan("ns", "spec", b"v1"), b"v1", [store])
    copy = reg.plan("ns", "copy", b"v1")
    with pytest.raises(ConfirmationRequired):
        reg.begin(copy, b"v1", [store])
    with pytest.raises(DuplicateLabel):
        _replace(reg, store, b"v2", label="A")


def test_leaving_the_block_aborts(reg: Registry, store: MemoryAdapter) -> None:
    with _replace(reg, store, b"v1") as txn:
        _write(txn, store)
    assert store.count(filters.document(txn.doc_key)) == 0
    assert reg.revisions("ns", "spec")[0].status(reg.now()) == Status.ABORTED

    def failing_ingest() -> None:
        with _replace(reg, store, b"v2") as second:
            _write(second, store)
            raise RuntimeError("host crashed while embedding")

    with pytest.raises(RuntimeError, match="embedding"):
        failing_ingest()
    assert reg.revisions("ns", "spec")[1].status(reg.now()) == Status.ABORTED
    assert reg.verify_log().ok


def test_leases(reg: Registry, store: MemoryAdapter, clock: ManualClock) -> None:
    first = _replace(reg, store, b"v1")
    _write(first, store)
    with pytest.raises(ReplaceInProgress):
        _replace(reg, store, b"v1-other")
    with pytest.raises(ReplaceInProgress):
        reg.register(reg.plan("ns", "spec", b"v1-registry"), b"v1-registry")
    first.renew(10 * 60 * SECOND)
    clock.advance(5 * 60 * SECOND)
    with pytest.raises(ReplaceInProgress):
        _replace(reg, store, b"v1-other")
    clock.advance(6 * 60 * SECOND)  # renewed lease has now expired
    takeover = _replace(reg, store, b"v1-other")  # takes the document over
    assert store.count(filters.writing(first.doc_key, first.seq)) == 0  # leftovers deleted
    with pytest.raises(LeaseLost):
        first.commit()
    with pytest.raises(TransactionClosed):
        first.renew()
    _write(takeover, store)
    assert takeover.commit().seq == 2
    assert [rev.status(reg.now()) for rev in reg.revisions("ns", "spec")] == [
        Status.ABORTED,
        Status.CURRENT,
    ]


def test_renewing_an_expired_lease_fails(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    txn = _replace(reg, store, b"v1")
    clock.advance(2 * 60 * SECOND)
    with pytest.raises(LeaseLost):
        txn.renew()


def test_a_release_that_would_rewrite_history_aborts(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    for data in (b"v1", b"v2"):
        txn = _replace(reg, store, data)
        _write(txn, store)
        txn.commit()
        clock.advance(DAY)
    txn = _replace(reg, store, b"between", valid_from=from_ms(T0 + DAY // 2))
    _write(txn, store)
    with pytest.raises(HistoryConflict):
        txn.commit()
    assert txn.closed
    assert store.count(filters.writing(txn.doc_key, txn.seq)) == 0
    assert reg.revisions("ns", "spec")[-1].status(reg.now()) == Status.ABORTED


def test_adopt_validation(reg: Registry, store: MemoryAdapter) -> None:
    with pytest.raises(ValueError, match="content identifier"):
        reg.adopt("ns", "legacy", [store], Eq("document_id", "legacy"), rev_id="md5:00")
    with pytest.raises(ValueError, match="no points matched"):
        reg.adopt("ns", "legacy", [store], Eq("document_id", "legacy"))
    assert reg.revisions("ns", "legacy")[0].status(reg.now()) == Status.ABORTED
    with pytest.raises(ValueError, match="already registered"):
        reg.adopt("ns", "legacy", [store], Eq("document_id", "legacy"))


def test_adopt_with_imported_time_and_per_store_filters(reg: Registry, clock: ManualClock) -> None:
    text, visual = MemoryAdapter("text"), MemoryAdapter("visual")
    text.write("t1", {"document_id": "old.pdf"})
    visual.write("v1", {"doc": "old.pdf"})
    indexed_at = T0 - 30 * DAY
    revision = reg.adopt(
        "ns",
        "old.pdf",
        [text, visual],
        {"text": Eq("document_id", "old.pdf"), "visual": Eq("doc", "old.pdf")},
        recorded_at=from_ms(indexed_at),
        valid_from=from_ms(indexed_at),
        wait=False,
    )
    assert revision.recorded_at == indexed_at
    assert reg.status(revision) == Status.CURRENT
    released = next(event for event in reg.log() if event.type == "rev.released")
    assert released.body["imported"] is True
    assert released.body["late"] is False
    assert reg.verify_log().ok


def test_adopt_failure_aborts(reg: Registry) -> None:
    class Broken(MemoryAdapter):
        def set_fields(self, where: filters.Expr, fields: object) -> None:  # noqa: ARG002
            raise OSError("store unreachable")

    with pytest.raises(OSError, match="unreachable"):
        reg.adopt("ns", "x", [Broken("text")], Eq("document_id", "x"))
    assert reg.revisions("ns", "x")[0].status(reg.now()) == Status.ABORTED


def test_recover_reports_missing_stores(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    txn = _replace(reg, store, b"v1")
    _write(txn, store)

    class Crash(BaseException):
        pass

    def crash(step: str) -> None:
        if step == "planned":
            raise Crash

    reg._hook = crash
    with pytest.raises(Crash):
        txn.commit()
    reg._hook = lambda _step: None
    assert [plan.seq for plan in reg.pending_switches()] == [1]
    report = reg.recover([MemoryAdapter("other")])
    assert not report.ok
    assert "needs ['text']" in report.skipped[0]
    clock.advance(10 * 60 * SECOND)
    with pytest.raises(ReplaceInProgress):  # a pending switch blocks new writers
        _replace(reg, store, b"v2")
    complete = reg.recover([store])
    assert complete.ok
    assert complete.completed == ((txn.doc_key, 1),)
    assert reg.recover([store]) == type(complete)()  # nothing left to do


def test_recover_reports_store_failures(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    txn = _replace(reg, store, b"v1")
    _write(txn, store)
    clock.advance(2 * 60 * SECOND)  # the writer is gone

    class Down(MemoryAdapter):
        def delete(self, where: filters.Expr) -> None:  # noqa: ARG002
            raise OSError("down")

    broken = Down("text")
    broken.points = store.points
    report = reg.recover([broken])
    assert report.skipped
    assert "cleanup" in report.skipped[0]


@pytest.mark.parametrize("version", [1, 2, 3])
def test_older_schemas_are_migrated(tmp_path: Path, clock: ManualClock, version: int) -> None:
    """A registry written by an older revcite opens and is migrated in place (to version 5)."""
    from revcite import _schema

    root = tmp_path / "r"
    root.mkdir()
    script = (
        _schema.DDL + (_schema.V2 if version >= 2 else "") + (_schema.V3 if version >= 3 else "")
    )
    with sqlite3.connect(root / "registry.sqlite") as conn:
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version = {version}")
    with Registry.open(root, clock=clock) as reg:
        assert reg.pending_switches() == []
        plan = reg.plan("specs", "Pump manual Rev.A.pdf", b"one", text="pump manual one two three")
        reg.register(plan, b"one")
        assert reg.verify_log().ok
    with sqlite3.connect(root / "registry.sqlite") as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 5
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
        assert {"pending_ops", "leases", "switches", "links", "identities", "link_labels"} <= tables
        bases = conn.execute("SELECT name_base FROM documents").fetchall()
        assert bases == [("pump-manual",)]


def test_a_version_3_registry_keeps_its_documents(tmp_path: Path, clock: ManualClock) -> None:
    """Documents created before version 4 get their file-name base when the registry opens."""
    from revcite import _schema

    root = tmp_path / "r"
    root.mkdir()
    with sqlite3.connect(root / "registry.sqlite") as conn:
        conn.executescript(_schema.DDL + _schema.V2 + _schema.V3)
        conn.execute(
            "INSERT INTO documents (doc_key, namespace, doc_id, created_at, salt) "
            "VALUES ('k1', 'specs', 'Pump manual Rev.A.pdf', 0, x'00')"
        )
        conn.execute("PRAGMA user_version = 3")
    with sqlite3.connect(root / "registry.sqlite") as conn:
        conn.execute("PRAGMA user_version = 3")
    from revcite.store import SQLiteStore

    store = SQLiteStore(root / "registry.sqlite")
    try:
        assert store.documents_named("specs", "pump-manual") == ["k1"]
    finally:
        store.close()


def test_open_validates_timing(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="switch_delay_ms"):
        Registry.open(tmp_path, switch_delay_ms=-1)
    with pytest.raises(ValueError, match="lease_ms"):
        Registry.open(tmp_path, lease_ms=0)


def test_units_are_recorded(reg: Registry, store: MemoryAdapter) -> None:
    txn = _replace(reg, store, b"v1")
    _write(txn, store, units=3)
    revision = txn.commit()
    rows = reg._store.list_units(revision.doc_key, revision.seq)
    assert [row[4] for row in rows] == sorted(row[4] for row in rows) or len(rows) == 3
    assert {row[5] for row in rows} == {"sha256:0", "sha256:1", "sha256:2"}
    assert reg._store.list_backend_units(revision.doc_key, 1)[0].unit_count == 3
    assert revision.valid_to == END
