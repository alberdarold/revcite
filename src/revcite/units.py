# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Units and the payload fields revcite adds to them (ADR 0001).

A *unit* is one record in a vector store: a text chunk, a page image, a crop. The host writes the
record (vectors included); revcite supplies its point id and a few payload fields.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from revcite.hashing import canonical_json

__all__ = [
    "CUR_FROM",
    "CUR_TO",
    "DOC",
    "INTEGER_FIELDS",
    "KEYWORD_FIELDS",
    "LABEL",
    "NS",
    "REC_FROM",
    "REC_TO",
    "REV",
    "SEQ",
    "STATE",
    "UNIT",
    "VAL_FROM",
    "VAL_TO",
    "VAL_TO_PREV",
    "VAL_TO_REC",
    "Locator",
    "UnitPayload",
    "unit_id",
]

# Payload keys. Flat and prefixed, so they never clash with the host's own fields.
NS = "rc_ns"
DOC = "rc_doc"
SEQ = "rc_seq"
REV = "rc_rev"
STATE = "rc_state"
REC_FROM = "rc_rec_from"
REC_TO = "rc_rec_to"
VAL_FROM = "rc_val_from"
VAL_TO = "rc_val_to"
VAL_TO_REC = "rc_val_to_rec"
VAL_TO_PREV = "rc_val_to_prev"
LABEL = "rc_label"
CUR_FROM = "rc_cur_from"
"""Start of the interval in which the revision is in force *now* as revcite knows it (ADR 0008)."""
CUR_TO = "rc_cur_to"
"""End of that interval. ``filters.in_force_now()`` reads only these two fields."""
UNIT = "rc_unit"

KEYWORD_FIELDS: tuple[str, ...] = (NS, DOC, STATE)
"""Fields that need a keyword payload index."""
INTEGER_FIELDS: tuple[str, ...] = (
    SEQ,
    REC_FROM,
    REC_TO,
    VAL_FROM,
    VAL_TO,
    VAL_TO_REC,
    VAL_TO_PREV,
    CUR_FROM,
    CUR_TO,
)
"""Fields that need an integer (range) payload index."""


@dataclass(frozen=True, slots=True)
class Locator:
    """Where a unit sits in its revision. All fields are optional; use the ones that apply."""

    page: int | None = None
    """1-based page number."""
    page_end: int | None = None
    chunk: int | None = None
    """0-based index of the chunk within the revision."""
    crop: tuple[float, float, float, float] | None = None
    """Region ``(x0, y0, x1, y1)`` normalised to 0 to 1."""
    sheet: str | None = None
    rows: tuple[int, int] | None = None

    def __post_init__(self) -> None:
        """Check the values."""
        if self.page is not None and self.page < 1:
            raise ValueError("page numbers start at 1")
        if self.page_end is not None and (self.page is None or self.page_end < self.page):
            raise ValueError("page_end needs page and must not be before it")
        if self.chunk is not None and self.chunk < 0:
            raise ValueError("chunk indexes start at 0")
        if self.crop is not None and (
            len(self.crop) != 4 or not all(math.isfinite(x) and 0.0 <= x <= 1.0 for x in self.crop)
        ):
            raise ValueError("crop must be four numbers between 0 and 1")
        if self.rows is not None and (len(self.rows) != 2 or not 0 <= self.rows[0] <= self.rows[1]):
            raise ValueError("rows must be (first, last) with 0 <= first <= last")

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Locator:
        """Build a locator from the dict form of :meth:`to_dict` (or parsed canonical JSON)."""
        known = {"page", "page_end", "chunk", "crop", "sheet", "rows"}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown locator fields: {sorted(unknown)}")

        def number(name: str) -> int | None:
            value = data.get(name)
            if value is None:
                return None
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValueError(f"locator field {name} must be an integer")
            return value

        crop = data.get("crop")
        rows = data.get("rows")
        sheet = data.get("sheet")
        if sheet is not None and not isinstance(sheet, str):
            raise ValueError("locator field sheet must be text")
        crop_tuple: tuple[float, float, float, float] | None = None
        if crop is not None:
            if not isinstance(crop, list | tuple) or len(crop) != 4:
                raise ValueError("crop must be four numbers")
            x0, y0, x1, y1 = (float(str(value)) for value in crop)
            crop_tuple = (x0, y0, x1, y1)
        rows_tuple: tuple[int, int] | None = None
        if rows is not None:
            if not isinstance(rows, list | tuple) or len(rows) != 2:
                raise ValueError("rows must be two integers")
            rows_tuple = (int(str(rows[0])), int(str(rows[1])))
        return cls(
            page=number("page"),
            page_end=number("page_end"),
            chunk=number("chunk"),
            crop=crop_tuple,
            sheet=sheet,
            rows=rows_tuple,
        )

    def to_dict(self) -> dict[str, object]:
        """The set fields as a JSON-friendly dict (same content as :meth:`canonical`)."""
        parsed: dict[str, object] = json.loads(self.canonical())
        return parsed

    def canonical(self) -> str:
        """Canonical JSON: sorted keys, no spaces, unset fields left out, crop rounded."""
        data: dict[str, object] = {}
        for name in ("page", "page_end", "chunk", "sheet"):
            value = getattr(self, name)
            if value is not None:
                data[name] = value
        if self.crop is not None:
            data["crop"] = [round(x, 4) for x in self.crop]
        if self.rows is not None:
            data["rows"] = list(self.rows)
        return canonical_json(data).decode("utf-8")


def unit_id(doc_key: str, seq: int, locator: Locator) -> str:
    """Deterministic point id: a UUIDv8 (RFC 9562) from SHA-256 of document, revision, locator."""
    material = f"revcite/unit/v1\x00{doc_key}\x00{seq}\x00{locator.canonical()}".encode()
    raw = bytearray(hashlib.sha256(material).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x80  # version 8
    raw[8] = (raw[8] & 0x3F) | 0x80  # RFC 9562 variant
    return str(uuid.UUID(bytes=bytes(raw)))


@dataclass(frozen=True, slots=True)
class UnitPayload:
    """What the host needs to write one unit: its point id and the fields to add to its payload."""

    unit_id: str
    backend: str
    locator: Locator
    fields: Mapping[str, str | int]
