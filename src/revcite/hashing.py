# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Content identifiers, canonical JSON and salted digests."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from typing import BinaryIO

__all__ = [
    "CHUNK_SIZE",
    "PREFIX",
    "canonical_json",
    "content_id",
    "content_id_stream",
    "is_content_id",
    "salted_digest",
]

PREFIX = "sha256:"
"""Prefix of every content identifier; it names the hash algorithm so it can change later."""

CHUNK_SIZE = 1 << 20
_CONTENT_ID = re.compile(r"sha256:[0-9a-f]{64}")


def content_id(data: bytes) -> str:
    """Return the content identifier ``sha256:<hex>`` of ``data``."""
    return PREFIX + hashlib.sha256(data).hexdigest()


def content_id_stream(stream: BinaryIO) -> tuple[str, int]:
    """Hash a binary stream in chunks. Return ``(content_id, size_in_bytes)``."""
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(CHUNK_SIZE):
        digest.update(chunk)
        size += len(chunk)
    return PREFIX + digest.hexdigest(), size


def is_content_id(value: str) -> bool:
    """Tell whether ``value`` is a well-formed content identifier."""
    return _CONTENT_ID.fullmatch(value) is not None


def canonical_json(value: object) -> bytes:
    """Serialise ``value`` deterministically: sorted keys, no spaces, UTF-8, no NaN."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def salted_digest(salt: bytes, value: str) -> str:
    """HMAC-SHA256 of ``value`` keyed with ``salt``.

    The event log stores these digests instead of clear text. Destroying the salt makes the digest
    impossible to link back to the value (used by purge, ADR 0005).
    """
    return "hmac-sha256:" + hmac.new(salt, value.encode("utf-8"), hashlib.sha256).hexdigest()
