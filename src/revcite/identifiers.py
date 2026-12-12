# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Identifiers inside a document: document number and revision code (layer L2 of ADR 0007).

The host may pass identifiers it knows, for example from a document-management system::

    reg.plan(ns, doc_id, data, identifiers={"doc_number": "PMP-SPC-0042", "rev": "C"})

or extract them from the header text of the first page with :func:`extract_identifiers`, a
deliberately conservative extractor: it only reads labelled fields ("Document No.: ...",
"Revision: ...") and two unlabelled forms that are hard to confuse with anything else. When in
doubt it returns nothing, because a wrong identifier is worse than none (ADR 0007).

Each pattern and its false-positive risk:

====================  ==========================================  ==============================
pattern               example                                     false-positive risk
====================  ==========================================  ==============================
labelled number       ``Document No.: PMP-SPC-0042``              low: needs the label at the
                      ``Doc. No. 104-778``, ``Documento n. X``    start of a line or after "|"
labelled revision     ``Revision: C``, ``Rev.: 2``, ``Issue: 3``  low: label at line start, or on
                                                                  the number's line
number + "Rev"        ``PMP-SPC-0042 Rev C`` (line start)         medium: a cited standard
                                                                  written as "<code> Rev <x>" at
                                                                  the start of a header line
ECSS number           ``ECSS-Q-ST-70-60C`` (issue letter C)       low inside a header; a header
                                                                  that cites another ECSS
                                                                  standard would be misread
====================  ==========================================  ==============================

Names a host may pass: ``doc_number``, ``rev``, ``xmp_original_id`` (XMP
``xmpMM:OriginalDocumentID``) and ``xmp_derived_from`` (XMP ``xmpMM:DerivedFrom``). XMP values are
supporting evidence only: many tools rewrite them, and documents made from one template can share
them.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping

__all__ = [
    "KNOWN",
    "compare_revisions",
    "extract_identifiers",
    "normalise_identifiers",
    "normalise_number",
    "normalise_revision",
    "revision_key",
]

KNOWN = ("doc_number", "rev", "xmp_original_id", "xmp_derived_from")
"""Identifier names revcite understands."""
MAX_IDENTIFIER_CHARS = 128
HEADER_LINES = 12
"""How many non-empty lines at the top of the text :func:`extract_identifiers` reads."""

_NUMBER = r"[A-Z0-9](?:[A-Z0-9]|[-_./](?=[A-Z0-9])){3,47}"
"""A document number: 4 to 48 letters, digits and single separators, starting with a letter or
digit."""
_REV = r"(?:[A-Z]{1,2}|\d{1,3}(?:\.\d{1,3})?)"
_LABELLED_NUMBER = re.compile(
    rf"(?:^|\|)\s*(?:document|doc|documento)\s*\.?\s*(?:no|nr|number|numero|n|n°|#|id)\s*\.?"
    rf"\s*[:#]?\s*(?P<num>{_NUMBER})(?![A-Za-z0-9])",
    re.IGNORECASE | re.MULTILINE,
)
_REV_LABEL = r"(?:revisione|revision|rev|issue|iss|edizione|edition|ed)"
_LABELLED_REV = re.compile(
    rf"(?:^|\||\s/\s|\s{{2,}})\s*{_REV_LABEL}\s*\.?\s*[:#]?\s*(?P<rev>{_REV})(?![A-Za-z0-9.])",
    re.IGNORECASE | re.MULTILINE,
)
_ISSUE_REV = re.compile(
    r"(?:issue|iss|edizione|edition|ed)\s*\.?\s*[:#]?\s*(?P<issue>\d{1,3}|[A-Z])\s*[,/]?\s*"
    r"(?:revisione|revision|rev)\s*\.?\s*[:#]?\s*(?P<rev>\d{1,3}|[A-Z]{1,2})(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_NUMBER_REV = re.compile(
    rf"^\s*(?P<num>[A-Z][A-Z0-9]{{1,7}}(?:-[A-Z0-9]{{2,10}}){{1,5}})\s+(?:rev|issue)\s*\.?\s*"
    rf"(?P<rev>{_REV})(?![A-Za-z0-9.])",
    re.IGNORECASE | re.MULTILINE,
)
_ECSS = re.compile(
    r"(?<![A-Za-z0-9])(ECSS-[A-Z]-(?:ST|HB|TM|AS)-\d{2}(?:-\d{2,3})*)([A-Z])?(?![A-Za-z0-9])"
)
_SEPARATORS = re.compile("[\\s_\u2010-\u2015/]+")


def normalise_number(value: str) -> str:
    """A document number for comparison: Unicode NFKC, upper case, separators unified to "-"."""
    text = unicodedata.normalize("NFKC", value).strip().upper()
    text = _SEPARATORS.sub("-", text)
    return re.sub(r"-{2,}", "-", text).strip("-.")


def normalise_revision(value: str) -> str:
    """A revision code for comparison: ``"Rev. b"`` -> ``"B"``, ``"Issue 2 Rev 1"`` -> ``"2.1"``."""
    text = unicodedata.normalize("NFKC", value).strip()
    combined = _ISSUE_REV.search(text)
    if combined is not None:
        return f"{combined.group('issue').upper()}.{combined.group('rev').upper()}"
    text = re.sub(rf"^{_REV_LABEL}\s*\.?\s*[:#]?\s*", "", text, flags=re.IGNORECASE)
    return text.strip().upper()


def revision_key(code: str | None) -> tuple[int, ...] | None:
    """An ordering key for a normalised revision code, or ``None`` if it has no known shape.

    Letters count A=1 ... Z=26, AA=27; numbers count as numbers; ``2.1`` (issue 2, revision 1) is
    ``(2, 1)``. Two codes can be compared only when their keys have the same shape (length and
    kind of each part), see :func:`compare_revisions`.
    """
    if not code:
        return None
    parts = code.split(".")
    key: list[int] = []
    for part in parts:
        if part.isdigit():
            key.append(int(part))
        elif part.isalpha() and part.isascii() and len(part) <= 2:
            value = 0
            for letter in part:
                value = value * 26 + (ord(letter) - ord("A") + 1)
            key.append(value)
        else:
            return None
    return tuple(key)


def compare_revisions(first: str | None, second: str | None) -> int | None:
    """-1, 0 or 1 when the two codes can be ordered (same shape), else ``None``."""
    a, b = revision_key(first), revision_key(second)
    if a is None or b is None or not _same_shape(first or "", second or ""):
        return None
    return (a > b) - (a < b)


def _same_shape(first: str, second: str) -> bool:
    left, right = first.split("."), second.split(".")
    return len(left) == len(right) and all(
        x.isdigit() == y.isdigit() for x, y in zip(left, right, strict=True)
    )


def normalise_identifiers(identifiers: Mapping[str, str] | None) -> dict[str, str]:
    """Check names and normalise values; empty values are dropped."""
    if not identifiers:
        return {}
    out: dict[str, str] = {}
    for name, value in identifiers.items():
        if name not in KNOWN:
            raise ValueError(f"unknown identifier {name!r}; known: {', '.join(KNOWN)}")
        if not isinstance(value, str):
            raise ValueError(f"identifier {name} must be text")
        if len(value) > MAX_IDENTIFIER_CHARS:
            raise ValueError(f"identifier {name} is longer than {MAX_IDENTIFIER_CHARS} characters")
        if name == "doc_number":
            normal = normalise_number(value)
        elif name == "rev":
            normal = normalise_revision(value)
        else:
            normal = unicodedata.normalize("NFKC", value).strip()
        if normal:
            out[name] = normal
    ecss = _ECSS.fullmatch(out.get("doc_number", ""))
    if ecss is not None and ecss.group(2) is not None:
        out["doc_number"] = ecss.group(1)
        out.setdefault("rev", ecss.group(2))
    return out


def extract_identifiers(text: str) -> dict[str, str]:
    """Read the document number and revision code from the top of ``text`` (conservative).

    Only the first :data:`HEADER_LINES` non-empty lines are read. Returns normalised values, or
    an empty dict when nothing is found with confidence.
    """
    lines = [line for line in text.splitlines() if line.strip()][:HEADER_LINES]
    header = "\n".join(lines)
    found: dict[str, str] = {}
    number = _LABELLED_NUMBER.search(header)
    if number is not None and re.search(r"\d", number.group("num")):
        found["doc_number"] = number.group("num")
        line_start = header.rfind("\n", 0, number.start("num")) + 1
        line_end = header.find("\n", number.end("num"))
        line_end = len(header) if line_end == -1 else line_end
        rev = _ISSUE_REV.search(header[line_start:line_end]) or _LABELLED_REV.search(
            header[number.end("num") : line_end]
        )
        if rev is not None:
            found["rev"] = _rev_text(rev)
    if "doc_number" not in found:
        paired = _NUMBER_REV.search(header)
        if paired is not None and re.search(r"\d", paired.group("num")):
            found["doc_number"] = paired.group("num")
            found["rev"] = paired.group("rev")
    if "doc_number" not in found:
        ecss = _ECSS.search(header)
        if ecss is not None:
            found["doc_number"] = ecss.group(1) + (ecss.group(2) or "")
    if "doc_number" in found and "rev" not in found:
        rev = _ISSUE_REV.search(header) or _LABELLED_REV.search(header)
        if rev is not None:
            found["rev"] = _rev_text(rev)
    return normalise_identifiers(found)


def _rev_text(match: re.Match[str]) -> str:
    groups = match.groupdict()
    if groups.get("issue"):
        return f"{groups['issue']}.{groups['rev']}"
    return str(groups["rev"])
