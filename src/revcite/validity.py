# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Bitemporal visibility and the release rules of ADR 0003.

A revision is *visible at recorded time r and valid time v* when it is ready, revcite had
released it by ``r`` (and not retired it), it had started by ``v``, and it had not yet ended at
``v`` according to what revcite knew at ``r``. The three retrieval modes use this one predicate:

==================  =====  =====
mode                r      v
==================  =====  =====
current             now    now
as of t (valid)     now    t
as of t (recorded)  t      t
==================  =====  =====

The "frozen past" rule keeps the predicate exact with one interval per revision: a validity
boundary that has already passed is never changed, and ``valid_from`` never changes after release.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from revcite.clock import END, MIN_TIME
from revcite.errors import HistoryConflict, InvalidValidity

__all__ = [
    "Changeable",
    "ReleaseChange",
    "Released",
    "TimeChange",
    "Timeline",
    "check_settled",
    "current_window",
    "end_as_known",
    "is_released",
    "plan_cancel",
    "plan_release",
    "plan_withdrawal",
    "visible",
]


class Timeline(Protocol):
    """The fields of a revision that decide its visibility."""

    @property
    def state(self) -> str: ...
    @property
    def recorded_at(self) -> int: ...
    @property
    def retired_at(self) -> int: ...
    @property
    def valid_from(self) -> int: ...
    @property
    def valid_to(self) -> int: ...
    @property
    def valid_to_recorded_at(self) -> int: ...
    @property
    def valid_to_prev(self) -> int: ...


class Released(Timeline, Protocol):
    """A timeline with its revision number."""

    @property
    def seq(self) -> int: ...


class Changeable(Released, Protocol):
    """A released timeline whose end can be changed by a withdrawal or a cancellation."""

    @property
    def valid_to_reason(self) -> str | None: ...


@dataclass(frozen=True, slots=True)
class TimeChange:
    """The values of the fields that a withdrawal or a cancellation changes on one revision.

    An operation stores two of these per revision: the values before and after. The stores get the
    same values as payload fields (``rc_val_to``, ``rc_val_to_rec``, ``rc_val_to_prev``,
    ``rc_rec_to``), so applying or undoing an operation is a plain, repeatable write.
    """

    seq: int
    valid_to: int
    valid_to_recorded_at: int
    valid_to_prev: int
    valid_to_reason: str | None
    retired_at: int

    @classmethod
    def of(cls, rev: Changeable) -> TimeChange:
        """The revision's current values."""
        return cls(
            rev.seq,
            rev.valid_to,
            rev.valid_to_recorded_at,
            rev.valid_to_prev,
            rev.valid_to_reason,
            rev.retired_at,
        )

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict (also used in events)."""
        return {
            "seq": self.seq,
            "valid_to": self.valid_to,
            "valid_to_recorded_at": self.valid_to_recorded_at,
            "valid_to_prev": self.valid_to_prev,
            "valid_to_reason": self.valid_to_reason,
            "retired_at": self.retired_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> TimeChange:
        """Inverse of :meth:`to_dict`."""
        reason = data.get("valid_to_reason")
        return cls(
            seq=_int(data, "seq"),
            valid_to=_int(data, "valid_to"),
            valid_to_recorded_at=_int(data, "valid_to_recorded_at"),
            valid_to_prev=_int(data, "valid_to_prev"),
            valid_to_reason=reason if isinstance(reason, str) else None,
            retired_at=_int(data, "retired_at"),
        )


def end_as_known(rev: Timeline, r: int) -> int:
    """End of validity as revcite knew it at recorded time ``r``."""
    return rev.valid_to if rev.valid_to_recorded_at <= r else rev.valid_to_prev


def current_window(
    recorded_at: int,
    retired_at: int,
    valid_from: int,
    valid_to: int,
    valid_to_recorded_at: int,
    valid_to_prev: int,
) -> tuple[int, int]:
    """The interval ``[start, end)`` of times ``t`` at which ``visible(t, t)`` holds, from the
    revision's last change on (the payload fields ``rc_cur_from`` and ``rc_cur_to``, ADR 0008).

    Under the frozen-past rule the previous end was still in the future when it was replaced
    (``valid_to_prev > valid_to_recorded_at``), so the revision is visible until
    ``max(valid_to, valid_to_recorded_at)``. After a link was undone the previous end lies before
    the change (``valid_to_prev <= valid_to_recorded_at``, ADR 0007): the revision was hidden for a
    while and is visible again from ``valid_to_recorded_at``. An empty interval is ``(END, END)``.
    """
    low = MIN_TIME
    if valid_to_recorded_at == END:
        high = valid_to
    elif valid_to_prev > valid_to_recorded_at:
        high = max(valid_to, valid_to_recorded_at)
    else:
        low, high = valid_to_recorded_at, valid_to
    start = max(recorded_at, valid_from, low)
    end = min(retired_at, high)
    return (start, end) if start < end else (END, END)


def visible(rev: Timeline, r: int, v: int) -> bool:
    """The visibility predicate of ADR 0003 (same logic as the vector-store filters)."""
    return (
        rev.state == "ready"
        and rev.recorded_at <= r < rev.retired_at
        and rev.valid_from <= v < end_as_known(rev, r)
    )


def is_released(rev: Timeline) -> bool:
    """Released, ready and not retired (cancelled or purged)."""
    return rev.state == "ready" and rev.recorded_at != END and rev.retired_at == END


@dataclass(frozen=True, slots=True)
class ReleaseChange:
    """What a release at ``valid_from`` does to the validity periods of one document."""

    valid_from: int
    valid_to: int
    """End of the new revision: the start of the next later revision, or ``END``."""
    predecessor: int | None
    """Revision number whose ``valid_to`` becomes ``valid_from``, if one is in force then."""
    predecessor_old_valid_to: int | None


def plan_release(released: Sequence[Released], valid_from: int, now: int) -> ReleaseChange:
    """Compute the validity change for a new release, or raise if the rules forbid it.

    ``released`` are the document's released revisions. ``now`` is the recorded time of the
    release. Raises :class:`InvalidValidity` when another revision starts at the same instant,
    and :class:`HistoryConflict` when the release would move a boundary that has passed.
    """
    if not MIN_TIME <= valid_from < END:
        raise InvalidValidity(f"valid_from out of range: {valid_from}")
    if any(rev.valid_from == valid_from for rev in released):
        raise InvalidValidity("another revision of this document takes effect at the same instant")
    earlier = [rev for rev in released if rev.valid_from < valid_from]
    later = [rev for rev in released if rev.valid_from > valid_from]
    next_start = min((rev.valid_from for rev in later), default=END)
    if not earlier:
        # First release, or a backfill older than every existing revision: nothing else changes.
        return ReleaseChange(valid_from, next_start, None, None)
    predecessor = max(earlier, key=lambda rev: rev.valid_from)
    predecessor_end = end_as_known(predecessor, now)
    if predecessor_end <= valid_from:
        # The predecessor had already ended (for example, withdrawn): leave it alone.
        return ReleaseChange(valid_from, next_start, None, None)
    if predecessor_end != END and predecessor_end <= now:
        raise HistoryConflict(
            f"revision {predecessor.seq} ended at a time that has already passed; inserting a "
            "revision before it would rewrite history (ADR 0003, frozen past)"
        )
    return ReleaseChange(
        valid_from=valid_from,
        valid_to=min(predecessor_end, next_start),
        predecessor=predecessor.seq,
        predecessor_old_valid_to=predecessor_end,
    )


def _int(data: Mapping[str, object], key: str) -> int:
    value = data.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{key} must be an integer")
    return value


def _check_settled(revisions: Sequence[Changeable], now: int) -> None:
    """Refuse while an earlier change of the document has not taken effect yet."""
    for rev in revisions:
        pending = [
            when
            for when in (rev.recorded_at, rev.valid_to_recorded_at, rev.retired_at)
            if when != END and when > now
        ]
        if rev.state == "ready" and pending:
            raise HistoryConflict(
                f"a change of revision {rev.seq} takes effect only at {min(pending)}; "
                "try again after that time"
            )


check_settled = _check_settled
"""Public name of :func:`_check_settled` (used by ``undo_link``)."""


def plan_withdrawal(
    revisions: Sequence[Changeable],
    at: int,
    now: int,
    switch_at: int,
    *,
    reason: str = "withdrawn",
) -> tuple[TimeChange, TimeChange]:
    """Compute the withdrawal of a document from valid time ``at`` (ADR 0003, frozen past).

    The revision in force at ``at`` ends there, with ``reason`` (``withdrawn``, or ``superseded``
    when a confirmed link continues the document in another one, ADR 0007); the stores switch at
    ``switch_at``. Returns the values before and after. Raises :class:`InvalidValidity` when no
    revision is in force at ``at`` or the period would become empty, and
    :class:`HistoryConflict` when a later revision is scheduled (cancel it first) or the end
    that would change has passed.
    """
    _check_settled(revisions, now)
    released = [rev for rev in revisions if is_released(rev)]
    later = sorted((rev for rev in released if rev.valid_from > at), key=lambda rev: rev.valid_from)
    if later and later[0].valid_from <= now:
        raise HistoryConflict(
            f"revision {later[0].seq} took effect after the withdrawal date; a withdrawal cannot "
            "rewrite that (ADR 0003, frozen past)"
        )
    if later:
        raise HistoryConflict(
            f"revision {later[0].seq} is scheduled after the withdrawal date; cancel it first "
            "(or pass cancel_scheduled=True)"
        )
    current = [rev for rev in released if rev.valid_from <= at < end_as_known(rev, now)]
    if not current:
        raise InvalidValidity("no revision is in force at the withdrawal date")
    (rev,) = current
    old_end = end_as_known(rev, now)
    if old_end != END and old_end <= switch_at:
        raise HistoryConflict(
            f"revision {rev.seq} already ends at a time that has passed (or passes before the "
            "switch); its end cannot change (ADR 0003, frozen past)"
        )
    if at <= rev.valid_from:
        raise InvalidValidity("the withdrawal date must be after the revision took effect")
    after = TimeChange(rev.seq, at, switch_at, old_end, reason, rev.retired_at)
    return TimeChange.of(rev), after


def plan_cancel(
    revisions: Sequence[Changeable], seq: int, now: int, switch_at: int
) -> list[tuple[TimeChange, TimeChange]]:
    """Compute the cancellation of a released revision that is not yet in force (ADR 0003).

    Returns ``(before, after)`` pairs in the order the stores must be written: first the cancelled
    revision is retired at ``switch_at``, then its predecessor's end goes back to the cancelled
    revision's end. Written in that order, a late write can hide both revisions for a moment,
    never show both.
    """
    _check_settled(revisions, now)
    target = next((rev for rev in revisions if rev.seq == seq), None)
    if target is None or not is_released(target):
        raise InvalidValidity(f"revision {seq} is not a released revision that can be cancelled")
    if target.valid_from <= switch_at:
        raise HistoryConflict(
            f"revision {seq} takes effect at {target.valid_from}, before the cancellation could "
            "take effect; withdraw the document or release a new revision instead"
        )
    retire = TimeChange.of(target)
    changes = [
        (
            retire,
            TimeChange(
                seq,
                retire.valid_to,
                retire.valid_to_recorded_at,
                retire.valid_to_prev,
                retire.valid_to_reason,
                switch_at,
            ),
        )
    ]
    earlier = [rev for rev in revisions if is_released(rev) and rev.valid_from < target.valid_from]
    if earlier:
        predecessor = max(earlier, key=lambda rev: rev.valid_from)
        if end_as_known(predecessor, now) == target.valid_from:
            target_end = end_as_known(target, now)
            changes.append(
                (
                    TimeChange.of(predecessor),
                    TimeChange(
                        predecessor.seq,
                        target_end,
                        switch_at,
                        target.valid_from,
                        target.valid_to_reason if target_end != END else None,
                        predecessor.retired_at,
                    ),
                )
            )
    return changes
