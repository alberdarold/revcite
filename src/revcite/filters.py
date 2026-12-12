# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""A small filter language over payload fields, translated by each adapter (ADR 0003).

Expressions are immutable trees of :class:`Eq`, :class:`Range`, :class:`In`, :class:`And` and
:class:`Or`. :func:`matches` evaluates one against a payload in Python; adapters translate it to
their store.
A condition on a missing field never matches, as in Qdrant.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, TypeAlias

from revcite.units import (
    CUR_FROM,
    CUR_TO,
    DOC,
    NS,
    REC_FROM,
    REC_TO,
    SEQ,
    STATE,
    VAL_FROM,
    VAL_TO,
    VAL_TO_PREV,
    VAL_TO_REC,
)

__all__ = [
    "NOTHING",
    "And",
    "Eq",
    "Expr",
    "In",
    "Or",
    "Range",
    "RevisionFilter",
    "all_of",
    "any_of",
    "document",
    "documents",
    "in_force_now",
    "matches",
    "namespace",
    "revision",
    "same_revision_as",
    "visible",
    "writing",
]


@dataclass(frozen=True, slots=True)
class Eq:
    """``field == value``."""

    field: str
    value: str | int


@dataclass(frozen=True, slots=True)
class Range:
    """Integer bounds on ``field``; unset bounds are ignored."""

    field: str
    gt: int | None = None
    gte: int | None = None
    lt: int | None = None
    lte: int | None = None


@dataclass(frozen=True, slots=True)
class In:
    """``field`` equals one of ``values``. Must not be empty."""

    field: str
    values: tuple[str | int, ...]

    def __post_init__(self) -> None:
        """Reject an empty list (stores disagree on what it means)."""
        if not self.values:
            raise ValueError("In needs at least one value")


@dataclass(frozen=True, slots=True)
class And:
    """All items match."""

    items: tuple[Expr, ...]


@dataclass(frozen=True, slots=True)
class Or:
    """At least one item matches. Must not be empty."""

    items: tuple[Expr, ...]

    def __post_init__(self) -> None:
        """Reject an empty alternative (stores disagree on what it means)."""
        if not self.items:
            raise ValueError("Or needs at least one item")


Expr: TypeAlias = Eq | Range | In | And | Or


def all_of(*items: Expr) -> And:
    """Shorthand for ``And(items)``."""
    return And(items)


def any_of(*items: Expr) -> Or:
    """Shorthand for ``Or(items)``."""
    return Or(items)


def visible(r: int, v: int) -> Expr:
    """Units visible at recorded time ``r`` and valid time ``v`` (ADR 0003).

    Current: ``visible(now, now)``. As of t in valid time: ``visible(now, t)``. As of t in recorded
    time: ``visible(t, t)``.
    """
    return all_of(
        Eq(STATE, "ready"),
        Range(REC_FROM, lte=r),
        Range(REC_TO, gt=r),
        Range(VAL_FROM, lte=v),
        any_of(
            all_of(Range(VAL_TO_REC, lte=r), Range(VAL_TO, gt=v)),
            all_of(Range(VAL_TO_REC, gt=r), Range(VAL_TO_PREV, gt=v)),
        ),
    )


def in_force_now(now: int) -> Expr:
    """Units in force at ``now``, as revcite knows it now, with two conditions (ADR 0008).

    Equal to ``visible(now, now)`` for every ``now`` from the last change of a revision on (the
    conformance suite checks it). It cannot answer as-of questions: use :func:`visible` for those.
    Units written before M6 (schema version 4) lack the two fields and never match.
    """
    return all_of(Range(CUR_FROM, lte=now), Range(CUR_TO, gt=now))


def namespace(name: str) -> Expr:
    """Units of one namespace."""
    return Eq(NS, name)


def document(doc_key: str) -> Expr:
    """Units of one document (every revision)."""
    return Eq(DOC, doc_key)


def revision(doc_key: str, seq: int) -> Expr:
    """Units of one revision, whatever their state."""
    return all_of(Eq(DOC, doc_key), Eq(SEQ, seq))


def writing(doc_key: str, seq: int) -> Expr:
    """Units of one revision that are still being written (invisible)."""
    return all_of(Eq(DOC, doc_key), Eq(SEQ, seq), Eq(STATE, "writing"))


NOTHING: Expr = Eq(DOC, "")
"""Matches no unit (document keys are never empty)."""


def documents(doc_keys: Sequence[str]) -> Expr:
    """Units of any of these documents. An empty list matches nothing."""
    keys = tuple(dict.fromkeys(doc_keys))
    if not keys:
        return NOTHING
    if len(keys) == 1:
        return Eq(DOC, keys[0])
    return In(DOC, keys)


def same_revision_as(payload: Mapping[str, object]) -> Expr:
    """Units of the same revision as a search hit, for context expansion and page lookups.

    Use it next to the host's own conditions (same page, neighbouring chunks) so that the
    neighbours of a hit never come from another revision of the same document.
    """
    doc_key = payload.get(DOC)
    seq = payload.get(SEQ)
    if not isinstance(doc_key, str) or not isinstance(seq, int) or isinstance(seq, bool):
        raise ValueError("the payload carries no revcite revision (rc_doc and rc_seq)")
    return all_of(Eq(DOC, doc_key), Eq(SEQ, seq), Eq(STATE, "ready"))


@dataclass(frozen=True, slots=True)
class RevisionFilter:
    """A ready-made filter from :meth:`revcite.Registry.filter`.

    ``expr`` is what a store evaluates; combine it with the host's own conditions by logical AND
    (for Qdrant: :func:`revcite.adapters.qdrant.combine`). The times were fixed when the filter was
    made: reuse one filter for all sub-queries of one answer so they see the same moment.
    """

    expr: Expr
    mode: Literal["current", "valid", "recorded", "revision"]
    recorded_time: int | None = None
    """Recorded time r of the visibility predicate (``None`` for a revision filter)."""
    valid_time: int | None = None
    """Valid time v of the visibility predicate (``None`` for a revision filter)."""

    def and_(self, *host: Expr) -> Expr:
        """This filter AND the host's conditions (in revcite's filter language)."""
        return all_of(self.expr, *host)


def matches(expr: Expr, payload: Mapping[str, object]) -> bool:
    """Evaluate ``expr`` against one payload."""
    if isinstance(expr, And):
        return all(matches(item, payload) for item in expr.items)
    if isinstance(expr, Or):
        return any(matches(item, payload) for item in expr.items)
    value = payload.get(expr.field)
    if isinstance(expr, Eq):
        return value is not None and not isinstance(value, bool) and value == expr.value
    if isinstance(expr, In):
        return value is not None and not isinstance(value, bool) and value in expr.values
    if not isinstance(value, int) or isinstance(value, bool):
        return False
    return (
        (expr.gt is None or value > expr.gt)
        and (expr.gte is None or value >= expr.gte)
        and (expr.lt is None or value < expr.lt)
        and (expr.lte is None or value <= expr.lte)
    )
