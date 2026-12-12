# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""``Registry.filter()``: modes, times and argument checks (ADR 0003).

What the filters select in real stores is checked by the conformance suite.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from revcite import Locator, ManualClock, Registry, RevisionFilter
from revcite.adapters import MemoryAdapter
from revcite.clock import from_ms
from revcite.filters import NOTHING, And, Eq
from revcite.units import DOC, SEQ, STATE

from .conftest import DAY, SECOND, T0


@pytest.fixture
def reg(tmp_path: Path, clock: ManualClock) -> Registry:
    registry = Registry.open(tmp_path / "r", clock=clock, switch_delay_ms=2 * SECOND)
    store = MemoryAdapter("text")
    for namespace, doc_id in (("kb", "manual.pdf"), ("other", "notes.txt")):
        data = f"{namespace} {doc_id}".encode()
        txn = registry.begin(registry.plan(namespace, doc_id, data), data, [store], label="Rev.A")
        payload = txn.unit_payload(Locator(page=1))
        store.write(payload.unit_id, dict(payload.fields))
        txn.commit()
    return registry


def test_modes_and_their_times(reg: Registry) -> None:
    now = reg.now()
    current = reg.filter()
    assert isinstance(current, RevisionFilter)
    assert (current.mode, current.recorded_time, current.valid_time) == ("current", now, now)
    at = from_ms(T0 + DAY)
    valid = reg.filter(as_of=at)
    assert (valid.mode, valid.recorded_time, valid.valid_time) == ("valid", now, T0 + DAY)
    recorded = reg.filter(as_of=at, time="recorded")
    assert (recorded.mode, recorded.recorded_time, recorded.valid_time) == (
        "recorded",
        T0 + DAY,
        T0 + DAY,
    )
    one = reg.filter(revision=("kb", "manual.pdf", "Rev.A"))
    assert (one.mode, one.recorded_time, one.valid_time) == ("revision", None, None)
    assert one.expr == reg.filter(revision=("kb", "manual.pdf", 1)).expr
    doc_key = reg.document("kb", "manual.pdf").doc_key  # type: ignore[union-attr]
    assert one.expr == And((Eq(DOC, doc_key), Eq(SEQ, 1), Eq(STATE, "ready")))


def test_scopes_are_added_with_and(reg: Registry) -> None:
    doc_key = reg.document("kb", "manual.pdf").doc_key  # type: ignore[union-attr]
    scoped = reg.filter(namespace="kb", documents=[("kb", "manual.pdf")])
    assert isinstance(scoped.expr, And)
    assert scoped.expr.items[1:] == (Eq("rc_ns", "kb"), Eq(DOC, doc_key))
    assert reg.filter(documents=[("kb", "missing.pdf")]).expr.items[1] == NOTHING  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"time": "transaction"}, "unknown time axis"),
        (
            {"as_of": datetime(2026, 1, 2, tzinfo=UTC), "revision": ("kb", "manual.pdf", 1)},
            "cannot be combined",
        ),
        ({"revision": ("kb", "missing.pdf", 1)}, "unknown document"),
        ({"revision": ("kb", "manual.pdf", "Rev.Z")}, "no ready revision"),
        ({"revision": ("kb", "manual.pdf", 2)}, "no ready revision"),
        ({"revision": ("kb", "manual.pdf", True)}, "no ready revision"),
        ({"as_of": datetime(2026, 1, 2)}, "naive datetime"),
        ({"namespace": ""}, "namespace must be"),
        ({"documents": [("kb", "")]}, "doc_id must be"),
    ],
)
def test_argument_checks(reg: Registry, kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        reg.filter(**kwargs)  # type: ignore[arg-type]


def test_an_aborted_revision_cannot_be_selected(reg: Registry) -> None:
    store = MemoryAdapter("text")
    txn = reg.begin(
        reg.plan("kb", "manual.pdf", b"draft"), b"draft", [store], label="Rev.B", confirm=True
    )
    txn.abort()
    with pytest.raises(ValueError, match=r"no ready revision 'Rev\.B'"):
        reg.filter(revision=("kb", "manual.pdf", "Rev.B"))
