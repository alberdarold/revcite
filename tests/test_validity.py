# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Visibility predicate and release rules (ADR 0003), including a model-based property test."""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from revcite import HistoryConflict, InvalidValidity, ManualClock, Registry
from revcite.clock import END, from_ms
from revcite.validity import TimeChange, plan_cancel, plan_release, plan_withdrawal, visible

from .conftest import SECOND, T0


@dataclass(frozen=True)
class Rev:
    seq: int
    valid_from: int
    valid_to: int = END
    valid_to_recorded_at: int = END
    valid_to_prev: int = END
    recorded_at: int = 0
    retired_at: int = END
    state: str = "ready"


# -- plan_release -----------------------------------------------------------------------------


def test_first_release() -> None:
    change = plan_release([], 100, now=100)
    assert (change.valid_to, change.predecessor) == (END, None)


def test_immediate_release_ends_the_predecessor() -> None:
    change = plan_release([Rev(1, 50)], 100, now=100)
    assert (change.valid_to, change.predecessor, change.predecessor_old_valid_to) == (END, 1, END)


def test_future_and_backdated_releases() -> None:
    assert plan_release([Rev(1, 50)], 200, now=100).predecessor == 1
    assert plan_release([Rev(1, 50)], 80, now=100).predecessor == 1


def test_same_instant_is_invalid() -> None:
    with pytest.raises(InvalidValidity, match="same instant"):
        plan_release([Rev(1, 50)], 50, now=100)


def test_out_of_range_is_invalid() -> None:
    with pytest.raises(InvalidValidity, match="out of range"):
        plan_release([], END, now=100)


def test_backfill_older_than_everything() -> None:
    change = plan_release([Rev(1, 50)], 10, now=100)
    assert (change.valid_to, change.predecessor) == (50, None)


def test_insert_before_a_passed_boundary_is_a_history_conflict() -> None:
    released = [Rev(1, 50, valid_to=70, valid_to_recorded_at=60), Rev(2, 70)]
    with pytest.raises(HistoryConflict, match="frozen past"):
        plan_release(released, 60, now=100)


def test_insert_before_a_future_revision_is_allowed() -> None:
    released = [Rev(1, 50, valid_to=200, valid_to_recorded_at=90), Rev(2, 200, recorded_at=90)]
    change = plan_release(released, 150, now=100)
    assert (change.valid_to, change.predecessor, change.predecessor_old_valid_to) == (200, 1, 200)


def test_a_predecessor_that_already_ended_is_left_alone() -> None:
    released = [Rev(1, 50, valid_to=60, valid_to_recorded_at=60)]
    change = plan_release(released, 80, now=100)
    assert (change.valid_to, change.predecessor) == (END, None)


# -- visible: the worked examples of ADR 0003 --------------------------------------------------


def test_example_1_immediate_replace() -> None:
    t = 1_000
    v1 = Rev(1, 10, valid_to=t, valid_to_recorded_at=t, recorded_at=10)
    v2 = Rev(2, t, recorded_at=t)
    assert visible(v1, t - 1, t - 1)
    assert not visible(v2, t - 1, t - 1)
    assert not visible(v1, t, t)
    assert visible(v2, t, t)


def test_example_3_backdated_release() -> None:
    v1 = Rev(1, 10, valid_to=300, valid_to_recorded_at=500, recorded_at=10)
    v2 = Rev(2, 300, recorded_at=500)
    # As of 400 in valid time, asked at 600: v2 (as known now).
    assert not visible(v1, 600, 400)
    assert visible(v2, 600, 400)
    # As of 400 in recorded time: v1 (what the registry showed then).
    assert visible(v1, 400, 400)
    assert not visible(v2, 400, 400)


def test_state_and_retirement_hide_a_revision() -> None:
    assert not visible(Rev(1, 10, state="writing"), 100, 100)
    assert not visible(Rev(1, 10, retired_at=50), 100, 100)
    assert visible(Rev(1, 10, retired_at=150), 100, 100)


# -- model-based property test -----------------------------------------------------------------

Kind = Literal["now", "future", "past", "backfill"]
OPERATIONS = st.lists(
    st.tuples(
        st.integers(min_value=1, max_value=50),
        st.sampled_from(["now", "future", "past", "backfill"]),
        st.integers(min_value=1, max_value=40),
    ),
    min_size=1,
    max_size=10,
)
Snapshot = tuple[int, dict[int, tuple[int, int]]]


def _expected(snapshots: list[Snapshot], r: int, v: int) -> list[int]:
    """What a correct registry shows: the last snapshot known at r, evaluated at valid time v."""
    known = [state for at, state in snapshots if at <= r]
    if not known:
        return []
    in_force = [seq for seq, (start, end) in known[-1].items() if start <= v < end]
    assert len(in_force) <= 1, "the reference model itself found overlapping revisions"
    return in_force


@settings(max_examples=100, deadline=None)
@given(OPERATIONS)
def test_filters_match_a_reference_model(operations: list[tuple[int, Kind, int]]) -> None:
    clock = ManualClock(T0)
    snapshots: list[Snapshot] = []
    with tempfile.TemporaryDirectory() as folder, Registry.open(Path(folder), clock=clock) as reg:
        for index, (advance, kind, delta) in enumerate(operations):
            clock.advance(advance * SECOND)
            now = clock.now_ms()
            before = reg.revisions("ns", "doc")
            starts = [rev.valid_from for rev in before if rev.released]
            if kind == "now":
                valid_from = None
            elif kind == "future":
                valid_from = now + delta * SECOND
            elif kind == "past":
                valid_from = now - delta * SECOND
            else:
                valid_from = min(starts, default=now) - delta * SECOND
            data = f"revision {index} {kind} {delta}".encode()
            plan = reg.plan("ns", "doc", data)
            try:
                rev = reg.register(
                    plan, data, valid_from=None if valid_from is None else from_ms(valid_from)
                )
            except (HistoryConflict, InvalidValidity):
                assert reg.revisions("ns", "doc") == before  # a refused release changes nothing
                continue
            state = {
                other.seq: (other.valid_from, other.valid_to)
                for other in reg.revisions("ns", "doc")
                if other.released
            }
            snapshots.append((rev.recorded_at, state))

        final = reg.revisions("ns", "doc")
        assert [rev.seq for rev in final] == list(range(1, len(final) + 1))
        now = clock.now_ms()
        probes = {now, now + 100 * SECOND, T0}
        for at, state in snapshots:
            probes.update({at, at - 1, at + 1})
            for start, end in state.values():
                probes.update({start, start - 1})
                if end != END:
                    probes.update({end, end - 1})
        for t in sorted(probes):
            recorded = [rev.seq for rev in final if visible(rev, t, t)]
            assert recorded == _expected(snapshots, t, t), f"as of recorded time {t}"
            valid = [rev.seq for rev in final if visible(rev, now, t)]
            assert valid == _expected(snapshots, now, t), f"as of valid time {t}"
        current = reg.resolve("ns", "doc")
        assert ([] if current is None else [current.seq]) == _expected(snapshots, now, now)
        assert reg.verify_log().ok


# -- withdrawals and cancellations in the reference model (M4) ---------------------------------

Step = Literal["now", "future", "past", "withdraw", "withdraw-past", "withdraw-future", "cancel"]
LIFECYCLE = st.lists(
    st.tuples(
        st.integers(min_value=1, max_value=50),
        st.sampled_from(
            [
                "now",
                "now",
                "future",
                "future",
                "past",
                "withdraw",
                "withdraw-past",
                "withdraw-future",
                "cancel",
                "cancel",
            ]
        ),
        st.integers(min_value=1, max_value=40),
    ),
    min_size=1,
    max_size=12,
)


def _snapshot(reg: Registry) -> dict[int, tuple[int, int]]:
    return {
        rev.seq: (rev.valid_from, rev.valid_to)
        for rev in reg.revisions("ns", "doc")
        if rev.released
    }


def _lifecycle_step(reg: Registry, now: int, index: int, step: Step, delta: int) -> int:
    """Apply one step; return the recorded time at which its effect starts."""
    if step in ("now", "future", "past"):
        offset = {"now": 0, "future": 4 * delta, "past": -delta}[step] * SECOND
        data = f"revision {index} {step} {delta}".encode()
        when = None if step == "now" else from_ms(now + offset)
        return reg.register(reg.plan("ns", "doc", data), data, valid_from=when).recorded_at
    if step == "cancel":
        pending = [
            rev for rev in reg.revisions("ns", "doc") if rev.released and rev.valid_from > now
        ]
        if not pending:
            raise InvalidValidity("nothing to cancel")
        return reg.cancel("ns", "doc", pending[-1].seq).retired_at
    shift = {"withdraw": None, "withdraw-past": -delta, "withdraw-future": delta}[step]
    at = None if shift is None else from_ms(now + shift * SECOND)
    return reg.withdraw("ns", "doc", at=at).valid_to_recorded_at


@settings(max_examples=150, deadline=None)
@given(LIFECYCLE)
def test_withdrawals_and_cancellations_match_the_reference_model(
    steps: list[tuple[int, Step, int]],
) -> None:
    clock = ManualClock(T0)
    snapshots: list[Snapshot] = []
    with tempfile.TemporaryDirectory() as folder, Registry.open(Path(folder), clock=clock) as reg:
        for index, (advance, step, delta) in enumerate(steps):
            clock.advance(advance * SECOND)
            before = reg.revisions("ns", "doc")
            try:
                effective = _lifecycle_step(reg, clock.now_ms(), index, step, delta)
            except (HistoryConflict, InvalidValidity, ValueError):
                assert reg.revisions("ns", "doc") == before  # a refused step changes nothing
                continue
            snapshots.append((effective, _snapshot(reg)))

        final = reg.revisions("ns", "doc")
        now = clock.now_ms()
        probes = {now, now + 100 * SECOND, T0}
        for at, state in snapshots:
            probes.update({at, at - 1, at + 1})
            for start, end in state.values():
                probes.update({start, start - 1})
                if end != END:
                    probes.update({end, end - 1})
        for t in sorted(probes):
            recorded = [rev.seq for rev in final if visible(rev, t, t)]
            assert recorded == _expected(snapshots, t, t), f"as of recorded time {t}"
            valid = [rev.seq for rev in final if visible(rev, now, t)]
            assert valid == _expected(snapshots, now, t), f"as of valid time {t}"
        assert reg.verify_log().ok


# -- the withdrawal and cancellation rules, directly ------------------------------------------


@dataclass(frozen=True)
class Changeable(Rev):
    valid_to_reason: str | None = None


def test_withdrawal_rules_directly() -> None:
    current = Changeable(1, 10, recorded_at=10)
    before, after = plan_withdrawal([current], 150, now=100, switch_at=102)
    assert before == TimeChange(1, END, END, END, None, END)
    assert after == TimeChange(1, 150, 102, END, "withdrawn", END)
    with pytest.raises(InvalidValidity, match="after the revision took effect"):
        plan_withdrawal([current], 10, now=100, switch_at=102)
    ending_soon = Changeable(1, 10, valid_to=101, valid_to_recorded_at=90, recorded_at=10)
    with pytest.raises(HistoryConflict, match="already ends"):
        plan_withdrawal([ending_soon], 50, now=100, switch_at=102)
    rescheduled = Changeable(1, 10, valid_to=500, valid_to_recorded_at=90, recorded_at=10)
    _, again = plan_withdrawal([rescheduled], 300, now=100, switch_at=102)
    assert (again.valid_to, again.valid_to_prev) == (300, 500)
    unsettled = Changeable(1, 10, valid_to=500, valid_to_recorded_at=101, recorded_at=10)
    with pytest.raises(HistoryConflict, match="takes effect only at 101"):
        plan_withdrawal([unsettled], 300, now=100, switch_at=102)


def test_cancel_rules_directly() -> None:
    first = Changeable(1, 10, valid_to=200, valid_to_recorded_at=50, recorded_at=10)
    second = Changeable(
        2, 200, valid_to=300, valid_to_recorded_at=60, recorded_at=50, valid_to_reason="superseded"
    )
    third = Changeable(3, 300, recorded_at=60)
    changes = plan_cancel([first, second, third], 2, now=100, switch_at=102)
    assert [after for _, after in changes] == [
        TimeChange(2, 300, 60, END, "superseded", 102),
        TimeChange(1, 300, 102, 200, "superseded", END),
    ]
    alone = plan_cancel([first, third], 3, now=100, switch_at=102)
    assert [after.seq for _, after in alone] == [3]  # revision 1 ended before 300: left alone
    with pytest.raises(HistoryConflict, match="before the cancellation"):
        plan_cancel([first, second], 2, now=100, switch_at=250)
    with pytest.raises(InvalidValidity, match="not a released revision"):
        plan_cancel([first], 7, now=100, switch_at=102)
    with pytest.raises(ValueError, match="valid_to must be an integer"):
        TimeChange.from_dict({"seq": 1, "valid_to": "soon"})
