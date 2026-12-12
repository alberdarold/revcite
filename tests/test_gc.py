# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Retention: ``gc()`` with keep all, keep the last N and keep N days (ADR 0002, M4).

The brief's acceptance criterion: a dry run reports exactly what the real run then deletes.
"""

from __future__ import annotations

import tempfile
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from revcite import CitationStatus, Locator, ManualClock, Registry, Revision, Status, filters
from revcite.adapters import MemoryAdapter
from revcite.clock import from_ms

from .conftest import DAY, SECOND, T0

DELAY = 2 * SECOND


def _open(root: Path, clock: ManualClock) -> Registry:
    return Registry.open(root, clock=clock, switch_delay_ms=DELAY)


def _release(
    reg: Registry,
    stores: Sequence[MemoryAdapter],
    doc_id: str,
    version: int,
    *,
    units: int = 2,
    valid_from: int | None = None,
) -> Revision:
    data = f"{doc_id} version {version}".encode()
    txn = reg.begin(
        reg.plan("kb", doc_id, data),
        data,
        stores,
        label=f"v{version}",
        valid_from=None if valid_from is None else from_ms(valid_from),
        confirm=True,
    )
    for store in stores:
        for index in range(units):
            unit = txn.unit_payload(
                Locator(page=1, chunk=index), unit_hash=f"{version}-{index}", backend=store.name
            )
            store.write(unit.unit_id, dict(unit.fields))
    return txn.commit()


def _history(reg: Registry, store: MemoryAdapter, clock: ManualClock, versions: int) -> None:
    for version in range(1, versions + 1):
        _release(reg, [store], "spec", version)
        clock.advance(10 * DAY)


def _seqs(store: MemoryAdapter) -> list[int]:
    return sorted({int(str(point["rc_seq"])) for point in store.points.values()})


def test_keep_all_is_the_default(tmp_path: Path, clock: ManualClock) -> None:
    reg, store = _open(tmp_path, clock), MemoryAdapter("text")
    _history(reg, store, clock, 3)
    assert reg.gc([store]).items == ()
    assert reg.gc([store], dry_run=False).items == ()
    assert _seqs(store) == [1, 2, 3]


def test_keep_last(tmp_path: Path, clock: ManualClock) -> None:
    reg, store = _open(tmp_path, clock), MemoryAdapter("text")
    _history(reg, store, clock, 4)
    citation = reg.pin(next(p for p in store.points.values() if p["rc_seq"] == 1))
    dry = reg.gc([store], keep_last=2)
    assert dry.dry_run
    assert [(item.seq, item.store, item.units, item.reason) for item in dry.items] == [
        (1, "text", 2, "policy"),
        (2, "text", 2, "policy"),
    ]
    assert _seqs(store) == [1, 2, 3, 4]  # a dry run changes nothing
    real = reg.gc([store], keep_last=2, dry_run=False)
    assert (real.items, real.blobs, real.skipped_stores) == (dry.items, dry.blobs, ())
    assert real.units == 4
    assert _seqs(store) == [3, 4]
    statuses = [reg.status(rev) for rev in reg.revisions("kb", "spec")]
    assert statuses == [Status.ARCHIVED, Status.ARCHIVED, Status.SUPERSEDED, Status.CURRENT]
    assert reg.check(citation).status is CitationStatus.ARCHIVED
    assert reg.gc([store], keep_last=2).items == ()
    run = [event for event in reg.log() if event.type == "gc.run"]
    assert run[-1].body["units"] == 4
    assert reg.verify_log().ok


def test_keep_days_and_both_rules(tmp_path: Path, clock: ManualClock) -> None:
    reg, store = _open(tmp_path, clock), MemoryAdapter("text")
    _history(reg, store, clock, 3)  # revisions end 10 and 20 days in; now is 30 days in
    clock.set(T0 + 25 * DAY)
    assert [item.seq for item in reg.gc([store], keep_days=7).items] == [1]
    assert [item.seq for item in reg.gc([store], keep_days=20).items] == []
    assert [item.seq for item in reg.gc([store], keep_last=1).items] == [1, 2]
    assert [item.seq for item in reg.gc([store], keep_last=1, keep_days=7).items] == [1]


def test_withdrawn_and_cancelled_revisions(tmp_path: Path, clock: ManualClock) -> None:
    reg, store = _open(tmp_path, clock), MemoryAdapter("text")
    _release(reg, [store], "spec", 1)
    clock.advance(DAY)
    _release(reg, [store], "spec", 2, valid_from=clock.now_ms() + 30 * DAY)
    clock.advance(DAY)
    reg.cancel("kb", "spec", "v2", [store])
    clock.advance(DAY)
    reg.withdraw("kb", "spec", [store])
    items = reg.gc([store], keep_last=1).items
    assert [(item.seq, item.reason) for item in items] == [(2, "policy")]  # never in force
    assert reg.gc([store]).items == ()


def test_store_retention_and_missing_stores(tmp_path: Path, clock: ManualClock) -> None:
    class FlakyDelete(MemoryAdapter):
        broken = True

        def delete(self, where: filters.Expr) -> None:
            if self.broken:
                raise OSError("store unreachable")
            super().delete(where)

    reg = _open(tmp_path, clock)
    text, visual = MemoryAdapter("text"), FlakyDelete("visual", retention="delete_on_supersede")
    _release(reg, [text, visual], "spec", 1)
    clock.advance(DAY)
    _release(reg, [text, visual], "spec", 2)  # the visual store fails to delete revision 1
    report = reg.gc([text, visual])
    assert [(item.seq, item.store, item.reason) for item in report.items] == [
        (1, "visual", "store-retention")
    ]
    skipped = reg.gc([text])
    assert (skipped.items, skipped.skipped_stores) == ((), ("visual",))
    visual.broken = False
    assert reg.gc([text, visual], dry_run=False).units == 2
    assert reg.gc([text, visual]).items == ()


def test_documents_being_changed_are_skipped(tmp_path: Path, clock: ManualClock) -> None:
    reg, store = _open(tmp_path, clock), MemoryAdapter("text")
    _history(reg, store, clock, 3)
    txn = reg.begin(reg.plan("kb", "spec", b"v4"), b"v4", [store])
    assert reg.gc([store], keep_last=1).items == ()
    txn.abort()
    assert [item.seq for item in reg.gc([store], keep_last=1).items] == [1, 2]


def test_orphan_blobs(tmp_path: Path, clock: ManualClock) -> None:
    reg, store = _open(tmp_path, clock), MemoryAdapter("text")
    _release(reg, [store], "spec", 1)
    txn = reg.begin(reg.plan("kb", "spec", b"abandoned"), b"abandoned", [store])
    rev_id = reg.revisions("kb", "spec")[-1].rev_id
    assert reg.gc([store], orphan_blob_age=timedelta(0)).blobs == ()  # being written
    txn.abort()
    assert reg.gc([store]).blobs == ()  # too recent for the default age
    assert reg.gc([store], orphan_blob_age=timedelta(0)).blobs == (rev_id,)
    reg.gc([store], orphan_blob_age=timedelta(0), dry_run=False)
    assert rev_id is not None
    assert not reg.blobs.exists(rev_id)
    assert reg.blobs.exists(str(reg.revisions("kb", "spec")[0].rev_id))


def test_argument_checks(tmp_path: Path, clock: ManualClock) -> None:
    reg = _open(tmp_path, clock)
    with pytest.raises(ValueError, match="keep_last"):
        reg.gc(keep_last=0)
    with pytest.raises(ValueError, match="keep_days"):
        reg.gc(keep_days=-1)


# Weighted towards releases and passing time, so that most histories leave something to delete.
STEPS = st.lists(
    st.sampled_from(
        ["release", "release", "release", "advance", "advance", "future", "withdraw", "cancel"]
    ),
    min_size=2,
    max_size=10,
)


@settings(max_examples=40, deadline=None)
@given(
    STEPS,
    STEPS,
    st.integers(min_value=1, max_value=2) | st.none(),
    st.sampled_from([0.5, 5.0]) | st.none(),
)
def test_a_dry_run_equals_the_real_run(
    first: list[str], second: list[str], keep_last: int | None, keep_days: float | None
) -> None:
    clock = ManualClock(T0)
    store = MemoryAdapter("text")
    with tempfile.TemporaryDirectory() as folder:
        reg = _open(Path(folder), clock)
        for doc_id, steps in (("a", first), ("b", second)):
            for version, step in enumerate(steps, start=1):
                _play(reg, store, clock, doc_id, version, step)
        before = len(store.points)
        dry = reg.gc([store], keep_last=keep_last, keep_days=keep_days)
        real = reg.gc([store], keep_last=keep_last, keep_days=keep_days, dry_run=False)
        assert (dry.items, dry.blobs, dry.skipped_stores) == (
            real.items,
            real.blobs,
            real.skipped_stores,
        )
        assert before - len(store.points) == real.units
        assert reg.gc([store], keep_last=keep_last, keep_days=keep_days).items == ()
        for doc_id in ("a", "b"):
            current = reg.resolve("kb", doc_id)
            if current is not None:  # the revision in force is never touched
                assert store.count(filters.revision(current.doc_key, current.seq)) > 0
        assert reg.verify_log().ok
        reg.close()


def _play(
    reg: Registry, store: MemoryAdapter, clock: ManualClock, doc_id: str, version: int, step: str
) -> None:
    """One step of a random history; steps the rules refuse are skipped."""
    revisions = reg.revisions("kb", doc_id)
    if step == "release":
        _release(reg, [store], doc_id, version)
    elif step == "future" and not any(rev.status(reg.now()) == Status.PENDING for rev in revisions):
        _release(reg, [store], doc_id, version, valid_from=clock.now_ms() + 3 * DAY)
    elif step == "advance":
        clock.advance(4 * DAY)
    elif step == "withdraw" and reg.resolve("kb", doc_id) is not None:
        reg.withdraw("kb", doc_id, [store], cancel_scheduled=True)
    elif step == "cancel":
        pending = [rev for rev in revisions if reg.status(rev) == Status.PENDING]
        if pending and pending[-1].valid_from > clock.now_ms() + DAY:
            reg.cancel("kb", doc_id, pending[-1].seq, [store])
