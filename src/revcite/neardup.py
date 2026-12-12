# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Text fingerprints for revision detection (layer L3 of ADR 0007).

A fingerprint is a MinHash-style signature over word shingles, computed with *one-permutation
hashing*: every shingle is hashed once, the hash picks one of :data:`BINS` bins, and each bin keeps
its smallest value. Bins that stay empty (short texts) take the value of the next filled bin to
the right, tagged with the distance, so two texts are always compared on all bins. The share of
equal bins estimates the Jaccard similarity of the two shingle sets; with the number of distinct
shingles of each text it also gives the *containment* (how much of one text is in the other).

Bins empty in both texts are left out of the estimate (the estimator of Li, Owen and Zhang for
one-permutation hashing, NeurIPS 2012; not re-read for this milestone). This replaces M1's
128-permutation MinHash (``minhash-v1``), which cost about 5.6 ms per page in
pure Python; one-permutation hashing costs about 0.2 ms per page. ``tests/test_neardup.py`` checks
the estimates against exact Jaccard values. Signatures of different versions are never compared:
changing any constant below requires a new :data:`VERSION`.

The hash family is fixed (BLAKE2b of each word, a polynomial over the shingle's word hashes, and a
64-bit finaliser), so signatures stay comparable across Python versions and machines.
"""

from __future__ import annotations

import hashlib
import re
import struct
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "BANDS",
    "BINS",
    "ROWS",
    "SHINGLE_WORDS",
    "VERSION",
    "Fingerprint",
    "Signature",
    "buckets",
    "containment",
    "fingerprint",
    "pack",
    "shingles",
    "signature",
    "similarity",
    "text_hash",
    "unpack",
    "words",
]

VERSION = "oph-v1-w5-b128-l64x2"
"""Names the algorithm and every constant below; stored with each signature."""
SHINGLE_WORDS = 5
BINS = 128
BANDS = 64
ROWS = BINS // BANDS
_WORD = re.compile(r"[^\W_]+")
_MASK64 = (1 << 64) - 1
_VALUE_BITS = 57
"""Low bits of a hash kept as the bin value; the top 7 bits choose one of 128 bins."""
_MULTIPLIER = 0x9E3779B97F4A7C15

Signature = tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Fingerprint:
    """The signature of a text, its number of distinct shingles and a hash of its words."""

    signature: Signature
    shingles: int
    """Number of distinct shingles (needed to estimate containment)."""
    text_hash: str
    """``sha256:`` of the case-folded word sequence: equal for texts that differ only in case,
    punctuation and spacing."""
    version: str = VERSION


def words(text: str) -> list[str]:
    """Split text into case-folded words (letters and digits; punctuation is dropped)."""
    return _WORD.findall(text.casefold())


def shingles(tokens: Sequence[str], k: int = SHINGLE_WORDS) -> set[str]:
    """Return the set of ``k``-word shingles. A text shorter than ``k`` words is one shingle."""
    if not tokens:
        return set()
    if len(tokens) <= k:
        return {" ".join(tokens)}
    return {" ".join(tokens[i : i + k]) for i in range(len(tokens) - k + 1)}


def text_hash(text: str) -> str | None:
    """``sha256:`` of the text's case-folded words, or ``None`` if it has no words."""
    tokens = words(text)
    if not tokens:
        return None
    return "sha256:" + hashlib.sha256("\x1f".join(tokens).encode()).hexdigest()


def _finalise(x: int) -> int:
    """A 64-bit mixing step (the finaliser of SplitMix64)."""
    x ^= x >> 30
    x = (x * 0xBF58476D1CE4E5B9) & _MASK64
    x ^= x >> 27
    x = (x * 0x94D049BB133111EB) & _MASK64
    return x ^ (x >> 31)


def _shingle_hashes(tokens: Sequence[str], k: int) -> set[int]:
    """64-bit hashes of the distinct ``k``-word shingles (a rolling polynomial, then mixed)."""
    memo: dict[str, int] = {}
    hashes: list[int] = []
    for token in tokens:
        value = memo.get(token)
        if value is None:
            value = int.from_bytes(hashlib.blake2b(token.encode(), digest_size=8).digest(), "big")
            memo[token] = value
        hashes.append(value)
    if len(hashes) <= k:
        rolled = 0
        for value in hashes:
            rolled = (rolled * _MULTIPLIER + value) & _MASK64
        return {_finalise(rolled)}
    top = pow(_MULTIPLIER, k - 1, 1 << 64)
    rolled = 0
    for value in hashes[:k]:
        rolled = (rolled * _MULTIPLIER + value) & _MASK64
    found = {_finalise(rolled)}
    for i in range(k, len(hashes)):
        rolled = ((rolled - hashes[i - k] * top) * _MULTIPLIER + hashes[i]) & _MASK64
        found.add(_finalise(rolled))
    return found


def fingerprint(text: str, *, k: int = SHINGLE_WORDS, bins: int = BINS) -> Fingerprint | None:
    """The fingerprint of ``text``, or ``None`` if it has no words.

    ``k`` and ``bins`` exist for calibration only; registries use the defaults (:data:`VERSION`).
    """
    if bins < 2 or bins & (bins - 1) or bins > 128:
        raise ValueError("bins must be a power of two between 2 and 128")
    tokens = words(text)
    if not tokens:
        return None
    hashes = _shingle_hashes(tokens, k)
    shift = 64 - (bins.bit_length() - 1)
    mask = (1 << shift) - 1
    empty = 1 << 64
    raw = [empty] * bins
    for value in hashes:
        index = value >> shift
        low = value & mask & ((1 << _VALUE_BITS) - 1)
        raw[index] = min(raw[index], low)
    sig = _densify(raw, empty)
    digest = "sha256:" + hashlib.sha256("\x1f".join(tokens).encode()).hexdigest()
    version = VERSION if (k, bins) == (SHINGLE_WORDS, BINS) else f"oph-v1-w{k}-b{bins}"
    return Fingerprint(sig, len(hashes), digest, version)


def _densify(raw: list[int], empty: int) -> Signature:
    """Fill each empty bin from the next filled bin to the right, tagged with the distance."""
    size = len(raw)
    if all(value == empty for value in raw):  # pragma: no cover - a text has at least one shingle
        raise ValueError("no shingles")
    out = list(raw)
    for index, value in enumerate(raw):
        if value != empty:
            continue
        distance = 1
        while raw[(index + distance) % size] == empty:
            distance += 1
        out[index] = (distance << _VALUE_BITS) | raw[(index + distance) % size]
    return tuple(out)


def signature(text: str) -> Signature | None:
    """The signature of ``text`` (see :func:`fingerprint`), or ``None`` if it has no words."""
    found = fingerprint(text)
    return None if found is None else found.signature


def similarity(first: Signature, second: Signature) -> float:
    """Estimate the Jaccard similarity of two texts from their signatures (0.0 to 1.0).

    Bins that were empty in both texts (filled in only for the lookup buckets) carry no
    information and are left out; a bin empty in just one text counts as a difference.
    """
    if len(first) != len(second):
        raise ValueError("signatures have different lengths")
    same = used = 0
    for x, y in zip(first, second, strict=True):
        if x >> _VALUE_BITS and y >> _VALUE_BITS:
            continue
        used += 1
        same += x == y
    return same / used if used else 1.0


def containment(jaccard: float, first_size: int, second_size: int) -> tuple[float, float]:
    """Estimated share of the first text's shingles found in the second, and the reverse.

    From the Jaccard estimate J and the two set sizes: the intersection is J (|A| + |B|) / (1 + J).
    Both values are clipped to 1.
    """
    if first_size <= 0 or second_size <= 0:
        return 0.0, 0.0
    common = jaccard * (first_size + second_size) / (1.0 + jaccard)
    return min(1.0, common / first_size), min(1.0, common / second_size)


def buckets(sig: Signature, bands: int = BANDS) -> list[tuple[int, int]]:
    """Return one ``(band, bucket)`` pair per band, for candidate lookup (banded LSH)."""
    if bands < 1 or len(sig) % bands:
        raise ValueError("the signature length must be a multiple of the number of bands")
    rows = len(sig) // bands
    result: list[tuple[int, int]] = []
    for band in range(bands):
        part = sig[band * rows : (band + 1) * rows]
        digest = hashlib.blake2b(struct.pack(f">{rows}Q", *part), digest_size=8).digest()
        result.append((band, int.from_bytes(digest, "big", signed=True)))
    return result


def pack(sig: Signature) -> bytes:
    """Serialise a signature to bytes (8 bytes per value, big-endian)."""
    return struct.pack(f">{len(sig)}Q", *sig)


def unpack(data: bytes) -> Signature:
    """Inverse of :func:`pack`."""
    if len(data) % 8:
        raise ValueError("packed signature length must be a multiple of 8")
    values: tuple[int, ...] = struct.unpack(f">{len(data) // 8}Q", data)
    return values
