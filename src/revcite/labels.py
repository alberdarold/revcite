# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Revision labels in file names (M4): read them, display them, suggest matches.

Engineering documents carry their revision in the file name, in many styles::

    ECSS-Q-ST-70-60C-Rev.1(30April2025).pdf   ->  issue C, revision 1, 30 April 2025
    SPEC-104 Issue 2 Rev 1.pdf                ->  issue 2, revision 1
    Pump manual Rev.B.pdf                     ->  revision B
    report_v1.2_2025-04-30.docx               ->  version 1.2, 30 April 2025

:func:`parse_label` splits such a name into the part that names the document (``stem``, and a
normalised ``base`` for comparison) and the parts that name the revision. revcite uses it to
*suggest* that a new file is another revision of a known document and to show the label; it never
links documents by itself, because a name can lie.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

__all__ = ["LabelInfo", "parse_label"]

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("january", "jan", "gennaio", "gen"),
            ("february", "feb", "febbraio"),
            ("march", "mar", "marzo"),
            ("april", "apr", "aprile"),
            ("may", "maggio", "mag"),
            ("june", "jun", "giugno", "giu"),
            ("july", "jul", "luglio", "lug"),
            ("august", "aug", "agosto", "ago"),
            ("september", "sep", "sept", "settembre", "set"),
            ("october", "oct", "ottobre", "ott"),
            ("november", "nov", "novembre"),
            ("december", "dec", "dicembre", "dic"),
        ),
        start=1,
    )
    for name in names
}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_SEP = r"[\s._-]*"
# Word boundaries that treat "_" as a separator (regex \b counts it as a letter).
_L = r"(?<![A-Za-z0-9])"
_R = r"(?![A-Za-z0-9])"

_EXTENSION = re.compile(
    r"\.(?:pdf|docx?|xlsx?|pptx?|odt|ods|odp|rtf|txt|md|html?|xml|json|csv|"
    r"png|jpe?g|tiff?|dwg|dxf|stp|step|igs|iges|zip)$",
    re.IGNORECASE,
)
"""Known file extensions only: in a title such as ``Pump manual Rev.C`` the ``.C`` is a label."""
_ISO_DATE = re.compile(rf"\(?{_L}(\d{{4}})[-_.](\d{{2}})[-_.](\d{{2}}){_R}\)?")
_WORD_DATE = re.compile(rf"\(?{_L}(\d{{1,2}}){_SEP}({_MONTH}){_SEP}(\d{{4}}){_R}\)?", re.IGNORECASE)
_ISSUE = re.compile(
    rf"{_L}(?:edizione|edition|issue|iss|ed){_SEP}([0-9]+|[A-Z]){_R}", re.IGNORECASE
)
_REVISION = re.compile(
    rf"{_L}(?:revisione|revision|rev){_SEP}([0-9]+|[A-Z]{{1,2}}){_R}", re.IGNORECASE
)
_VERSION = re.compile(rf"{_L}(?:versione|version|v){_SEP}(\d+(?:\.\d+)*){_R}", re.IGNORECASE)
_ECSS = re.compile(rf"{_L}(ECSS-[A-Z]-(?:ST|HB|TM|AS)-\d{{2}}(?:-\d{{2,3}})*)([A-Z]){_R}")


@dataclass(frozen=True, slots=True)
class LabelInfo:
    """What a file name says about a document and its revision."""

    stem: str
    """The part that names the document, as written (for example ``ECSS-Q-ST-70-60``)."""
    base: str
    """``stem`` normalised for comparison: lower case, separators unified."""
    issue: str | None = None
    revision: str | None = None
    version: str | None = None
    date: date | None = None

    @property
    def found(self) -> bool:
        """Whether the name carried any revision information."""
        return any(
            value is not None for value in (self.issue, self.revision, self.version, self.date)
        )

    @property
    def label(self) -> str | None:
        """A label to display, for example ``Issue C Rev.1``; ``None`` if the name has none."""
        parts = []
        if self.issue is not None:
            parts.append(f"Issue {self.issue}")
        if self.revision is not None:
            parts.append(f"Rev.{self.revision}")
        if self.version is not None:
            parts.append(f"v{self.version}")
        if not parts and self.date is not None:
            parts.append(self.date.isoformat())
        return " ".join(parts) or None


def parse_label(name: str) -> LabelInfo:
    """Split a file name (or title) into the document part and the revision parts."""
    rest = _EXTENSION.sub("", name.strip())
    found_date: date | None = None
    for pattern, order in ((_ISO_DATE, "ymd"), (_WORD_DATE, "dmy")):
        match = pattern.search(rest)
        if match is None:
            continue
        candidate = _date(match.groups(), order)
        if candidate is not None:
            found_date = candidate
            rest = rest[: match.start()] + " " + rest[match.end() :]
            break
    values: dict[str, str | None] = {"issue": None, "revision": None, "version": None}
    for key, pattern in (("issue", _ISSUE), ("revision", _REVISION), ("version", _VERSION)):
        match = pattern.search(rest)
        if match is not None:
            values[key] = match.group(1).upper() if key != "version" else match.group(1)
            rest = rest[: match.start()] + " " + rest[match.end() :]
    ecss = _ECSS.search(rest)
    if ecss is not None and values["issue"] is None:
        values["issue"] = ecss.group(2)
        rest = rest[: ecss.start()] + ecss.group(1) + rest[ecss.end() :]
    stem = re.sub(r"[\s._()\[\]-]+$", "", re.sub(r"^[\s._()\[\]-]+", "", rest))
    stem = re.sub(r"\s{2,}", " ", re.sub(r"[\s._-]*\(\s*\)", "", stem)).strip()
    return LabelInfo(
        stem=stem,
        base=_normalise(stem),
        issue=values["issue"],
        revision=values["revision"],
        version=values["version"],
        date=found_date,
    )


def _date(groups: tuple[str | None, ...], order: str) -> date | None:
    first, second, third = (group or "" for group in groups)
    try:
        if order == "ymd":
            return date(int(first), int(second), int(third))
        return date(int(third), _MONTHS[second.lower()], int(first))
    except (KeyError, ValueError):
        return None


def _normalise(text: str) -> str:
    return re.sub(r"[\s._-]+", "-", text.casefold()).strip("-")
