# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Citations: their dict and URI forms, ``pin()`` and ``check()`` (ADR 0001, ADR 0003)."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from revcite import (
    Citation,
    CitationCheck,
    CitationStatus,
    Locator,
    ManualClock,
    Registry,
    Revision,
)
from revcite.adapters import MemoryAdapter
from revcite.clock import END, from_ms, iso
from revcite.filters import Eq
from revcite.units import DOC, REV, SEQ, UNIT

from .conftest import DAY, SECOND, T0

DELAY = 2 * SECOND

# -- the dict and URI forms -----------------------------------------------------------------

TEXT = st.text(max_size=30)
OPTIONAL_TEXT = st.none() | TEXT
SHARE = st.integers(min_value=0, max_value=10_000).map(lambda k: k / 10_000)


@st.composite
def locators(draw: st.DrawFn) -> Locator:
    page = draw(st.none() | st.integers(min_value=1, max_value=100_000))
    page_end = None if page is None else draw(st.none() | st.integers(page, page + 40))
    rows = draw(
        st.none()
        | st.tuples(st.integers(0, 10_000), st.integers(0, 10_000)).map(lambda r: (min(r), max(r)))
    )
    return Locator(
        page=page,
        page_end=page_end,
        chunk=draw(st.none() | st.integers(min_value=0, max_value=100_000)),
        crop=draw(st.none() | st.tuples(SHARE, SHARE, SHARE, SHARE)),
        sheet=draw(OPTIONAL_TEXT),
        rows=rows,
    )


CITATIONS = st.builds(
    Citation,
    namespace=TEXT,
    doc_id=TEXT,
    seq=st.integers(min_value=1, max_value=10**9),
    rev_id=OPTIONAL_TEXT,
    label=OPTIONAL_TEXT,
    locator=st.none() | locators(),
    unit_hash=OPTIONAL_TEXT,
    recorded_at=st.integers(min_value=-(10**13), max_value=10**13),
)


@given(CITATIONS)
def test_the_dict_form_round_trips_through_json(citation: Citation) -> None:
    assert Citation.from_dict(json.loads(json.dumps(citation.to_dict()))) == citation


@given(CITATIONS)
def test_the_uri_form_round_trips(citation: Citation) -> None:
    uri = citation.to_uri()
    assert uri.startswith("revcite:")
    assert " " not in uri
    assert Citation.from_uri(uri) == citation


def test_ids_with_reserved_characters_survive_the_uri() -> None:
    citation = Citation(
        namespace="kb/main",
        doc_id="manuals/A@B#1?.pdf",
        seq=3,
        rev_id="sha256:ab",
        label="Rev. B & C",
        locator=Locator(page=12, chunk=4),
        unit_hash="sha256:cd",
        recorded_at=T0,
    )
    uri = citation.to_uri()
    assert uri == (
        "revcite:kb%2Fmain/manuals%2FA%40B%231%3F.pdf@3"
        f"?at={T0}&rev=sha256%3Aab&label=Rev.%20B%20%26%20C&unit=sha256%3Acd#page=12&chunk=4"
    )
    assert Citation.from_uri(uri) == citation
    bare = dataclasses.replace(citation, rev_id=None, label=None, locator=None, unit_hash=None)
    assert bare.to_uri() == f"revcite:kb%2Fmain/manuals%2FA%40B%231%3F.pdf@3?at={T0}"
    empty_locator = dataclasses.replace(bare, locator=Locator())
    assert empty_locator.to_uri().endswith("#")
    assert Citation.from_uri(empty_locator.to_uri()) == empty_locator


@pytest.mark.parametrize(
    ("uri", "message"),
    [
        ("https://example.com/manual.pdf", "not a revcite citation"),
        ("revcite:no-separators", "malformed"),
        ("revcite:kb/manual.pdf@x?at=1", "malformed"),
        ("revcite:kbmanual.pdf@1?at=1", "malformed"),
        ("revcite:kb/manual.pdf@\u0663?at=1", "malformed"),  # a non-ASCII digit
        ("revcite:kb/manual.pdf@1", "at=<milliseconds>"),
        ("revcite:kb/manual.pdf@1?at=soon", "at=<milliseconds>"),
        ("revcite:kb/manual.pdf@0?at=1", "seq >= 1"),
        ("revcite:kb/manual.pdf@1?at=1#page=0", "page numbers start at 1"),
        ("revcite:kb/manual.pdf@1?at=1#rows=9-2", "first <= last"),
    ],
)
def test_malformed_uris_are_refused(uri: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Citation.from_uri(uri)


GOOD: dict[str, object] = {"namespace": "kb", "doc_id": "manual.pdf", "seq": 1, "recorded_at": T0}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"namespace": None}, "namespace"),
        ({"doc_id": 5}, "doc_id"),
        ({"seq": 0}, "seq"),
        ({"seq": True}, "seq"),
        ({"seq": "1"}, "seq"),
        ({"recorded_at": "today"}, "recorded_at"),
        ({"recorded_at": False}, "recorded_at"),
        ({"label": 3}, "label"),
        ({"locator": {"page": 1, "colour": "red"}}, "unknown locator fields"),
    ],
)
def test_malformed_dicts_are_refused(change: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Citation.from_dict({**GOOD, **change})


def test_the_constructor_checks_its_values() -> None:
    with pytest.raises(ValueError, match="seq"):
        Citation("kb", "manual.pdf", 0, None, None, None, None, T0)
    with pytest.raises(ValueError, match="recorded_at"):
        Citation("kb", "manual.pdf", 1, None, None, None, None, True)


def test_a_check_as_a_dict() -> None:
    citation = Citation.from_dict(GOOD)
    check = CitationCheck(citation, CitationStatus.SUPERSEDED, T0 + DAY, 2, "Rev.B", False, True)
    assert not check.ok
    assert check.to_dict() == {
        "citation": citation.to_dict(),
        "status": "superseded",
        "checked_at": iso(T0 + DAY),
        "current_seq": 2,
        "current_label": "Rev.B",
        "text_still_present": False,
        "was_current_when_cited": True,
        "reason": None,
        "current_doc_id": None,
    }
    assert CitationCheck(citation, CitationStatus.FRESH, T0).ok


# -- pin() and check() against a registry ---------------------------------------------------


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
    hashes: Sequence[str],
    *,
    valid_from: int | None = None,
) -> Revision:
    """Index a revision with one unit per hash (two chunks per page) and release it."""
    plan = reg.plan("kb", "manual.pdf", data)
    txn = reg.begin(
        plan,
        data,
        [store],
        label=label,
        valid_from=None if valid_from is None else from_ms(valid_from),
        confirm=True,
    )
    for index, unit_hash in enumerate(hashes):
        payload = txn.unit_payload(Locator(page=1 + index // 2, chunk=index), unit_hash=unit_hash)
        store.write(payload.unit_id, {"text": f"chunk {index}", **payload.fields})
    return txn.commit()


def _hit(store: MemoryAdapter, seq: int, chunk: int) -> tuple[str, dict[str, object]]:
    """A search hit: the point id and payload of one chunk of one revision."""
    for point_id, payload in store.points.items():
        if payload[SEQ] == seq and payload["text"] == f"chunk {chunk}":
            return point_id, payload
    raise AssertionError(f"no chunk {chunk} in revision {seq}")


def test_pin_and_check_through_a_replacement(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    _release(reg, store, b"rev a", "Rev.A", ["h-torque-12", "h-intro"])
    point_id, payload = _hit(store, 1, 0)
    citation = reg.pin(payload, point_id=point_id)
    assert (citation.namespace, citation.doc_id, citation.seq) == ("kb", "manual.pdf", 1)
    assert citation.label == "Rev.A"
    assert citation.rev_id == payload[REV]
    assert citation.locator == Locator(page=1, chunk=0)
    assert citation.unit_hash == "h-torque-12"
    assert citation.recorded_at == reg.now()

    fresh = reg.check(citation)
    assert fresh.ok
    assert fresh.status is CitationStatus.FRESH
    assert (fresh.current_seq, fresh.current_label) == (1, "Rev.A")
    assert fresh.text_still_present is True
    assert fresh.was_current_when_cited is True
    assert fresh.checked_at == reg.now()

    # Rev.B changes the torque value (a new hash for chunk 0) and keeps the introduction.
    clock.advance(DAY)
    _release(reg, store, b"rev b", "Rev.B", ["h-torque-14", "h-intro"])
    stale = reg.check(citation)
    assert not stale.ok
    assert stale.status is CitationStatus.SUPERSEDED
    assert (stale.current_seq, stale.current_label) == (2, "Rev.B")
    assert stale.text_still_present is False
    assert stale.was_current_when_cited is True

    # An answer built from the old revision after the switch (a stale index or cache).
    intro_id, intro = _hit(store, 1, 1)
    late = reg.check(reg.pin(intro, point_id=intro_id))
    assert late.status is CitationStatus.SUPERSEDED
    assert late.text_still_present is True
    assert late.was_current_when_cited is False

    # A citation survives storage in both forms.
    assert reg.check(Citation.from_uri(citation.to_uri())) == stale
    assert reg.check_all([citation, Citation.from_dict(citation.to_dict())]) == [stale, stale]


def test_a_future_release_supersedes_on_its_effective_date(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    _release(reg, store, b"rev a", "Rev.A", ["h1"])
    citation = reg.pin(_hit(store, 1, 0)[1])
    effective = clock.now_ms() + 7 * DAY
    _release(reg, store, b"rev b", "Rev.B", ["h2"], valid_from=effective)
    early = reg.pin(_hit(store, 2, 0)[1])

    before = reg.check(citation)
    assert before.status is CitationStatus.FRESH
    assert before.current_seq == 1
    assert reg.check(early).status is CitationStatus.PENDING

    clock.set(effective)
    after = reg.check(citation)
    assert after.status is CitationStatus.SUPERSEDED
    assert after.current_seq == 2
    in_force = reg.check(early)
    assert in_force.status is CitationStatus.FRESH
    assert in_force.was_current_when_cited is False  # pinned before it came into force


def test_pin_refuses_hits_it_cannot_trace(reg: Registry, store: MemoryAdapter) -> None:
    _release(reg, store, b"rev a", "Rev.A", ["h1"])
    _, payload = _hit(store, 1, 0)
    with pytest.raises(ValueError, match="no revcite revision"):
        reg.pin({"text": "a host point without revcite fields"})
    with pytest.raises(ValueError, match="no revcite revision"):
        reg.pin({**payload, SEQ: True})
    with pytest.raises(ValueError, match="not in this registry"):
        reg.pin({**payload, DOC: "an-unknown-key"})
    with pytest.raises(ValueError, match="not in this registry"):
        reg.pin({**payload, SEQ: 9})
    with pytest.raises(ValueError, match="content id"):
        reg.pin({**payload, REV: "sha256:" + "0" * 64})


def test_pin_refuses_a_revision_that_was_never_released(
    reg: Registry, store: MemoryAdapter
) -> None:
    _release(reg, store, b"rev a", "Rev.A", ["h1"])
    txn = reg.begin(reg.plan("kb", "manual.pdf", b"rev b"), b"rev b", [store], confirm=True)
    payload = txn.unit_payload(Locator(page=1, chunk=0), unit_hash="h2")
    with pytest.raises(ValueError, match="never released"):
        reg.pin(payload.fields)
    writing = Citation("kb", "manual.pdf", 2, None, None, None, "h2", reg.now())
    assert reg.check(writing).status is CitationStatus.UNKNOWN
    assert reg.check(writing).reason == "the revision was never released"
    txn.abort()
    aborted = reg.check(writing)
    assert aborted.status is CitationStatus.UNKNOWN
    assert aborted.reason == "the revision was never released"


def test_pin_locators_and_unit_hashes(reg: Registry, store: MemoryAdapter) -> None:
    _release(reg, store, b"rev a", "Rev.A", ["h1"])
    point_id, payload = _hit(store, 1, 0)
    assert reg.pin(payload, locator=Locator(page=7)).locator == Locator(page=7)
    assert reg.pin(payload, point_id=point_id, locator=Locator(page=7)).locator == Locator(page=7)
    assert reg.pin(payload).locator is None
    assert reg.pin(payload, point_id="not-a-point-id").locator is None
    without_hash = {key: value for key, value in payload.items() if key != UNIT}
    assert reg.pin(without_hash, point_id=point_id).unit_hash == "h1"  # from the unit records
    assert reg.pin(without_hash).unit_hash is None
    unknown_text = reg.check(reg.pin(without_hash))
    assert unknown_text.ok
    assert unknown_text.text_still_present is None


def test_check_reports_citations_it_cannot_trace(reg: Registry, store: MemoryAdapter) -> None:
    _release(reg, store, b"rev a", "Rev.A", ["h1"])
    citation = reg.pin(_hit(store, 1, 0)[1])
    cases = {
        "no such document": dataclasses.replace(citation, doc_id="other.pdf"),
        "no such revision": dataclasses.replace(citation, seq=5),
        "the content id differs from the registry's": dataclasses.replace(
            citation, rev_id="sha256:" + "0" * 64
        ),
        "namespace must be 1 to 256 characters, without NUL": dataclasses.replace(
            citation, namespace=""
        ),
    }
    for reason, broken in cases.items():
        result = reg.check(broken)
        assert result.status is CitationStatus.UNKNOWN
        assert result.reason == reason
        assert not result.ok
    # A citation without a content id (for example from an adopted document) is still checked.
    assert reg.check(dataclasses.replace(citation, rev_id=None)).ok


def test_archived_revisions(tmp_path: Path, clock: ManualClock) -> None:
    reg = Registry.open(tmp_path / "r", clock=clock, switch_delay_ms=DELAY)
    store = MemoryAdapter("text", retention="delete_on_supersede")
    _release(reg, store, b"rev a", "Rev.A", ["h1"])
    citation = reg.pin(_hit(store, 1, 0)[1])
    _release(reg, store, b"rev b", "Rev.B", ["h1"])
    result = reg.check(citation)
    assert result.status is CitationStatus.ARCHIVED  # superseded, and its units were deleted
    assert result.current_seq == 2
    assert result.text_still_present is True


def test_withdrawn_and_cancelled_revisions(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    # The API to withdraw or cancel a revision comes in M4; here the registry row is set directly.
    _release(reg, store, b"rev a", "Rev.A", ["h1"])
    citation = reg.pin(_hit(store, 1, 0)[1])
    doc_key = str(_hit(store, 1, 0)[1][DOC])
    clock.advance(DAY)
    now = reg.now()
    with sqlite3.connect(reg.root / "registry.sqlite") as conn:
        conn.execute(
            "UPDATE revisions SET valid_to = ?, valid_to_recorded_at = ?, "
            "valid_to_reason = 'withdrawn' WHERE doc_key = ? AND seq = 1",
            (now, now, doc_key),
        )
    withdrawn = reg.check(citation)
    assert withdrawn.status is CitationStatus.WITHDRAWN
    assert (withdrawn.current_seq, withdrawn.current_label) == (None, None)
    assert withdrawn.text_still_present is None
    with sqlite3.connect(reg.root / "registry.sqlite") as conn:
        conn.execute(
            "UPDATE revisions SET valid_to = ?, valid_to_recorded_at = ?, valid_to_reason = NULL, "
            "retired_at = ? WHERE doc_key = ? AND seq = 1",
            (END, END, now, doc_key),
        )
    assert reg.check(citation).status is CitationStatus.CANCELLED


def test_a_withdrawn_document_is_reported_for_older_citations(
    reg: Registry, store: MemoryAdapter, clock: ManualClock
) -> None:
    # Rev.A is superseded by Rev.B, then Rev.B is withdrawn (set directly until M4).
    _release(reg, store, b"rev a", "Rev.A", ["h1"])
    old = reg.pin(_hit(store, 1, 0)[1])
    clock.advance(DAY)
    _release(reg, store, b"rev b", "Rev.B", ["h2"])
    newer = reg.pin(_hit(store, 2, 0)[1])
    assert reg.check(old).status is CitationStatus.SUPERSEDED
    clock.advance(DAY)
    now = reg.now()
    with sqlite3.connect(reg.root / "registry.sqlite") as conn:
        conn.execute(
            "UPDATE revisions SET valid_to = ?, valid_to_recorded_at = ?, "
            "valid_to_reason = 'withdrawn' WHERE doc_key = ? AND seq = 2",
            (now, now, str(_hit(store, 2, 0)[1][DOC])),
        )
    for citation in (old, newer):
        result = reg.check(citation)
        assert result.status is CitationStatus.WITHDRAWN
        assert result.current_seq is None


def test_every_released_status_has_a_citation_status() -> None:
    from revcite.model import Status
    from revcite.registry import _CITATION_STATUS

    released = set(Status) - {Status.WRITING, Status.ABORTED}
    assert set(_CITATION_STATUS) == released
    for status, citation_status in _CITATION_STATUS.items():
        expected = "fresh" if status is Status.CURRENT else status.value
        assert citation_status.value == expected


def test_checking_against_an_adopted_revision(reg: Registry, store: MemoryAdapter) -> None:
    store.write("p1", {"file": "manual.pdf", "text": "a passage indexed before revcite"})
    reg.adopt("kb", "manual.pdf", [store], Eq("file", "manual.pdf"), label="Rev.A")
    payload = store.points["p1"]
    citation = reg.pin(payload, point_id="p1", locator=Locator(page=3))
    assert citation.rev_id is None  # the original file was not available
    assert citation.unit_hash is None
    assert citation.locator == Locator(page=3)
    result = reg.check(dataclasses.replace(citation, unit_hash="sha256:aa"))
    assert result.ok
    assert result.text_still_present is None  # revcite never saw the adopted units
