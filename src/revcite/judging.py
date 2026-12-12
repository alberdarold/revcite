# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""A small interface for judges of the review queue (ADR 0009).

A *judge* reads pending links (the review queue of ADR 0007) and returns a :class:`Suggestion`
for each: ``likely-revision``, ``likely-different`` or ``dont-know``, a score that orders the
queue, and a short reason. revcite ships no judge and no model; judges live in add-ons or in the
host. A judge never links: nothing here confirms or rejects a link, and :func:`rank_queue` only
reads the registry. A reviewer, or host code the host writes, decides.

The pieces:

- :func:`pair_view` builds a :class:`PairView` of one pending link from what the registry holds:
  both documents' ids, titles, document numbers and revision labels, and the link's content-free
  evidence (:func:`link_features`). It carries no document text; a host or an add-on that has the
  text adds excerpts with :meth:`PairView.with_excerpts`.
- :class:`LinkJudge` is the protocol a judge implements: a name and a batch call.
- :func:`rank_queue` judges the whole queue and orders it by score, checking that the judge
  answered every link exactly once.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal, Protocol, get_args

if TYPE_CHECKING:
    from revcite.model import Link, Revision
    from revcite.registry import Registry

__all__ = [
    "LINK_FEATURES",
    "DocSide",
    "LinkJudge",
    "PairView",
    "Suggestion",
    "Verdict",
    "link_features",
    "pair_view",
    "rank_queue",
]

Verdict = Literal["likely-revision", "likely-different", "dont-know"]
"""What a judge says about a pending link."""

_VERDICTS: frozenset[str] = frozenset(get_args(Verdict))

LINK_FEATURES: tuple[str, ...] = (
    "level",
    "rule",
    "jaccard",
    "new_in_old",
    "old_in_new",
    "text_score",
    "coverage_new",
    "coverage_old",
    "vector_score",
    "vector_calibrated",
    "source_id",
    "doc_number",
    "revision",
    "xmp",
    "same_name",
)
"""The content-free evidence of a link a judge may use: layer scores and identifier relations.

The same names as the features of a reviewer's label (:class:`revcite.LinkLabel`), so a judge
trained on labels sees the same inputs at run time."""


def link_features(link: Link) -> dict[str, object]:
    """The link's content-free evidence, one entry per name in :data:`LINK_FEATURES`.

    A feature the stored evidence lacks is ``None``.
    """
    candidate = (link.evidence or {}).get("candidate")
    source: Mapping[str, object] = candidate if isinstance(candidate, Mapping) else {}
    return {name: source.get(name) for name in LINK_FEATURES}


@dataclass(frozen=True, slots=True)
class DocSide:
    """One document of a pending link, as a judge sees it."""

    doc_id: str
    title: str | None
    doc_number: str | None
    label: str | None
    """The revision label of the document's newest released revision, if it has one."""
    excerpts: tuple[str, ...] = ()
    """Bounded passages of the document's text, added by the host or an add-on."""


@dataclass(frozen=True, slots=True)
class PairView:
    """What a judge may see of one pending link (ADR 0009)."""

    link_id: str
    namespace: str
    older: DocSide
    newer: DocSide
    features: Mapping[str, object]
    """See :func:`link_features`."""
    reasons: tuple[str, ...] = ()
    """Why detection left the file unsure (for example ``identifier-conflict``)."""

    def with_excerpts(self, older: Sequence[str] = (), newer: Sequence[str] = ()) -> PairView:
        """A copy with excerpts of both documents' text."""
        return replace(
            self,
            older=replace(self.older, excerpts=tuple(older)),
            newer=replace(self.newer, excerpts=tuple(newer)),
        )


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A judge's answer about one pending link. It changes nothing by itself."""

    link_id: str
    verdict: Verdict
    score: float
    """In [0, 1]: how likely the link joins two revisions of one document. Orders the queue."""
    reason: str
    """One or two sentences naming the evidence; may be empty."""
    judge: str
    """The judge's name and version, so a suggestion can be traced to what made it."""

    def __post_init__(self) -> None:
        if self.verdict not in _VERDICTS:
            raise ValueError(f"unknown verdict {self.verdict!r}")
        if isinstance(self.score, bool) or not math.isfinite(self.score):
            raise ValueError("score must be a finite number")
        if not 0.0 <= self.score <= 1.0:
            raise ValueError("score must be between 0 and 1")
        if not self.link_id or not self.judge:
            raise ValueError("link_id and judge must not be empty")

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict."""
        return {
            "link_id": self.link_id,
            "verdict": self.verdict,
            "score": self.score,
            "reason": self.reason,
            "judge": self.judge,
        }


class LinkJudge(Protocol):
    """A judge of pending links. Implemented outside revcite (add-ons, hosts)."""

    @property
    def name(self) -> str:
        """Name and version, copied into every :attr:`Suggestion.judge`."""
        ...

    def judge(self, views: Sequence[PairView]) -> Sequence[Suggestion]:
        """One suggestion per view, in any order. A batch lets a model use its hardware well."""
        ...


def _newest_label(revisions: Sequence[Revision]) -> str | None:
    released = [rev for rev in revisions if rev.released]
    return max(released, key=lambda rev: rev.seq).label if released else None


def pair_view(registry: Registry, link: Link) -> PairView:
    """Build the view of a pending link from what the registry holds (no document text)."""
    if link.newer is None or link.older is None:
        raise ValueError("both documents of the link must be live")

    def side(doc_id: str) -> DocSide:
        document = registry.document(link.namespace, doc_id)
        if document is None:
            raise ValueError(f"no live document {doc_id!r}")
        return DocSide(
            doc_id=doc_id,
            title=document.title,
            doc_number=document.doc_number,
            label=_newest_label(registry.revisions(link.namespace, doc_id)),
        )

    reasons = (link.evidence or {}).get("reasons")
    return PairView(
        link_id=link.link_id,
        namespace=link.namespace,
        older=side(link.older),
        newer=side(link.newer),
        features=link_features(link),
        reasons=tuple(str(r) for r in reasons) if isinstance(reasons, list | tuple) else (),
    )


def rank_queue(
    registry: Registry,
    judge: LinkJudge,
    *,
    namespace: str | None = None,
    view: Callable[[Link], PairView] | None = None,
    batch_size: int = 32,
) -> list[Suggestion]:
    """Judge every pending link and order the queue by score, highest first.

    ``view`` builds each link's view (default :func:`pair_view`; pass your own to add excerpts).
    Ties keep the queue's order (oldest first). Raises ``ValueError`` if the judge answers a link
    twice, misses one, or answers a link it was not given. Nothing in the registry changes.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    build = view if view is not None else (lambda link: pair_view(registry, link))
    links = registry.pending_links(namespace)
    order = {link.link_id: index for index, link in enumerate(links)}
    answers: dict[str, Suggestion] = {}
    for start in range(0, len(links), batch_size):
        batch = [build(link) for link in links[start : start + batch_size]]
        expected = {v.link_id for v in batch}
        for suggestion in judge.judge(batch):
            if suggestion.link_id not in expected:
                raise ValueError(f"judge answered a link it was not given: {suggestion.link_id}")
            if suggestion.link_id in answers:
                raise ValueError(f"judge answered link {suggestion.link_id} twice")
            answers[suggestion.link_id] = suggestion
        missing = expected - answers.keys()
        if missing:
            raise ValueError(f"judge gave no answer for {len(missing)} link(s)")
    return sorted(answers.values(), key=lambda s: (-s.score, order[s.link_id]))
