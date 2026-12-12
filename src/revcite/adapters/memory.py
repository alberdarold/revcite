# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""An in-memory store for tests and the conformance suite."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Literal

from revcite.filters import Expr, matches

__all__ = ["MemoryAdapter"]


class MemoryAdapter:
    """Points held in a dict (``point id -> payload``).

    Multi-point updates are applied one point at a time, like a store without transactions.
    ``on_point``, when set, runs after every single point update or delete, so tests can check
    the invariants of ADR 0002 at every intermediate state.
    """

    def __init__(
        self, name: str = "memory", *, retention: Literal["keep", "delete_on_supersede"] = "keep"
    ) -> None:
        """Create an empty store."""
        self._name = name
        self._retention: Literal["keep", "delete_on_supersede"] = retention
        self.points: dict[str, dict[str, object]] = {}
        self.on_point: Callable[[], None] | None = None
        self.indexes_created = False

    @property
    def name(self) -> str:
        """The store's name."""
        return self._name

    @property
    def retention(self) -> Literal["keep", "delete_on_supersede"]:
        """Retention of superseded units."""
        return self._retention

    def write(self, point_id: str, payload: Mapping[str, object]) -> None:
        """Host-side write of one point (the host owns vectors; this store keeps payloads only)."""
        self.points[point_id] = dict(payload)

    def ensure_indexes(self) -> None:
        """Nothing to index in memory; records that the call happened."""
        self.indexes_created = True

    def count(self, where: Expr) -> int:
        """Count matching points."""
        return sum(1 for payload in self.points.values() if matches(where, payload))

    def set_fields(self, where: Expr, fields: Mapping[str, str | int]) -> None:
        """Update matching points one by one."""
        for point_id in [pid for pid, payload in self.points.items() if matches(where, payload)]:
            self.points[point_id].update(fields)
            if self.on_point is not None:
                self.on_point()

    def delete(self, where: Expr) -> None:
        """Delete matching points one by one."""
        for point_id in [pid for pid, payload in self.points.items() if matches(where, payload)]:
            del self.points[point_id]
            if self.on_point is not None:
                self.on_point()

    def scan(self, where: Expr, fields: Sequence[str]) -> Iterator[dict[str, object]]:
        """Yield the requested fields of matching points."""
        for point_id, payload in list(self.points.items()):
            if matches(where, payload):
                yield {"_id": point_id, **{name: payload.get(name) for name in fields}}
