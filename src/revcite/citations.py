# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Pinned citations and their later check (ADR 0001, ADR 0003).

A :class:`Citation` records exactly which revision a passage came from: document, revision number,
content id, label, locator, unit hash, and when it was pinned. Store it with the answer. Later,
:meth:`revcite.Registry.check` tells whether it is still fresh, superseded (and by what), withdrawn
and so on, and whether the cited text still exists in the current revision.

The compact URI form is ``revcite:<namespace>/<doc_id>@<seq>?at=<ms>&rev=...#page=12&chunk=4``,
with every part percent-encoded, so ids containing ``/``, ``@`` or ``#`` survive the round trip.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import parse_qsl, quote, unquote, urlencode

from revcite.clock import iso
from revcite.units import Locator

__all__ = [
    "Citation",
    "CitationCheck",
    "CitationMark",
    "CitationStatus",
    "Disclosure",
    "DocRef",
    "LinkedPair",
    "PendingPair",
    "disclosure_text",
]

_SCHEME = "revcite:"


class CitationStatus(StrEnum):
    """Result of checking a citation (ADR 0003)."""

    FRESH = "fresh"
    SUPERSEDED = "superseded"
    WITHDRAWN = "withdrawn"
    PENDING = "pending"
    DRAFT = "draft"
    CANCELLED = "cancelled"
    ARCHIVED = "archived"
    PURGED = "purged"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Citation:
    """Exactly what an answer cited. Times are UTC milliseconds."""

    namespace: str
    doc_id: str
    seq: int
    rev_id: str | None
    label: str | None
    locator: Locator | None
    unit_hash: str | None
    recorded_at: int
    """When the citation was pinned."""
    doc_key: str | None = None
    """revcite's opaque document key: lets a check tell that the document was purged."""

    def __post_init__(self) -> None:
        """Check the values."""
        if isinstance(self.seq, bool) or self.seq < 1:
            raise ValueError("a citation needs a revision number (seq >= 1)")
        if isinstance(self.recorded_at, bool):
            raise ValueError("a citation needs recorded_at in milliseconds")

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict; :meth:`from_dict` reads it back."""
        return {
            "namespace": self.namespace,
            "doc_id": self.doc_id,
            "seq": self.seq,
            "rev_id": self.rev_id,
            "label": self.label,
            "locator": None if self.locator is None else self.locator.to_dict(),
            "unit_hash": self.unit_hash,
            "recorded_at": self.recorded_at,
            "doc_key": self.doc_key,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Citation:
        """Read a citation from :meth:`to_dict`'s form."""
        namespace, doc_id, seq, recorded_at = (
            data.get("namespace"),
            data.get("doc_id"),
            data.get("seq"),
            data.get("recorded_at"),
        )
        if not isinstance(namespace, str) or not isinstance(doc_id, str):
            raise ValueError("a citation needs a namespace and a doc_id")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq < 1:
            raise ValueError("a citation needs a revision number (seq >= 1)")
        if not isinstance(recorded_at, int) or isinstance(recorded_at, bool):
            raise ValueError("a citation needs recorded_at in milliseconds")
        locator = data.get("locator")
        return cls(
            namespace=namespace,
            doc_id=doc_id,
            seq=seq,
            rev_id=_optional_text(data, "rev_id"),
            label=_optional_text(data, "label"),
            locator=Locator.from_dict(locator) if isinstance(locator, Mapping) else None,
            unit_hash=_optional_text(data, "unit_hash"),
            recorded_at=recorded_at,
            doc_key=_optional_text(data, "doc_key"),
        )

    def to_uri(self) -> str:
        """Compact, percent-encoded form, for example for a footnote or a log line."""
        path = f"{quote(self.namespace, safe='')}/{quote(self.doc_id, safe='')}@{self.seq}"
        query: list[tuple[str, str]] = [("at", str(self.recorded_at))]
        for key, value in (
            ("rev", self.rev_id),
            ("label", self.label),
            ("unit", self.unit_hash),
            ("key", self.doc_key),
        ):
            if value is not None:
                query.append((key, value))
        uri = f"{_SCHEME}{path}?{urlencode(query, quote_via=quote)}"
        if self.locator is not None:
            parts: list[tuple[str, str]] = []
            loc = self.locator
            for name in ("page", "page_end", "chunk"):
                value = getattr(loc, name)
                if value is not None:
                    parts.append((name, str(value)))
            if loc.sheet is not None:
                parts.append(("sheet", loc.sheet))
            if loc.crop is not None:
                parts.append(("crop", ",".join(repr(round(x, 4)) for x in loc.crop)))
            if loc.rows is not None:
                parts.append(("rows", f"{loc.rows[0]}-{loc.rows[1]}"))
            uri += "#" + urlencode(parts, quote_via=quote)
        return uri

    @classmethod
    def from_uri(cls, uri: str) -> Citation:
        """Inverse of :meth:`to_uri`."""
        if not uri.startswith(_SCHEME):
            raise ValueError("not a revcite citation URI")
        rest, has_locator, fragment = uri[len(_SCHEME) :].partition("#")
        path, _, query_text = rest.partition("?")
        head, sep, seq_text = path.rpartition("@")
        namespace_part, slash, doc_part = head.partition("/")
        if not sep or not slash or not _digits(seq_text):
            raise ValueError("malformed revcite citation URI")
        query = dict(parse_qsl(query_text, keep_blank_values=True))
        at = query.get("at", "")
        if not _digits(at.removeprefix("-")):
            raise ValueError("the citation URI needs at=<milliseconds>")
        locator: Locator | None = None
        if has_locator:
            fields = dict(parse_qsl(fragment, keep_blank_values=True))
            data: dict[str, object] = {}
            for name in ("page", "page_end", "chunk"):
                if name in fields:
                    data[name] = int(fields[name])
            if "sheet" in fields:
                data["sheet"] = fields["sheet"]
            if "crop" in fields:
                data["crop"] = [float(x) for x in fields["crop"].split(",")]
            if "rows" in fields:
                first, _, last = fields["rows"].partition("-")
                data["rows"] = [int(first), int(last)]
            locator = Locator.from_dict(data)
        return cls(
            namespace=unquote(namespace_part),
            doc_id=unquote(doc_part),
            seq=int(seq_text),
            rev_id=query.get("rev"),
            label=query.get("label"),
            locator=locator,
            unit_hash=query.get("unit"),
            recorded_at=int(at),
            doc_key=query.get("key"),
        )


@dataclass(frozen=True, slots=True)
class CitationCheck:
    """The result of :meth:`revcite.Registry.check` for one citation."""

    citation: Citation
    status: CitationStatus
    checked_at: int
    current_seq: int | None = None
    """The revision in force now, if any (for example the one that superseded the citation)."""
    current_label: str | None = None
    text_still_present: bool | None = None
    """Whether the cited unit's content exists unchanged in the current revision (``None`` when
    unknown: no unit hash in the citation, or no unit records for the current revision)."""
    was_current_when_cited: bool | None = None
    """Whether the cited revision was in force when the citation was pinned (catches citations made
    from a stale index)."""
    reason: str | None = None
    current_doc_id: str | None = None
    """The document holding the revision in force, when a link continued the cited document in
    another one (ADR 0007); ``None`` when it is the cited document itself."""

    @property
    def ok(self) -> bool:
        """True when the citation is fresh."""
        return self.status == CitationStatus.FRESH

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict."""
        return {
            "citation": self.citation.to_dict(),
            "status": self.status.value,
            "checked_at": iso(self.checked_at),
            "current_seq": self.current_seq,
            "current_label": self.current_label,
            "text_still_present": self.text_still_present,
            "was_current_when_cited": self.was_current_when_cited,
            "reason": self.reason,
            "current_doc_id": self.current_doc_id,
        }


@dataclass(frozen=True, slots=True)
class DocRef:
    """A document and its revision in force, for display."""

    namespace: str
    doc_id: str
    seq: int
    label: str | None

    def display(self) -> str:
        """``doc_id (label)``, with ``revision n`` when there is no label."""
        return f"{self.doc_id} ({self.label or f'revision {self.seq}'})"


@dataclass(frozen=True, slots=True)
class PendingPair:
    """The other document of a pending link (ADR 0007)."""

    link_id: str
    other: DocRef
    other_is_newer: bool
    """Whether the other document is the newer one of the pair."""
    since: int
    """When the link was created."""


@dataclass(frozen=True, slots=True)
class LinkedPair:
    """The other document of an automatic link: one document was marked as the newer version of
    the other without a person (ADR 0010)."""

    link_id: str
    other: DocRef
    """The newer document's revision in force, or the older document's revision that ended."""
    other_is_newer: bool
    decided_by: str | None
    """The decider, or ``None`` when revcite's own detector made the link."""
    since: int
    """When the link took effect."""


@dataclass(frozen=True, slots=True)
class CitationMark:
    """A citation whose document has one or more pending links."""

    citation: Citation
    pairs: tuple[PendingPair, ...]


@dataclass(frozen=True, slots=True)
class Disclosure:
    """What :meth:`revcite.Registry.disclose` found in a set of citations."""

    marks: tuple[CitationMark, ...]
    automatic: tuple[tuple[Citation, tuple[LinkedPair, ...]], ...] = ()
    """Citations whose document was linked to another one without a person. Not a warning: it
    does not set :attr:`flagged` and is not part of :meth:`text`. The host decides whether to
    show it (:meth:`automatic_text`)."""

    @property
    def flagged(self) -> bool:
        """True when some citation belongs to a pending pair."""
        return bool(self.marks)

    def text(self) -> str | None:
        """A sentence for the answer, or ``None`` when nothing is pending."""
        return disclosure_text(self)

    def automatic_text(self) -> str | None:
        """One sentence per automatic link, or ``None``. Only for hosts that want to show it.

        For example: "SPEC-104_new (Rev.C) was marked automatically as the newer version of
        SPEC-104 (Rev.B)."
        """
        sentences: dict[str, str] = {}
        for citation, pairs in self.automatic:
            cited = DocRef(citation.namespace, citation.doc_id, citation.seq, citation.label)
            for pair in pairs:
                older, newer = (cited, pair.other) if pair.other_is_newer else (pair.other, cited)
                sentences.setdefault(
                    pair.link_id,
                    f"{newer.display()} was marked automatically as the newer version of "
                    f"{older.display()}.",
                )
        return " ".join(sentences.values()) or None


def disclosure_text(disclosure: Disclosure) -> str | None:
    """One sentence per pending pair, naming both documents and their revisions.

    For example: "This answer may involve two versions of one document: SPEC-104 (Rev.B) and
    SPEC-104_new (Rev.C). They are not yet confirmed as one document; check which one is in force."
    """
    seen: set[str] = set()
    sentences: list[str] = []
    for mark in disclosure.marks:
        cited = DocRef(
            mark.citation.namespace, mark.citation.doc_id, mark.citation.seq, mark.citation.label
        )
        for pair in mark.pairs:
            if pair.link_id in seen:
                continue
            seen.add(pair.link_id)
            older, newer = (cited, pair.other) if pair.other_is_newer else (pair.other, cited)
            sentences.append(
                f"This answer may involve two versions of one document: {older.display()} and "
                f"{newer.display()}. They are not yet confirmed as one document; check which one "
                "is in force."
            )
    return " ".join(sentences) or None


def _digits(text: str) -> bool:
    return text.isascii() and text.isdigit()


def _optional_text(data: Mapping[str, object], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"citation field {key} must be text")
    return value
