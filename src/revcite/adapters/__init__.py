# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Vector-store adapters. revcite never owns the vectors: an adapter only counts, updates and
deletes the payload of points the host wrote (ADR 0002).

Available here: :class:`MemoryAdapter` (tests). Optional: ``revcite.adapters.qdrant.QdrantAdapter``
(install ``revcite[qdrant]``).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Literal, Protocol

from revcite.adapters.memory import MemoryAdapter
from revcite.filters import Expr

__all__ = ["Adapter", "MemoryAdapter", "Retention"]

Retention = Literal["keep", "delete_on_supersede"]
"""What happens to a superseded revision's units in one store: kept for as-of queries, or deleted
once the switch has passed."""


class Adapter(Protocol):
    """What revcite needs from a vector store."""

    @property
    def name(self) -> str:
        """Stable name of this store (for example ``"text"``), recorded in the registry."""
        ...

    @property
    def retention(self) -> Retention:
        """Retention of superseded units in this store."""
        ...

    def ensure_indexes(self) -> None:
        """Create the payload indexes revcite's filters use (idempotent)."""
        ...

    def count(self, where: Expr) -> int:
        """Number of points matching ``where``."""
        ...

    def set_fields(self, where: Expr, fields: Mapping[str, str | int]) -> None:
        """Set payload fields on every point matching ``where``. Need not be atomic."""
        ...

    def delete(self, where: Expr) -> None:
        """Delete every point matching ``where``."""
        ...

    def scan(self, where: Expr, fields: Sequence[str]) -> Iterator[dict[str, object]]:
        """Yield the requested payload fields (and ``"_id"``) of the points matching ``where``."""
        ...
