# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Registry lifecycle, validation, resolve(), status and clock handling."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from revcite import (
    END,
    ClockError,
    HistoryConflict,
    IndexState,
    ManualClock,
    Registry,
    Revision,
    SchemaError,
    State,
    Status,
)
from revcite.clock import from_ms
from revcite.registry import CLOCK_TOLERANCE_MS

from .conftest import DAY, SECOND, T0


def _register(registry: Registry, doc: str, data: bytes, **kwargs: object) -> Revision:
    plan = registry.plan("ns", doc, data)
    return registry.register(plan, data, **kwargs)  # type: ignore[arg-type]


def test_open_creates_and_reopens(tmp_path: Path, clock: ManualClock) -> None:
    root = tmp_path / "r"
    with Registry.open(root, clock=clock, actor="setup") as reg:
        registry_id = reg.registry_id
        _register(reg, "a.pdf", b"v1")
        assert reg.root == root
        assert reg.clock is clock
        first = reg.log()[0]
        assert first.type == "registry.created"
        assert first.actor == "setup"
    with Registry.open(root, clock=clock, create=False) as reg:
        assert reg.registry_id == registry_id
        assert len(reg.revisions("ns", "a.pdf")) == 1


def test_open_without_create_needs_an_existing_registry(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        Registry.open(tmp_path / "missing", create=False)


def test_detector_settings_are_checked(tmp_path: Path) -> None:
    from revcite import DetectorConfig

    with pytest.raises(ValueError, match="low threshold"):
        DetectorConfig(text_low=0.9, text_high=0.5)
    with pytest.raises(ValueError, match="sample"):
        DetectorConfig(sample=0)
    with pytest.raises(ValueError, match="max_candidates"):
        DetectorConfig(max_candidates=0)
    config = DetectorConfig(text_high=0.95)
    with Registry.open(tmp_path, detector=config) as reg:
        assert reg.detector is config


def test_unknown_schema_version_is_refused(tmp_path: Path, clock: ManualClock) -> None:
    root = tmp_path / "r"
    Registry.open(root, clock=clock).close()
    with sqlite3.connect(root / "registry.sqlite") as conn:
        conn.execute("PRAGMA user_version = 99")
    with pytest.raises(SchemaError, match="99"):
        Registry.open(root, clock=clock)


def test_other_near_duplicate_algorithm_is_refused(tmp_path: Path, clock: ManualClock) -> None:
    root = tmp_path / "r"
    Registry.open(root, clock=clock).close()
    with sqlite3.connect(root / "registry.sqlite") as conn:
        conn.execute("UPDATE meta SET value = 'minhash-v0' WHERE key = 'minhash'")
    with pytest.raises(SchemaError, match="near-duplicate"):
        Registry.open(root, clock=clock)


@pytest.mark.parametrize(
    ("namespace", "doc_id"),
    [("", "a"), ("ns", ""), ("ns", "a\x00b"), ("x" * 257, "a"), ("ns", "é" * 2049)],
)
def test_invalid_identifiers(registry: Registry, namespace: str, doc_id: str) -> None:
    with pytest.raises(ValueError, match="must be"):
        registry.plan(namespace, doc_id, b"x")


def test_invalid_fields(registry: Registry) -> None:
    plan = registry.plan("ns", "a.pdf", b"x")
    with pytest.raises(ValueError, match="label"):
        registry.register(plan, b"x", label="L" * 257)
    with pytest.raises(ValueError, match="naive"):
        registry.register(plan, b"x", valid_from=datetime(2026, 1, 1))


def test_identifiers_are_normalised(registry: Registry) -> None:
    _register(registry, "Spéc.pdf", b"x")  # decomposed accent
    assert registry.document("ns", "Spéc.pdf") is not None  # composed accent finds it
    assert registry.document("ns", "unknown") is None
    assert registry.revisions("ns", "unknown") == []


def test_blank_fields_become_none(registry: Registry) -> None:
    revision = _register(registry, "a.pdf", b"x", label="  ", change_note=" fixed typo ")
    assert revision.label is None
    assert revision.change_note == "fixed typo"


def test_resolve_modes_follow_adr_0003(registry: Registry, clock: ManualClock) -> None:
    v1 = _register(registry, "spec", b"v1", label="Rev.A")
    clock.advance(10 * DAY)
    # Rev.B released now but effective 3 days ago (backdated).
    v2 = _register(registry, "spec", b"v2", label="Rev.B", valid_from=from_ms(T0 + 7 * DAY))
    now = clock.now_ms()
    assert registry.resolve("ns", "spec") == registry.revisions("ns", "spec")[1]
    assert v2.supersedes == v1.seq
    as_of = from_ms(T0 + 8 * DAY)
    valid = registry.resolve("ns", "spec", at=as_of, time="valid")
    recorded = registry.resolve("ns", "spec", at=as_of, time="recorded")
    assert valid is not None
    assert valid.label == "Rev.B"  # as known now
    assert recorded is not None
    assert recorded.label == "Rev.A"  # what the registry showed then
    assert registry.resolve("ns", "spec", at=from_ms(T0 - DAY), time="recorded") is None
    old = registry.revisions("ns", "spec")[0]
    assert (old.valid_to, old.valid_to_recorded_at, old.valid_to_prev) == (T0 + 7 * DAY, now, END)
    with pytest.raises(ValueError, match="needs 'at'"):
        registry.resolve("ns", "spec", time="valid")
    with pytest.raises(ValueError, match="not used"):
        registry.resolve("ns", "spec", at=as_of)
    with pytest.raises(ValueError, match="unknown time mode"):
        registry.resolve("ns", "spec", at=as_of, time="sideways")  # type: ignore[arg-type]


def test_future_release_is_pending_then_current(registry: Registry, clock: ManualClock) -> None:
    _register(registry, "spec", b"v1")
    clock.advance(DAY)
    v2 = _register(registry, "spec", b"v2", valid_from=from_ms(T0 + 5 * DAY))
    assert registry.status(v2) == Status.PENDING
    first = registry.revisions("ns", "spec")[0]
    assert registry.status(first) == Status.CURRENT
    clock.set(T0 + 5 * DAY)
    assert registry.status(registry.revisions("ns", "spec")[1]) == Status.CURRENT
    assert registry.status(registry.revisions("ns", "spec")[0]) == Status.SUPERSEDED


def test_rewriting_history_is_refused(registry: Registry, clock: ManualClock) -> None:
    _register(registry, "spec", b"v1")
    clock.advance(DAY)
    _register(registry, "spec", b"v2")
    clock.advance(DAY)
    with pytest.raises(HistoryConflict):
        _register(registry, "spec", b"between", valid_from=from_ms(T0 + DAY // 2))
    assert len(registry.revisions("ns", "spec")) == 2


def test_recorded_times_are_strictly_increasing(registry: Registry, clock: ManualClock) -> None:
    first = _register(registry, "a", b"1")
    second = _register(registry, "b", b"2")  # same clock reading
    assert second.recorded_at > first.recorded_at
    clock.set(clock.now_ms() - SECOND)  # small step back: tolerated
    third = _register(registry, "c", b"3")
    assert third.recorded_at > second.recorded_at
    clock.set(clock.now_ms() - CLOCK_TOLERANCE_MS - SECOND)
    with pytest.raises(ClockError):
        _register(registry, "d", b"4")


def test_metadata_is_never_in_clear_in_the_log(registry: Registry) -> None:
    _register(
        registry,
        "Mario-Rossi-contract.pdf",
        b"secret bytes",
        label="Rev.1",
        title="Contract with Mario Rossi",
        change_note="salary updated",
        source_uri="file:///hr/Mario-Rossi-contract.pdf",
    )
    dumped = json.dumps([event.to_dict() for event in registry.log()])
    for clear in ("Mario", "Rossi", "salary", "Rev.1", "/hr/"):
        assert clear not in dumped


def _revision(**changes: object) -> Revision:
    base: dict[str, object] = {
        "doc_key": "k",
        "seq": 1,
        "rev_id": None,
        "size": None,
        "mime": None,
        "label": None,
        "state": State.READY,
        "valid_from": 100,
        "valid_to": END,
        "valid_to_recorded_at": END,
        "valid_to_prev": END,
        "valid_to_reason": None,
        "recorded_at": 100,
        "retired_at": END,
        "supersedes": None,
        "approved_by": None,
        "approved_at": None,
        "source_uri": None,
        "created_by": None,
        "created_at": 100,
        "change_note": None,
        "unit_count": None,
        "units_root": None,
        "index_state": IndexState.NONE,
        "blob_present": True,
    }
    base.update(changes)
    return Revision(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({}, Status.CURRENT),
        ({"state": State.WRITING}, Status.WRITING),
        ({"state": State.ABORTED}, Status.ABORTED),
        ({"recorded_at": END}, Status.DRAFT),
        ({"retired_at": 150}, Status.CANCELLED),
        ({"retired_at": 150, "index_state": IndexState.REMOVED}, Status.ARCHIVED),
        ({"valid_from": 300}, Status.PENDING),
        ({"recorded_at": 300}, Status.PENDING),
        (
            {"valid_to": 150, "valid_to_recorded_at": 150, "valid_to_reason": "superseded"},
            Status.SUPERSEDED,
        ),
        (
            {"valid_to": 150, "valid_to_recorded_at": 150, "valid_to_reason": "withdrawn"},
            Status.WITHDRAWN,
        ),
        (
            {"valid_to": 150, "valid_to_recorded_at": 150, "index_state": IndexState.REMOVED},
            Status.ARCHIVED,
        ),
    ],
)
def test_status_derivation(changes: dict[str, object], expected: Status) -> None:
    assert _revision(**changes).status(200) == expected


def test_purged_status() -> None:
    assert _revision().status(200, purged=True) == Status.PURGED


def test_value_objects_serialise(registry: Registry) -> None:
    revision = _register(registry, "a.pdf", b"x", label="Rev.A")
    data = revision.to_dict(registry.now())
    assert data["status"] == "current"
    assert data["valid_to_iso"] == "END"
    assert revision.to_dict()["state"] == "ready"
    document = registry.document("ns", "a.pdf")
    assert document is not None
    json.dumps(document.to_dict())
    json.dumps([event.to_dict() for event in registry.log()])


def test_log_filters(registry: Registry, clock: ManualClock) -> None:
    _register(registry, "a.pdf", b"1")
    clock.advance(SECOND)
    _register(registry, "b.pdf", b"2")
    for_a = registry.log(namespace="ns", doc_id="a.pdf")
    assert [event.type for event in for_a] == ["doc.created", "rev.registered"]
    assert registry.log(namespace="ns", doc_id="nope") == []
    assert [event.seq for event in registry.log(after=2, limit=2)] == [3, 4]
    assert registry.head() == registry.log()[-1].hash
    with pytest.raises(ValueError, match="both"):
        registry.log(namespace="ns")


def test_registered_timestamps_use_utc(registry: Registry) -> None:
    effective = datetime(2025, 4, 30, tzinfo=UTC)
    revision = _register(registry, "ECSS-Q-ST-70-60C", b"pdf", valid_from=effective)
    assert from_ms(revision.valid_from) == effective
