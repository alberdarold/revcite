# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Shared conformance suite for safe replace (ADR 0002), with failure injection.

Every scenario runs against every backend: two in-memory stores, two Qdrant local-mode
collections (dense + multi-vector), and a real Qdrant server when ``REVCITE_QDRANT_URL`` is set.

A probe runs after every store change (for in-memory stores, after every single point) and checks:

- **G1** never two current revisions: at the clock's now and around every pending switch time;
- **G2** exactly one current revision at the clock's now once the document was first released,
  except inside an injected fault window, where gaps are recorded instead of failing;
- **G3** the visible revision is complete in every store, except inside an injected fault window
  (a late switch or a late undo is applied point by point after T), where partial revisions are
  recorded instead of failing. G1 has no exception.
"""

from __future__ import annotations

import functools
import os
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

import pytest

from revcite import (
    IncompleteWrite,
    Locator,
    ManualClock,
    Registry,
    ReplaceInProgress,
    Revision,
    StalePlan,
    Status,
    SwitchAborted,
    SwitchIncomplete,
    Transaction,
    filters,
    validity,
)
from revcite.adapters import Adapter, MemoryAdapter, Retention
from revcite.clock import from_ms
from revcite.filters import Eq, Expr
from revcite.units import DOC, SEQ, STATE

from .conftest import DAY, SECOND, T0

DELAY = 2 * SECOND
LEASE = 15 * 60 * SECOND
Writer = Callable[[str, Mapping[str, object]], None]
Factory = Callable[[str], Adapter]  # retention -> adapter


class AdapterDown(Exception):
    """An injected store failure."""


class SimulatedCrash(BaseException):
    """A process death: not an Exception, so no cleanup code runs."""


class Instrumented:
    """Wraps a store: probes after each change and injects failures on demand."""

    def __init__(self, inner: Adapter, write: Writer, harness: Harness) -> None:
        self.inner = inner
        self._write = write
        self._harness = harness
        self.fail: Callable[[str, Mapping[str, str | int] | None], bool] | None = None

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def retention(self) -> Retention:
        return self.inner.retention

    def ensure_indexes(self) -> None:
        self.inner.ensure_indexes()

    def count(self, where: Expr) -> int:
        return self.inner.count(where)

    def scan(self, where: Expr, fields: Sequence[str]) -> Iterator[dict[str, object]]:
        return self.inner.scan(where, fields)

    def set_fields(self, where: Expr, fields: Mapping[str, str | int]) -> None:
        if self.fail is not None and self.fail("set_fields", fields):
            raise AdapterDown(f"injected failure in {self.name}")
        self.inner.set_fields(where, fields)
        self._harness.check()

    def delete(self, where: Expr) -> None:
        if self.fail is not None and self.fail("delete", None):
            raise AdapterDown(f"injected failure in {self.name}")
        self.inner.delete(where)
        self._harness.check()

    def write(self, point_id: str, payload: Mapping[str, object]) -> None:
        self._write(point_id, payload)
        self._harness.check()


def fail_nth(kind: str, nth: int = 1) -> Callable[[str, Mapping[str, str | int] | None], bool]:
    """Fail the nth call of a kind: ``A`` (start new), ``B`` (end old), ``delete``."""
    seen = 0

    def predicate(method: str, fields: Mapping[str, str | int] | None) -> bool:
        nonlocal seen
        if kind == "delete":
            hit = method == "delete"
        elif kind == "A":
            hit = method == "set_fields" and fields is not None and STATE in fields
        else:
            hit = method == "set_fields" and fields is not None and STATE not in fields
        if hit:
            seen += 1
        return hit and seen == nth

    return predicate


class Harness:
    """A registry, a manual clock, instrumented stores, and the probe."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.clock = ManualClock(T0)
        self.registry = Registry.open(root, clock=self.clock, switch_delay_ms=DELAY, lease_ms=LEASE)
        self.stores: dict[str, Instrumented] = {}
        self.factories: dict[str, tuple[Factory, Writer]] = {}
        self.units: Counter[tuple[str, str, int]] = Counter()
        self.watch: str | None = None
        self.released = False
        self.allow_gaps = False
        self.violations: list[str] = []
        self.family: list[str] = []
        """Documents joined by an automatic link: probed together, as one document."""
        self.gaps: list[tuple[str, int]] = []
        self.partials: list[tuple[str, int, int, int]] = []
        self.probes = 0
        self.cleanup: list[Callable[[], object]] = []

    def add_store(self, name: str, factory: Factory, write: Writer) -> None:
        self.factories[name] = (factory, write)
        self.stores[name] = self._wrap(factory("keep"), write)

    def set_retention(self, name: str, retention: str) -> None:
        factory, write = self.factories[name]
        self.stores[name] = self._wrap(factory(retention), write)

    def _wrap(self, adapter: Adapter, write: Writer) -> Instrumented:
        if isinstance(adapter, MemoryAdapter):
            adapter.on_point = self.check
        return Instrumented(adapter, write, self)

    def adapters(self) -> list[Adapter]:
        return list(self.stores.values())

    def reopen(self) -> None:
        """Simulate a process restart: a fresh Registry on the same folder."""
        self.registry.close()
        self.registry = Registry.open(
            self.root, clock=self.clock, switch_delay_ms=DELAY, lease_ms=LEASE
        )

    # -- the probe --------------------------------------------------------------------------

    def visible(self, store: Instrumented, t: int) -> Counter[int]:
        if self.family:
            where = filters.all_of(filters.visible(t, t), filters.documents(self.family))
            return Counter(
                1000 * self.family.index(str(point[DOC])) + int(str(point[SEQ]))
                for point in store.inner.scan(where, [DOC, SEQ])
            )
        if self.watch is None:
            return Counter()
        where = filters.all_of(filters.visible(t, t), filters.document(self.watch))
        return Counter(int(str(point[SEQ])) for point in store.inner.scan(where, [SEQ]))

    def check(self) -> None:
        if self.watch is None:
            return
        self.probes += 1
        now = self.clock.now_ms()
        times = {now, now + 30 * DAY}
        # Availability is checked now and just before every pending switch time: until T the
        # previous revision must stay fully visible, however far the switch writes have got.
        available_at = {now}
        for plan in self.registry.pending_switches():
            times.update({plan.switch_at - 1, plan.switch_at, plan.switch_at + 1})
            if plan.switch_at - 1 > now:
                available_at.add(plan.switch_at - 1)
        for name, store in self.stores.items():
            for t in sorted(times):
                seen = self.visible(store, t)
                if len(seen) > 1:
                    self.violations.append(f"G1: {name} shows {sorted(seen)} at t0+{t - T0}")
            for t in sorted(available_at):
                self._check_available(name, store, t)

    def _check_available(self, name: str, store: Instrumented, t: int) -> None:
        current = self.visible(store, t)
        if not current and self.released:
            if self.allow_gaps:
                self.gaps.append((name, t))
            else:
                self.violations.append(f"G2: {name} shows no revision at t0+{t - T0}")
        if len(current) == 1 and self.watch is not None:
            ((key, count),) = current.items()
            doc, seq = (self.family[key // 1000], key % 1000) if self.family else (self.watch, key)
            expected = self.units[(name, doc, seq)]
            if count != expected and self.allow_gaps:
                self.partials.append((name, seq, count, expected))
            elif count != expected:
                self.violations.append(f"G3: {name} shows {count}/{expected} units of {seq}")

    # -- host behaviour ---------------------------------------------------------------------

    def start(
        self,
        doc_id: str,
        version: int,
        *,
        valid_from: int | None = None,
        namespace: str = "ns",
        source_id: str | None = None,
    ) -> Transaction:
        data = f"{namespace} {doc_id} version {version}".encode()
        # The link scenarios exercise automatic links (by source id), so the host asks for them.
        plan = self.registry.plan(namespace, doc_id, data, source_id=source_id, auto_link=True)
        txn = self.registry.begin(
            plan,
            data,
            self.adapters(),
            label=f"v{version}",
            valid_from=None if valid_from is None else from_ms(valid_from),
            confirm=True,
        )
        if self.watch is None:
            self.watch = txn.doc_key
        return txn

    def write_units(self, txn: Transaction, version: int, units: int, written: int) -> None:
        for name, store in self.stores.items():
            for index in range(units):
                payload = txn.unit_payload(
                    Locator(page=1 + index, chunk=index),
                    unit_hash=f"h{version}-{index}",
                    backend=name,
                )
                if index < written:
                    store.write(payload.unit_id, {"text": f"chunk {index}", **payload.fields})
                    self.units[(name, txn.doc_key, txn.seq)] += 1

    def ingest(
        self,
        doc_id: str,
        version: int,
        *,
        units: int = 3,
        written: int | None = None,
        valid_from: int | None = None,
        wait: bool = True,
        namespace: str = "ns",
        source_id: str | None = None,
    ) -> Revision:
        txn = self.start(
            doc_id, version, valid_from=valid_from, namespace=namespace, source_id=source_id
        )
        self.write_units(txn, version, units, units if written is None else written)
        revision = txn.commit(wait=wait)
        if txn.doc_key == self.watch:
            self.released = True
        return revision

    # -- final checks -----------------------------------------------------------------------

    def current_seq(self) -> int:
        """The one visible revision now, the same in every store and in the registry."""
        now = self.clock.now_ms()
        seen = {name: self.visible(store, now) for name, store in self.stores.items()}
        seqs = {tuple(sorted(counter)) for counter in seen.values()}
        assert len(seqs) == 1, f"stores disagree: {seen}"
        (only,) = seqs
        assert len(only) == 1, f"expected exactly one visible revision, got {seen}"
        resolved = self.registry.resolve("ns", "spec")
        assert resolved is not None
        assert resolved.seq == only[0], "registry and stores disagree"
        return only[0]

    def assert_clean(self) -> None:
        assert self.violations == [], self.violations[:5]
        for name, store in self.stores.items():
            assert store.inner.count(Eq(STATE, "writing")) == 0, f"leftover writing units in {name}"
        report = self.registry.verify_log()
        assert report.ok, report.problems


BACKENDS = ["memory", "qdrant-local"]
if os.environ.get("REVCITE_QDRANT_URL"):
    BACKENDS.append("qdrant-server")


def _memory_store(harness: Harness, name: str) -> None:
    points: dict[str, dict[str, object]] = {}

    def factory(retention: str) -> Adapter:
        adapter = MemoryAdapter(name, retention=retention)  # type: ignore[arg-type]
        adapter.points = points
        return adapter

    def write(point_id: str, payload: Mapping[str, object]) -> None:
        points[point_id] = dict(payload)

    harness.add_store(name, factory, write)


def _qdrant_stores(harness: Harness, server: bool) -> None:
    from qdrant_client import QdrantClient, models

    from revcite.adapters.qdrant import QdrantAdapter

    from .test_qdrant_adapter import make_collection, writer_for

    url = os.environ.get("REVCITE_QDRANT_URL", "")
    # One gRPC client per test: over REST, qdrant-client opens a connection per request, which
    # exhausted Docker Desktop's port forwarding in M4.
    client = (
        QdrantClient(url=url, prefer_grpc=True, grpc_port=6334)
        if server
        else QdrantClient(location=":memory:")
    )
    suffix = uuid.uuid4().hex[:10]
    for name, kind in (("text", "dense"), ("visual", "multivector")):
        collection = f"revcite_{name}_{suffix}"
        vector = make_collection(client, kind, collection)

        def factory(retention: str, collection: str = collection, name: str = name) -> Adapter:
            return QdrantAdapter(client, collection, name=name, retention=retention)  # type: ignore[arg-type]

        harness.add_store(name, factory, writer_for(client, collection, vector))
        if server:
            harness.cleanup.append(functools.partial(client.delete_collection, collection))
    harness.cleanup.append(client.close)
    del models


@pytest.fixture(params=BACKENDS)
def harness(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Harness]:
    if request.param != "memory":
        pytest.importorskip("qdrant_client")
    h = Harness(tmp_path / "registry")
    if request.param == "memory":
        _memory_store(h, "text")
        _memory_store(h, "visual")
    else:
        _qdrant_stores(h, server=request.param == "qdrant-server")
    yield h
    h.registry.close()
    for action in h.cleanup:
        action()


# -- scenarios ------------------------------------------------------------------------------


def test_replacements_never_show_two_or_zero(harness: Harness) -> None:
    harness.ingest("spec", 1)
    harness.ingest("spec", 2)
    harness.ingest("spec", 3, units=2)  # shorter revision: old units must not leak
    assert harness.probes > 10
    assert harness.gaps == []
    assert harness.current_seq() == 3
    harness.assert_clean()


def test_future_effective_release(harness: Harness) -> None:
    harness.ingest("spec", 1)
    effective = harness.clock.now_ms() + DAY
    harness.ingest("spec", 2, valid_from=effective)
    assert harness.current_seq() == 1
    harness.clock.set(effective - 1)
    harness.check()
    assert harness.current_seq() == 1
    harness.clock.set(effective)
    harness.check()
    assert harness.current_seq() == 2
    harness.assert_clean()


def test_stores_and_registry_agree_on_every_mode(harness: Harness) -> None:
    harness.ingest("spec", 1)
    harness.clock.advance(10 * DAY)
    harness.ingest("spec", 2, valid_from=harness.clock.now_ms() - 3 * DAY)  # backdated
    harness.clock.advance(DAY)
    harness.ingest("spec", 3, valid_from=harness.clock.now_ms() + 5 * DAY)  # future
    now = harness.clock.now_ms()
    revisions = harness.registry.revisions("ns", "spec")
    probes = sorted({T0, T0 + 5 * DAY, T0 + 8 * DAY, T0 + 11 * DAY, now, now + 6 * DAY})
    for t in probes:
        for r, v in ((t, t), (now, t)):
            expected = sorted(rev.seq for rev in revisions if validity.visible(rev, r, v))
            where = filters.all_of(filters.visible(r, v), filters.document(harness.watch or ""))
            for store in harness.stores.values():
                found = sorted({int(str(p[SEQ])) for p in store.inner.scan(where, [SEQ])})
                assert found == expected, (store.name, t - T0, r == t)
    harness.assert_clean()


def test_crash_before_commit_then_recover(harness: Harness) -> None:
    harness.ingest("spec", 1)
    txn = harness.start("spec", 2)
    harness.write_units(txn, 2, units=3, written=2)
    del txn  # the writer dies without committing or aborting
    harness.reopen()
    first = harness.registry.recover(harness.adapters())
    assert first.aborted == ()  # the lease is still live: maybe the writer is just slow
    harness.clock.advance(LEASE + SECOND)
    report = harness.registry.recover(harness.adapters())
    assert [seq for _, seq in report.aborted] == [2]
    assert harness.current_seq() == 1
    harness.assert_clean()


def test_incomplete_write_is_refused(harness: Harness) -> None:
    harness.ingest("spec", 1)
    with pytest.raises(IncompleteWrite):
        harness.ingest("spec", 2, written=2)
    assert harness.current_seq() == 1
    assert harness.registry.revisions("ns", "spec")[1].status(harness.clock.now_ms()) == (
        Status.ABORTED
    )
    harness.assert_clean()


@pytest.mark.parametrize(("store", "kind", "nth"), [("visual", "B", 1), ("visual", "A", 1)])
def test_store_failure_during_the_switch_is_undone(
    harness: Harness, store: str, kind: str, nth: int
) -> None:
    harness.ingest("spec", 1)
    harness.stores[store].fail = fail_nth(kind, nth)
    with pytest.raises(SwitchAborted):
        harness.ingest("spec", 2)
    harness.stores[store].fail = None
    harness.clock.advance(DAY)
    harness.check()
    assert harness.gaps == []
    assert harness.current_seq() == 1
    harness.assert_clean()
    later = harness.ingest("spec", 3)
    assert later.seq == 3
    assert harness.current_seq() == 3


def test_failed_undo_fails_closed_and_recover_rolls_back(harness: Harness) -> None:
    harness.ingest("spec", 1)
    visual = harness.stores["visual"]
    attempts = {"A": fail_nth("A"), "delete": fail_nth("delete")}

    def broken(method: str, fields: Mapping[str, str | int] | None) -> bool:
        return attempts["A"](method, fields) or attempts["delete"](method, fields)

    visual.fail = broken
    with pytest.raises(SwitchIncomplete):
        harness.ingest("spec", 2)
    assert [plan.status for plan in harness.registry.pending_switches()] == ["undoing"]
    # Time passes while the store is broken: the switch time arrives with B written and A not.
    harness.allow_gaps = True
    harness.clock.advance(DAY)
    harness.check()
    assert harness.gaps, "expected a measured window with no current revision (fail-closed)"
    assert harness.violations == []
    visual.fail = None
    report = harness.registry.recover(harness.adapters())
    assert [seq for _, seq in report.aborted] == [2]
    harness.allow_gaps = False
    harness.check()
    assert harness.current_seq() == 1
    harness.assert_clean()


def test_late_switch_is_fail_closed_and_logged(harness: Harness) -> None:
    harness.ingest("spec", 1)

    def slow_store(step: str) -> None:
        if step == "B:visual":
            (plan,) = harness.registry.pending_switches()
            harness.allow_gaps = True
            harness.clock.sleep_until(plan.switch_at + 500)  # A lands after T

    harness.registry._hook = slow_store
    harness.ingest("spec", 2)
    harness.registry._hook = lambda _step: None
    assert harness.gaps, "the late window must be measured"
    assert harness.violations == []
    assert any(event.type == "rev.switch_late" for event in harness.registry.log())
    harness.allow_gaps = False
    assert harness.current_seq() == 2
    harness.assert_clean()


def test_concurrent_replace_of_the_same_document(harness: Harness) -> None:
    harness.ingest("spec", 1)
    txn = harness.start("spec", 2)
    harness.write_units(txn, 2, units=3, written=3)
    other = Registry.open(harness.root, clock=harness.clock, switch_delay_ms=DELAY)
    try:
        stale = other.plan("ns", "spec", b"spec version 99")
        with pytest.raises(ReplaceInProgress):
            other.begin(stale, b"spec version 99", harness.adapters(), confirm=True)
        txn.commit()
        harness.released = True
        with pytest.raises(StalePlan):
            other.begin(stale, b"spec version 99", harness.adapters(), confirm=True)
        fresh = other.plan("ns", "spec", b"spec version 99")
        assert fresh.next_seq == 3
    finally:
        other.close()
    assert harness.current_seq() == 2
    harness.assert_clean()


STEPS = [
    "begun",
    "verified",
    "planned",
    "B:text",
    "B:visual",
    "A:text",
    "A:visual",
    "applied",
    "confirmed",
    "waited",
]


@pytest.mark.parametrize("step", STEPS)
def test_crash_at_every_step_then_recover(harness: Harness, step: str) -> None:
    harness.ingest("spec", 1)

    def crash(at: str) -> None:
        if at == step:
            raise SimulatedCrash(step)

    harness.registry._hook = crash
    with pytest.raises(SimulatedCrash):
        harness.ingest("spec", 2)
    # From the crash until recovery completes is a fault window: once the planned switch time
    # passes with the switch half-written, the document is invisible (fail-closed). G1 still holds.
    harness.allow_gaps = True
    harness.reopen()
    harness.clock.advance(LEASE + SECOND)  # the dead writer's lease expires
    harness.registry.recover(harness.adapters())
    harness.allow_gaps = False
    harness.clock.advance(DAY)
    harness.check()
    expected = 1 if STEPS.index(step) < STEPS.index("planned") else 2
    assert harness.current_seq() == expected
    assert harness.registry.pending_switches() == []
    harness.assert_clean()
    # The document keeps working after recovery.
    assert harness.ingest("spec", 3).seq == 3
    assert harness.current_seq() == 3


def test_abort_and_orphan_cleanup(harness: Harness) -> None:
    harness.ingest("spec", 1)
    txn = harness.start("spec", 2)
    harness.write_units(txn, 2, units=3, written=3)
    txn.abort()
    assert txn.closed
    stray = {DOC: "ghost", SEQ: 7, STATE: "writing"}
    harness.stores["text"].write(str(uuid.uuid4()), stray)
    report = harness.registry.recover(harness.adapters())
    assert ("text", "ghost", 7) in report.orphans_deleted
    assert harness.current_seq() == 1
    harness.assert_clean()


def test_retention_deletes_superseded_units_per_store(harness: Harness) -> None:
    harness.set_retention("visual", "delete_on_supersede")
    first = harness.ingest("spec", 1)
    harness.ingest("spec", 2)
    visual, text = harness.stores["visual"], harness.stores["text"]
    assert visual.inner.count(filters.revision(first.doc_key, 1)) == 0
    assert text.inner.count(filters.revision(first.doc_key, 1)) == 3  # kept for as-of queries
    old = harness.registry.revisions("ns", "spec")[0]
    assert old.status(harness.clock.now_ms()) == Status.SUPERSEDED  # still indexed in text
    harness.set_retention("text", "delete_on_supersede")
    harness.ingest("spec", 3)
    second = harness.registry.revisions("ns", "spec")[1]
    assert second.status(harness.clock.now_ms()) == Status.ARCHIVED
    assert any(event.type == "units.archived" for event in harness.registry.log())
    assert harness.current_seq() == 3
    harness.assert_clean()


def test_adopting_an_existing_index(harness: Harness) -> None:
    for name, store in harness.stores.items():
        for index in range(3):
            store.write(str(uuid.uuid4()), {"document_id": "spec", "page": index + 1})
        del name
    revision = harness.registry.adopt(
        "ns",
        "spec",
        harness.adapters(),
        Eq("document_id", "spec"),
        rev_id="sha256:" + "ab" * 32,
        label="as found",
    )
    harness.watch = revision.doc_key
    for name in harness.stores:
        harness.units[(name, revision.doc_key, 1)] = 3
    harness.released = True
    assert revision.seq == 1
    assert not revision.blob_present
    assert harness.current_seq() == 1
    assert harness.ingest("spec", 2).supersedes == 1
    assert harness.current_seq() == 2
    harness.assert_clean()


# -- retrieval filters and context lookups (M3, ADR 0003) -----------------------------------


DOCS = (("ns", "spec"), ("ns", "guide"), ("other", "notes"))


def _history(harness: Harness) -> None:
    """Three documents in two namespaces, with a backdated and a future-effective release."""
    harness.ingest("spec", 1)
    harness.ingest("guide", 1, units=2)
    harness.ingest("notes", 1, namespace="other")
    harness.clock.advance(10 * DAY)
    harness.ingest("spec", 2, valid_from=harness.clock.now_ms() - 3 * DAY)  # backdated
    harness.clock.advance(DAY)
    harness.ingest("spec", 3, units=2, valid_from=harness.clock.now_ms() + 5 * DAY)  # future
    harness.ingest("guide", 2, units=4)


def _found(store: Instrumented, where: Expr) -> set[tuple[str, int]]:
    return {(str(p[DOC]), int(str(p[SEQ]))) for p in store.inner.scan(where, [DOC, SEQ])}


def test_registry_filters_select_what_resolve_says(harness: Harness) -> None:
    _history(harness)
    registry = harness.registry
    now = harness.clock.now_ms()
    keys = {doc: registry.document(*doc).doc_key for doc in DOCS}  # type: ignore[union-attr]
    probes = (T0, T0 + 5 * DAY, T0 + 8 * DAY, T0 + 11 * DAY, now, now + 6 * DAY)
    cases: list[tuple[int | None, str]] = [(None, "current")]
    cases += [(t, mode) for t in probes for mode in ("valid", "recorded")]
    for at, mode in cases:
        when = None if at is None else from_ms(at)
        rf = (
            registry.filter() if when is None else registry.filter(as_of=when, time=mode)  # type: ignore[arg-type]
        )
        expected = set()
        for doc in DOCS:
            revision = registry.resolve(*doc, at=when, time=mode)  # type: ignore[arg-type]
            if revision is not None:
                expected.add((keys[doc], revision.seq))
        for store in harness.stores.values():
            assert _found(store, rf.expr) == expected, (store.name, mode, at)
            complete = sum(harness.units[(store.name, key, seq)] for key, seq in expected)
            assert store.inner.count(rf.expr) == complete  # whole revisions, never parts
    harness.assert_clean()


def test_revision_and_scope_filters(harness: Harness) -> None:
    _history(harness)
    registry = harness.registry
    keys = {doc: registry.document(*doc).doc_key for doc in DOCS}  # type: ignore[union-attr]
    for doc in DOCS:
        for revision in registry.revisions(*doc):
            assert revision.label is not None
            by_label = registry.filter(revision=(*doc, revision.label))
            assert by_label.expr == registry.filter(revision=(*doc, revision.seq)).expr
            for store in harness.stores.values():
                assert _found(store, by_label.expr) == {(keys[doc], revision.seq)}
                count = harness.units[(store.name, keys[doc], revision.seq)]
                assert store.inner.count(by_label.expr) == count
    for store in harness.stores.values():
        in_ns = _found(store, registry.filter(namespace="ns").expr)
        assert {key for key, _ in in_ns} == {keys[("ns", "spec")], keys[("ns", "guide")]}
        picked = registry.filter(documents=[("ns", "spec"), ("other", "notes"), ("ns", "gone")])
        assert {key for key, _ in _found(store, picked.expr)} == {
            keys[("ns", "spec")],
            keys[("other", "notes")],
        }
        assert store.inner.count(registry.filter(documents=[("ns", "gone")]).expr) == 0
        assert store.inner.count(registry.filter(documents=[]).expr) == 0
        crossed = registry.filter(namespace="ns", documents=[("other", "notes")])
        assert store.inner.count(crossed.expr) == 0
    harness.assert_clean()


def test_context_lookups_stay_inside_the_hit_revision(harness: Harness) -> None:
    harness.ingest("spec", 1)
    harness.ingest("spec", 2)
    registry = harness.registry
    for store in harness.stores.values():
        hit = next(store.inner.scan(registry.filter().expr, [DOC, SEQ]))
        assert hit[SEQ] == 2
        # The host's own condition alone also finds the superseded revision's chunk.
        assert sorted(int(str(p[SEQ])) for p in store.inner.scan(Eq("text", "chunk 1"), [SEQ])) == [
            1,
            2,
        ]
        neighbour = filters.all_of(filters.same_revision_as(hit), Eq("text", "chunk 1"))
        assert [p[SEQ] for p in store.inner.scan(neighbour, [SEQ])] == [2]
        old = registry.filter(revision=("ns", "spec", "v1"))
        old_hit = next(store.inner.scan(old.expr, [DOC, SEQ]))
        context = store.inner.scan(filters.same_revision_as(old_hit), [SEQ])
        assert {p[SEQ] for p in context} == {1}
    harness.assert_clean()


def test_a_filter_keeps_the_moment_it_was_made(harness: Harness) -> None:
    harness.ingest("spec", 1)
    effective = harness.clock.now_ms() + DAY
    harness.ingest("spec", 2, valid_from=effective)
    made_before = harness.registry.filter()
    harness.clock.set(effective)
    for store in harness.stores.values():
        assert {seq for _, seq in _found(store, made_before.expr)} == {1}
        assert {seq for _, seq in _found(store, harness.registry.filter().expr)} == {2}
    harness.assert_clean()


# -- withdrawal, cancellation and purge (M4) -------------------------------------------------


def test_cancel_and_withdraw_agree_in_every_store(harness: Harness) -> None:
    registry = harness.registry
    harness.ingest("spec", 1)
    harness.clock.advance(DAY)
    effective = harness.clock.now_ms() + 5 * DAY
    harness.ingest("spec", 2, valid_from=effective)  # scheduled
    harness.clock.advance(DAY)
    cancelled_at = harness.clock.now_ms()
    registry.cancel("ns", "spec", "v2", harness.adapters())  # probed after every store write
    harness.clock.advance(DAY)
    harness.ingest("spec", 3)
    harness.clock.advance(DAY)
    harness.released = False  # from here on, no revision in force is the intended outcome
    withdrawn_from = harness.clock.now_ms() - DAY // 2
    registry.withdraw("ns", "spec", harness.adapters(), at=from_ms(withdrawn_from))  # backdated
    now = harness.clock.now_ms()
    revisions = registry.revisions("ns", "spec")
    assert [registry.status(rev) for rev in revisions] == [
        Status.SUPERSEDED,
        Status.CANCELLED,
        Status.WITHDRAWN,
    ]
    probes = sorted(
        {T0, cancelled_at - 1, cancelled_at, effective, withdrawn_from - 1, withdrawn_from, now}
        | {now + 10 * DAY}
    )
    for t in probes:
        for r, v in ((t, t), (now, t)):
            expected = sorted(rev.seq for rev in revisions if validity.visible(rev, r, v))
            where = filters.all_of(filters.visible(r, v), filters.document(harness.watch or ""))
            for store in harness.stores.values():
                found = sorted({int(str(p[SEQ])) for p in store.inner.scan(where, [SEQ])})
                assert found == expected, (store.name, t - T0, r == t)
    harness.assert_clean()


def test_a_failed_withdrawal_is_undone_in_every_store(harness: Harness) -> None:
    harness.ingest("spec", 1)
    harness.ingest("spec", 2)
    harness.stores["visual"].fail = fail_nth("B")
    with pytest.raises(SwitchAborted):
        harness.registry.withdraw("ns", "spec", harness.adapters())
    harness.stores["visual"].fail = None
    assert harness.registry.pending_operations() == []
    assert harness.current_seq() == 2
    harness.assert_clean()


@pytest.mark.parametrize("step", ["withdraw:2:text", "withdraw:2:visual", "withdraw:applied"])
def test_crash_during_a_withdrawal_then_recover(harness: Harness, step: str) -> None:
    harness.ingest("spec", 1)
    harness.ingest("spec", 2)
    harness.released = False

    def crash(at: str) -> None:
        if at == step:
            raise SimulatedCrash(at)

    harness.registry._hook = crash
    with pytest.raises(SimulatedCrash):
        harness.registry.withdraw("ns", "spec", harness.adapters())
    harness.reopen()
    harness.clock.advance(DAY)
    harness.allow_gaps = (
        True  # a late recovery is applied point by point: partial views are measured
    )
    report = harness.registry.recover(harness.adapters())
    assert [op for _, op in report.operations] == ["withdraw"]
    assert harness.registry.pending_operations() == []
    assert harness.registry.resolve("ns", "spec") is None
    now = harness.clock.now_ms()
    for store in harness.stores.values():
        where = filters.all_of(filters.visible(now, now), filters.document(harness.watch or ""))
        assert store.inner.count(where) == 0
    harness.assert_clean()


def test_purge_leaves_nothing_in_any_store(harness: Harness) -> None:
    registry = harness.registry
    harness.ingest("spec", 1)
    harness.ingest("spec", 2)
    harness.ingest("other", 1)
    doc_key = registry.document("ns", "spec").doc_key  # type: ignore[union-attr]
    other_key = registry.document("ns", "other").doc_key  # type: ignore[union-attr]
    kept = {
        name: store.inner.count(filters.document(other_key))
        for name, store in harness.stores.items()
    }
    blobs = [str(rev.rev_id) for rev in registry.revisions("ns", "spec")]
    harness.watch = None  # the purged document is no longer probed
    report = registry.purge("ns", "spec", harness.adapters())
    assert report.units == {"text": 6, "visual": 6}
    for name, store in harness.stores.items():
        assert store.inner.count(filters.document(doc_key)) == 0
        assert store.inner.count(filters.document(other_key)) == kept[name]
    assert not any(registry.blobs.exists(rev_id) for rev_id in blobs)
    assert registry.document("ns", "spec") is None
    harness.assert_clean()


def test_gc_deletes_exactly_what_the_dry_run_reports(harness: Harness) -> None:
    for version in range(1, 5):
        harness.ingest("spec", version)
        harness.clock.advance(DAY)
    registry = harness.registry
    dry = registry.gc(harness.adapters(), keep_last=2)
    real = registry.gc(harness.adapters(), keep_last=2, dry_run=False)
    assert (dry.items, dry.blobs) == (real.items, real.blobs)
    assert sorted((item.seq, item.store) for item in real.items) == [
        (1, "text"),
        (1, "visual"),
        (2, "text"),
        (2, "visual"),
    ]
    doc_key = harness.watch or ""
    for store in harness.stores.values():
        assert [store.inner.count(filters.revision(doc_key, seq)) for seq in (1, 2, 3, 4)] == [
            0,
            0,
            3,
            3,
        ]
    assert harness.current_seq() == 4
    harness.assert_clean()


def test_a_late_cancellation_never_shows_two_revisions(harness: Harness) -> None:
    harness.ingest("spec", 1)
    harness.clock.advance(DAY)
    effective = harness.clock.now_ms() + 5 * DAY
    harness.ingest("spec", 2, valid_from=effective)
    harness.clock.advance(DAY)

    def crash(at: str) -> None:
        if at == "cancel:2:text":  # the cancelled revision is hidden in one store only
            raise SimulatedCrash(at)

    harness.registry._hook = crash
    with pytest.raises(SimulatedCrash):
        harness.registry.cancel("ns", "spec", "v2", harness.adapters())
    harness.reopen()
    harness.clock.set(effective + DAY)  # recovery only after the cancelled revision's date
    harness.allow_gaps = True  # a late recovery may hide both for a moment, never show both
    report = harness.registry.recover(harness.adapters())
    assert [op for _, op in report.operations] == ["cancel"]
    assert harness.current_seq() == 1
    harness.assert_clean()


# -- revision detection: links (M6, ADR 0007) -----------------------------------------------


def _link_renamed(harness: Harness) -> tuple[str, str, str]:
    """Release ``spec``, then a renamed file with the same source id: an automatic link."""
    harness.ingest("spec", 1, source_id="src-1")
    older = harness.watch
    assert older is not None
    harness.family = [older]
    txn = harness.start("spec (renamed)", 2, source_id="src-1")
    harness.family.append(txn.doc_key)
    harness.write_units(txn, 2, 3, 3)
    txn.commit()
    (link,) = harness.registry.links("ns", "spec")
    return older, txn.doc_key, link.link_id


def test_an_automatic_link_never_shows_two_documents_or_none(harness: Harness) -> None:
    older, newer, _ = _link_renamed(harness)
    assert harness.probes > 0
    now = harness.clock.now_ms()
    for store in harness.stores.values():
        seen = {str(point[DOC]) for point in store.inner.scan(filters.visible(now, now), [DOC])}
        assert seen == {newer}
    assert harness.registry.resolve("ns", "spec") is None
    harness.assert_clean()
    del older


def test_a_store_failure_during_a_link_switch_is_undone(harness: Harness) -> None:
    harness.ingest("spec", 1, source_id="src-1")
    older = harness.watch
    assert older is not None
    harness.family = [older]
    txn = harness.start("spec (renamed)", 2, source_id="src-1")
    harness.family.append(txn.doc_key)
    harness.write_units(txn, 2, 3, 3)
    harness.stores["text"].fail = fail_nth("A")
    with pytest.raises(SwitchAborted):
        txn.commit()
    harness.stores["text"].fail = None
    harness.clock.advance(3 * DELAY)
    assert harness.registry.resolve("ns", "spec") is not None
    (link,) = harness.registry.links("ns", "spec")
    assert (link.state.value, link.reason) == ("rejected", "aborted")
    harness.assert_clean()


def test_undo_link_shows_both_documents_again_in_every_store(harness: Harness) -> None:
    older, newer, link_id = _link_renamed(harness)
    harness.clock.advance(DAY)
    harness.family = []
    harness.watch = None
    harness.registry.undo_link(link_id, harness.adapters())
    now = harness.clock.now_ms()
    for store in harness.stores.values():
        seen = Counter(
            str(point[DOC]) for point in store.inner.scan(filters.visible(now, now), [DOC])
        )
        assert seen == {older: 3, newer: 3}
        fast = Counter(
            str(point[DOC]) for point in store.inner.scan(filters.in_force_now(now), [DOC])
        )
        assert fast == seen
    harness.assert_clean()


def test_purge_after_link_and_undo_leaves_nothing_in_any_store(harness: Harness) -> None:
    older, newer, link_id = _link_renamed(harness)
    harness.family = []
    harness.watch = None
    harness.registry.undo_link(link_id, harness.adapters())
    harness.registry.purge("ns", "spec (renamed)", harness.adapters())
    harness.registry.purge("ns", "spec", harness.adapters())
    for store in harness.stores.values():
        assert store.inner.count(filters.documents([older, newer])) == 0
    assert harness.registry.link(link_id).evidence is None
    harness.assert_clean()


def test_the_fast_current_filter_agrees_in_every_store(harness: Harness) -> None:
    harness.ingest("spec", 1)
    harness.ingest("spec", 2, valid_from=harness.clock.now_ms() + 10 * DAY)
    harness.ingest("other", 1)
    harness.ingest("other", 2)
    harness.watch = None
    harness.released = False
    harness.registry.cancel("ns", "spec", 2, harness.adapters())
    harness.registry.withdraw("ns", "other", harness.adapters())
    harness.ingest("third", 1)
    harness.ingest("third", 2, valid_from=harness.clock.now_ms() - DAY)
    now = harness.clock.now_ms()
    for t in (now, now + DELAY, now + 10 * DAY, now + 11 * DAY, now + 400 * DAY):
        for name, store in harness.stores.items():
            full = {p["_id"] for p in store.inner.scan(filters.visible(t, t), [SEQ])}
            fast = {p["_id"] for p in store.inner.scan(filters.in_force_now(t), [SEQ])}
            assert fast == full, (name, t)
    harness.assert_clean()


@pytest.mark.skipif(not os.environ.get("REVCITE_QDRANT_URL"), reason="needs a Qdrant server")
def test_one_client_serves_a_batch_with_links_without_new_connections(tmp_path: Path) -> None:
    """Connection reuse on a real server: plans with the probe, writes and switches of a batch
    all go through the host's one gRPC client; host sockets in TIME_WAIT do not climb."""
    import subprocess

    from qdrant_client import QdrantClient, models

    from revcite import DetectorConfig
    from revcite.adapters.qdrant import QdrantAdapter, QdrantProbe

    from .test_links import _chunks, embed, spec

    def time_wait() -> int:
        out = subprocess.run(
            ["/usr/sbin/netstat", "-an", "-p", "tcp"], capture_output=True, text=True, check=False
        ).stdout
        return sum(
            1
            for line in out.splitlines()
            if "TIME_WAIT" in line and (".6333 " in line or ".6334 " in line)
        )

    url = os.environ["REVCITE_QDRANT_URL"]
    client = QdrantClient(url=url, prefer_grpc=True, grpc_port=6334)
    collection = f"revcite_reuse_{uuid.uuid4().hex[:8]}"
    client.create_collection(
        collection, vectors_config=models.VectorParams(size=256, distance=models.Distance.COSINE)
    )
    adapter = QdrantAdapter(client, collection, name="text")
    probe = QdrantProbe(client, collection, model="test-model", name="text")
    clock = ManualClock(T0)
    before = time_wait()
    try:
        with Registry.open(tmp_path / "r", clock=clock, detector=DetectorConfig(
                embedding_model="test-model", cutoff=0.9)) as reg:  # fmt: skip
            for index in range(30):
                text = spec(f"part {index % 10}", (index, index + 1, index + 2))
                vectors = [embed(chunk) for chunk in _chunks(text)]
                plan = reg.plan("ns", f"doc-{index}.pdf", text.encode(), text=text,
                                vectors=vectors, probe=probe, auto_link=True)  # fmt: skip
                txn = reg.begin(plan, text.encode(), [adapter])
                points = []
                for number, vector in enumerate(vectors):
                    unit = txn.unit_payload(Locator(chunk=number))
                    points.append(models.PointStruct(id=unit.unit_id, vector=vector,
                                                     payload=dict(unit.fields)))  # fmt: skip
                client.upsert(collection, points=points, wait=True)
                txn.commit(wait=False)
                clock.advance(5 * SECOND)
            assert probe.calls == 30
            assert len(reg.links("ns", "doc-0.pdf")) >= 1
            assert reg.verify_log().ok
    finally:
        client.delete_collection(collection)
        client.close()
    assert time_wait() - before <= 2
