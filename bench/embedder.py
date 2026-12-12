# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""A deterministic, offline embedder: hashed words and character trigrams (benchmark plan).

No model, no download, no network, the same vectors on every machine. Near-identical texts get
near-identical vectors, which is the hard case for version handling (the "superseded trap").
"""

from __future__ import annotations

import hashlib
import re

import numpy as np
from numpy.typing import NDArray

DIM = 384
_WORD = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")

Vector = NDArray[np.float32]


def _features(text: str) -> list[str]:
    words = _WORD.findall(text.lower())
    grams = [f"#{word[i : i + 3]}" for word in words for i in range(max(1, len(word) - 2))]
    return words + grams


def embed(text: str) -> Vector:
    """A unit-length vector of :data:`DIM` dimensions."""
    vector = np.zeros(DIM, dtype=np.float32)
    for feature in _features(text):
        digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "big") % DIM
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm else vector
