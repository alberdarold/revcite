# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Decisions about pending links made without a person (ADR 0010).

revcite contains no model and asks none. A *decider* outside revcite (a model, a rule, another
package) looks at a pending link and answers ``revision``, ``different`` or ``unsure``; the host
hands the answer over as a :class:`LinkDecision`. :meth:`revcite.Registry.record_decision` keeps
it and changes nothing; :meth:`revcite.Registry.apply_decision` acts on it.

revcite has the last word on facts. :func:`blockers` names what forbids a link whatever the
decider says: above all, an older revision that arrives late never replaces the current one.
:func:`doubts` names what should send a pair to a stronger decider; it forbids nothing.

Judging takes time and the documents may change meanwhile, so a decision carries its
:class:`LinkBasis`: the revisions that were judged. Take it with :func:`link_basis` *before*
judging; a decision whose basis no longer holds is refused.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from revcite.model import Link, Revision
    from revcite.registry import Registry

__all__ = [
    "Answer",
    "LinkBasis",
    "LinkDecision",
    "LinkDecisionRecord",
    "blockers",
    "doubts",
    "link_basis",
]

_DECIDER = re.compile(r"[!-~]{1,200}")
_REASON = re.compile(r"(?:[a-z][a-z0-9-]{0,39})?")


class Answer(StrEnum):
    """What a decider says about a pending link."""

    REVISION = "revision"
    """The newer document is a later revision of the older one."""
    DIFFERENT = "different"
    """Two different documents, both valid."""
    UNSURE = "unsure"


@dataclass(frozen=True, slots=True)
class LinkBasis:
    """The revisions in force when a pair was judged. Revision numbers are never reused, so they
    say exactly which contents were compared."""

    newer_seq: int
    older_seq: int


@dataclass(frozen=True, slots=True)
class LinkDecision:
    """A decider's answer about one pending link. It holds no document text."""

    link_id: str
    verdict: Answer
    decider: str
    """Name and version of what decided, for example ``chain/1:gemma-4-e4b@p2``: 1 to 200 ASCII
    characters without spaces."""
    basis: LinkBasis
    """The revisions that were judged, see :func:`link_basis`."""
    confidence: float | None = None
    """In [0, 1], or ``None`` when the decider cannot tell."""
    reason: str = ""
    """A short code (lowercase letters, digits, hyphens), never free text: it goes into the log."""
    egress: bool = False
    """Whether document text left the machine for this decision."""

    def __post_init__(self) -> None:
        """Check the values."""
        object.__setattr__(self, "verdict", Answer(self.verdict))
        if not self.link_id:
            raise ValueError("link_id must not be empty")
        if not _DECIDER.fullmatch(self.decider):
            raise ValueError("decider must be 1 to 200 ASCII characters without spaces")
        if not _REASON.fullmatch(self.reason):
            raise ValueError("reason must be a short code such as 'same-scope', not free text")
        c = self.confidence
        if c is not None and (isinstance(c, bool) or not math.isfinite(c) or not 0 <= c <= 1):
            raise ValueError("confidence must be a number between 0 and 1, or None")

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict, also the form kept in the log."""
        return {
            "link_id": self.link_id,
            "verdict": self.verdict.value,
            "decider": self.decider,
            "newer_seq": self.basis.newer_seq,
            "older_seq": self.basis.older_seq,
            "confidence": None if self.confidence is None else float(self.confidence),
            "reason": self.reason,
            "egress": self.egress,
        }


@dataclass(frozen=True, slots=True)
class LinkDecisionRecord:
    """A stored decision: :meth:`revcite.Registry.link_decisions`."""

    decision_id: str
    decision: LinkDecision
    decided_at: int
    actor: str | None
    """Who ran the decider, as the host names it."""
    applied: bool
    """Whether it took effect. It stays true when somebody reverses the decision later; the
    link's state tells what holds now."""

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict."""
        return {
            "decision_id": self.decision_id,
            "decided_at": self.decided_at,
            "actor": self.actor,
            "applied": self.applied,
            **self.decision.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class LinkFacts:
    """What the registry knows about a pair right now. Internal.

    The evidence stored with the link describes the two files as they were when the link was
    made. Either document may have got another revision since, so the codes are read again from
    the revisions in force.
    """

    newer: Revision | None
    """The newer document's revision in force now and at the switch time."""
    older: Revision | None
    codes: str
    """The newer document's revision code against the older's: ``newer``, ``same``, ``older``,
    ``incomparable`` or ``absent``."""
    labels: str
    """The same for the revision labels the host gave."""
    numbers: str
    """Document numbers: ``agree``, ``conflict`` or ``absent``."""
    order_known: bool
    """Whether the link's evidence says which file came first."""
    rival: bool = False
    """Another document is, or was judged to be, continued by the newer one."""

    @property
    def basis(self) -> LinkBasis | None:
        """The revisions in force, if both documents have one."""
        if self.newer is None or self.older is None:
            return None
        return LinkBasis(self.newer.seq, self.older.seq)


def find_blockers(facts: LinkFacts) -> tuple[str, ...]:
    """See :func:`blockers`."""
    if facts.newer is None or facts.older is None:
        return ("not-in-force",)
    if facts.codes == "older" or (facts.codes != "newer" and facts.labels == "older"):
        return ("older-code",)
    if facts.codes == "same":
        return ("same-code",)
    arrived_in_order = facts.order_known and facts.newer.created_at >= facts.older.created_at
    if not arrived_in_order and facts.codes != "newer":
        return ("order-unknown",)
    return ()


def find_doubts(facts: LinkFacts) -> tuple[str, ...]:
    """See :func:`doubts`."""
    found = []
    if facts.numbers == "conflict":
        found.append("number-conflict")
    if facts.codes == "incomparable":
        found.append("codes-not-comparable")
    if facts.rival and facts.older is not None:
        found.append("two-targets")
    return tuple(found)


def link_basis(registry: Registry, link: Link) -> LinkBasis | None:
    """The revisions of both documents in force now, or ``None`` if one has none.

    Take it before judging the pair and put it into the :class:`LinkDecision`.
    """
    return registry._facts_of(link).basis


def blockers(registry: Registry, link: Link) -> tuple[str, ...]:
    """Why revcite would refuse to link this pair now, whatever a decider says. Empty: it may.

    - ``not-in-force``: one of the documents has no revision in force, or is about to lose it;
    - ``older-code``: the newer document's revision code is the older one (an old revision that
      arrived late), or the codes do not settle it and the revision labels say so;
    - ``same-code``: both carry the same revision code;
    - ``order-unknown``: the codes do not say which is newer, and the arrival order does not
      either: both files came in one batch without an order, the older document got its present
      revision after the newer one did, or the link was made before revcite recorded the order.
    """
    return find_blockers(registry._facts_of(link))


def doubts(registry: Registry, link: Link) -> tuple[str, ...]:
    """Why a ``revision`` answer about this pair deserves a stronger decider. Nothing is refused.

    - ``number-conflict``: the document numbers differ;
    - ``codes-not-comparable``: both have a revision code, of different kinds;
    - ``two-targets``: the newer document already continues another document, or the latest
      recorded decision says it does, and this link's older document is in force too. Record the
      decisions about all candidates of a file before asking.
    """
    return find_doubts(registry._facts_of(link))
