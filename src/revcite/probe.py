# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Vector overlap probes (layer L4 of ADR 0007).

revcite never connects to a vector store and never embeds anything. For layer L4 the host passes
the new document's chunk vectors and an :class:`OverlapProbe`: an object that runs a batch of
nearest-neighbour queries in the host's store, under a filter revcite builds (units in force now,
in one namespace), and returns for each query the nearest units with their document key and
cosine similarity. revcite then computes the two-way coverage per candidate document.

Shipped here: :class:`MemoryProbe` (pure Python, for tests). The Qdrant probe is
``revcite.adapters.qdrant.QdrantProbe``; it uses the host's client and makes one batched call.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Protocol

from revcite.filters import Expr, matches
from revcite.units import DOC

__all__ = ["MemoryProbe", "Neighbour", "OverlapProbe"]

Neighbour = tuple[str, str, float]
"""``(doc_key, point_id, cosine similarity)`` of one unit near a query vector."""


class OverlapProbe(Protocol):
    """What layer L4 needs from the host's vector store."""

    @property
    def name(self) -> str:
        """The store's name in the registry (the adapter name), to find unit counts."""
        ...

    @property
    def model(self) -> str:
        """Name of the embedding model of the vectors. L4 thresholds are only valid for the model
        they were calibrated for (``DetectorConfig.embedding_model``)."""
        ...

    def neighbours(
        self, vectors: Sequence[Sequence[float]], where: Expr, limit: int
    ) -> list[list[Neighbour]]:
        """For each vector, up to ``limit`` nearest units matching ``where``, nearest first.

        Implementations should use one round trip to the store for the whole batch.
        """
        ...


class MemoryProbe:
    """A probe over vectors held in memory, for tests. Exact cosine search, one 'call' per batch."""

    def __init__(
        self,
        payloads: Mapping[str, Mapping[str, object]],
        *,
        name: str = "memory",
        model: str = "test-model",
    ) -> None:
        """``payloads`` maps point ids to payloads (for example ``MemoryAdapter.points``)."""
        self._payloads = payloads
        self._vectors: dict[str, tuple[float, ...]] = {}
        self._name = name
        self._model = model
        self.calls = 0

    @property
    def name(self) -> str:
        """The store's name."""
        return self._name

    @property
    def model(self) -> str:
        """The embedding model name given at creation."""
        return self._model

    def add(self, point_id: str, vector: Sequence[float]) -> None:
        """Store the vector of a point (normalised to unit length)."""
        self._vectors[point_id] = _unit(vector)

    def neighbours(
        self, vectors: Sequence[Sequence[float]], where: Expr, limit: int
    ) -> list[list[Neighbour]]:
        """Exact search over the points whose payload matches ``where``."""
        self.calls += 1
        pool = [
            (point_id, vector, str(self._payloads[point_id].get(DOC)))
            for point_id, vector in sorted(self._vectors.items())
            if point_id in self._payloads and matches(where, self._payloads[point_id])
        ]
        out: list[list[Neighbour]] = []
        for query in vectors:
            unit = _unit(query)
            scored = [
                (doc_key, point_id, sum(a * b for a, b in zip(unit, vector, strict=True)))
                for point_id, vector, doc_key in pool
            ]
            scored.sort(key=lambda item: (-item[2], item[1]))
            out.append(scored[:limit])
        return out


def _unit(vector: Sequence[float]) -> tuple[float, ...]:
    norm = math.sqrt(sum(x * x for x in vector))
    return tuple(x / norm for x in vector) if norm else tuple(float(x) for x in vector)
