# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from dataclasses import dataclass

import pytest
from hypothesis import given
from hypothesis import strategies as st

from revcite import filters, validity
from revcite.clock import END
from revcite.filters import And, Eq, In, Or, Range
from revcite.units import (
    DOC,
    REC_FROM,
    REC_TO,
    SEQ,
    STATE,
    VAL_FROM,
    VAL_TO,
    VAL_TO_PREV,
    VAL_TO_REC,
)

TIMES = st.integers(min_value=0, max_value=20) | st.just(END)


@dataclass(frozen=True)
class Timeline:
    state: str
    recorded_at: int
    retired_at: int
    valid_from: int
    valid_to: int
    valid_to_recorded_at: int
    valid_to_prev: int


@given(
    st.sampled_from(["ready", "writing"]),
    TIMES,
    TIMES,
    TIMES,
    TIMES,
    TIMES,
    TIMES,
    st.integers(min_value=0, max_value=21),
    st.integers(min_value=0, max_value=21),
)
def test_the_filter_equals_the_python_predicate(
    state: str,
    rec_from: int,
    rec_to: int,
    val_from: int,
    val_to: int,
    val_to_rec: int,
    val_to_prev: int,
    r: int,
    v: int,
) -> None:
    timeline = Timeline(state, rec_from, rec_to, val_from, val_to, val_to_rec, val_to_prev)
    payload = {
        STATE: state,
        REC_FROM: rec_from,
        REC_TO: rec_to,
        VAL_FROM: val_from,
        VAL_TO: val_to,
        VAL_TO_REC: val_to_rec,
        VAL_TO_PREV: val_to_prev,
    }
    assert filters.matches(filters.visible(r, v), payload) == validity.visible(timeline, r, v)


def test_missing_fields_and_wrong_types_never_match() -> None:
    assert not filters.matches(Eq(SEQ, 1), {})
    assert not filters.matches(Range(SEQ, gte=0), {SEQ: "1"})
    assert not filters.matches(Range(SEQ, gte=0), {SEQ: True})
    assert not filters.matches(Eq(SEQ, 1), {SEQ: True})
    assert filters.matches(Eq(SEQ, 1), {SEQ: 1})
    assert not filters.matches(filters.visible(5, 5), {"text": "a host point"})


def test_range_bounds() -> None:
    payload = {SEQ: 5}
    assert filters.matches(Range(SEQ, gt=4, lt=6), payload)
    assert filters.matches(Range(SEQ, gte=5, lte=5), payload)
    assert not filters.matches(Range(SEQ, gt=5), payload)
    assert not filters.matches(Range(SEQ, lt=5), payload)


def test_composition_helpers() -> None:
    assert filters.all_of(Eq(SEQ, 1)) == And((Eq(SEQ, 1),))
    assert filters.any_of(Eq(SEQ, 1), Eq(SEQ, 2)) == Or((Eq(SEQ, 1), Eq(SEQ, 2)))
    assert filters.matches(filters.any_of(Eq(SEQ, 1), Eq(SEQ, 2)), {SEQ: 2})
    assert filters.matches(filters.namespace("kb"), {"rc_ns": "kb"})
    assert filters.matches(filters.document("d"), {"rc_doc": "d"})
    assert filters.matches(filters.revision("d", 2), {"rc_doc": "d", SEQ: 2})
    writing = {"rc_doc": "d", SEQ: 2, STATE: "writing"}
    assert filters.matches(filters.writing("d", 2), writing)
    with pytest.raises(ValueError, match="at least one"):
        Or(())


def test_in_and_document_lists() -> None:
    assert filters.matches(In(SEQ, (1, 2)), {SEQ: 2})
    assert not filters.matches(In(SEQ, (1, 2)), {SEQ: 3})
    assert not filters.matches(In(SEQ, (1,)), {SEQ: True})
    assert not filters.matches(In(SEQ, (1,)), {})
    assert filters.matches(In(DOC, ("a", 7)), {DOC: 7})
    with pytest.raises(ValueError, match="at least one value"):
        In(SEQ, ())
    assert filters.documents([]) == filters.NOTHING
    assert filters.documents(["a", "a"]) == Eq(DOC, "a")
    assert filters.documents(["a", "b", "a"]) == In(DOC, ("a", "b"))
    assert not filters.matches(filters.NOTHING, {DOC: "a"})


def test_same_revision_as_a_hit() -> None:
    hit = {DOC: "d", SEQ: 2, "text": "a passage"}
    same = filters.same_revision_as(hit)
    assert filters.matches(same, {DOC: "d", SEQ: 2, STATE: "ready"})
    assert not filters.matches(same, {DOC: "d", SEQ: 1, STATE: "ready"})
    assert not filters.matches(same, {DOC: "d", SEQ: 2, STATE: "writing"})
    for broken in ({SEQ: 2}, {DOC: "d"}, {DOC: "d", SEQ: "2"}, {DOC: "d", SEQ: True}):
        with pytest.raises(ValueError, match="no revcite revision"):
            filters.same_revision_as(broken)


def test_a_revision_filter_and_host_conditions() -> None:
    rf = filters.RevisionFilter(expr=Eq(DOC, "d"), mode="current", recorded_time=5, valid_time=5)
    combined = rf.and_(Eq("lang", "it"), Range(SEQ, gte=2))
    assert combined == And((Eq(DOC, "d"), Eq("lang", "it"), Range(SEQ, gte=2)))
    assert filters.matches(combined, {DOC: "d", "lang": "it", SEQ: 2})
    assert not filters.matches(combined, {DOC: "d", "lang": "en", SEQ: 2})
