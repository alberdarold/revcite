# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Qdrant adapter. Install with ``pip install revcite[qdrant]``.

Works with dense, sparse and multi-vector collections alike, because revcite only touches payload
fields; the vectors stay with the host.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Literal

from qdrant_client import QdrantClient, models

from revcite.filters import And, Eq, Expr, In, Or, Range
from revcite.probe import Neighbour
from revcite.units import DOC, INTEGER_FIELDS, KEYWORD_FIELDS

__all__ = ["QdrantAdapter", "QdrantProbe", "combine", "to_filter"]


class QdrantAdapter:
    """One Qdrant collection seen through revcite's :class:`~revcite.adapters.Adapter` protocol."""

    def __init__(
        self,
        client: QdrantClient,
        collection: str,
        *,
        name: str | None = None,
        retention: Literal["keep", "delete_on_supersede"] = "keep",
        batch_size: int = 256,
    ) -> None:
        """Use ``collection`` through ``client``. ``name`` defaults to the collection name."""
        if batch_size < 1:
            raise ValueError("batch_size must be positive")
        self._client = client
        self._collection = collection
        self._name = name or collection
        self._retention: Literal["keep", "delete_on_supersede"] = retention
        self._batch = batch_size

    @property
    def name(self) -> str:
        """The store's name in the registry."""
        return self._name

    @property
    def retention(self) -> Literal["keep", "delete_on_supersede"]:
        """Retention of superseded units in this collection."""
        return self._retention

    @property
    def client(self) -> QdrantClient:
        """The Qdrant client."""
        return self._client

    @property
    def collection(self) -> str:
        """The collection name."""
        return self._collection

    def ensure_indexes(self) -> None:
        """Create keyword and integer payload indexes on revcite's fields (idempotent)."""
        for field in KEYWORD_FIELDS:
            self._client.create_payload_index(
                self._collection, field, field_schema=models.PayloadSchemaType.KEYWORD, wait=True
            )
        for field in INTEGER_FIELDS:
            self._client.create_payload_index(
                self._collection, field, field_schema=models.PayloadSchemaType.INTEGER, wait=True
            )

    def count(self, where: Expr) -> int:
        """Exact count of matching points."""
        result = self._client.count(self._collection, count_filter=to_filter(where), exact=True)
        return int(result.count)

    def set_fields(self, where: Expr, fields: Mapping[str, str | int]) -> None:
        """Set payload fields on every matching point (one filtered ``set_payload`` call)."""
        self._client.set_payload(
            self._collection,
            payload=dict(fields),
            points=models.FilterSelector(filter=to_filter(where)),
            wait=True,
        )

    def delete(self, where: Expr) -> None:
        """Delete every matching point (one filtered ``delete`` call)."""
        self._client.delete(
            self._collection,
            points_selector=models.FilterSelector(filter=to_filter(where)),
            wait=True,
        )

    def scan(self, where: Expr, fields: Sequence[str]) -> Iterator[dict[str, object]]:
        """Scroll through matching points, yielding the requested payload fields and ``"_id"``."""
        offset: models.ExtendedPointId | None = None
        while True:
            points, offset = self._client.scroll(
                self._collection,
                scroll_filter=to_filter(where),
                limit=self._batch,
                offset=offset,
                with_payload=list(fields),
                with_vectors=False,
            )
            for point in points:
                payload = point.payload or {}
                yield {"_id": str(point.id), **{name: payload.get(name) for name in fields}}
            if offset is None:
                return


class QdrantProbe:
    """Layer L4 of revision detection on one Qdrant collection (ADR 0007).

    Uses the host's client: one ``query_batch_points`` call per new document, whatever the number
    of sampled chunks, with revcite's filter (units in force now, in one namespace). Scores are
    the collection's similarity, so use a collection with cosine distance (or dot product on
    unit-length vectors). ``model`` names the embedding model of the vectors; ``using`` names the
    vector in a collection with several named vectors. ``calls`` counts round trips.
    """

    def __init__(
        self,
        client: QdrantClient,
        collection: str,
        *,
        model: str,
        name: str | None = None,
        using: str | None = None,
        exact: bool = False,
        hnsw_ef: int | None = None,
    ) -> None:
        """Probe ``collection`` through ``client``; ``name`` defaults to the collection name."""
        self._client = client
        self._collection = collection
        self._model = model
        self._name = name or collection
        self._using = using
        self._params = (
            models.SearchParams(exact=exact, hnsw_ef=hnsw_ef) if exact or hnsw_ef else None
        )
        self.calls = 0

    @property
    def name(self) -> str:
        """The store's name in the registry."""
        return self._name

    @property
    def model(self) -> str:
        """The embedding model of the vectors."""
        return self._model

    def neighbours(
        self, vectors: Sequence[Sequence[float]], where: Expr, limit: int
    ) -> list[list[Neighbour]]:
        """The nearest units of each vector under ``where``, in one batched request."""
        if not vectors:
            return []
        condition = to_filter(where)
        requests = [
            models.QueryRequest(
                query=[float(x) for x in vector],
                filter=condition,
                limit=limit,
                using=self._using,
                with_payload=[DOC],
                params=self._params,
            )
            for vector in vectors
        ]
        self.calls += 1
        responses = self._client.query_batch_points(self._collection, requests=requests)
        return [
            [
                (str((point.payload or {}).get(DOC)), str(point.id), float(point.score))
                for point in response.points
            ]
            for response in responses
        ]


def to_filter(expr: Expr) -> models.Filter:
    """Translate a revcite expression into a Qdrant filter."""
    if isinstance(expr, And):
        return models.Filter(must=[_condition(item) for item in expr.items])
    if isinstance(expr, Or):
        return models.Filter(should=[_condition(item) for item in expr.items])
    return models.Filter(must=[_condition(expr)])


def combine(host: models.Filter | None, revcite: Expr) -> models.Filter:
    """AND revcite's filter with the host's own Qdrant filter (which may use must/should/must_not).

    The host filter is nested whole, so its own logic is kept: the result matches exactly the
    points that match both. Pass ``None`` when the host has no filter.
    """
    own = to_filter(revcite)
    if host is None:
        return own
    return models.Filter(must=[host, own])


def _condition(expr: Expr) -> models.Condition:
    if isinstance(expr, Eq):
        return models.FieldCondition(key=expr.field, match=models.MatchValue(value=expr.value))
    if isinstance(expr, In):
        values = list(expr.values)
        if all(isinstance(value, str) for value in values):
            return models.FieldCondition(
                key=expr.field, match=models.MatchAny(any=[str(value) for value in values])
            )
        if all(isinstance(value, int) for value in values):
            return models.FieldCondition(
                key=expr.field, match=models.MatchAny(any=[int(value) for value in values])
            )
        return to_filter(Or(tuple(Eq(expr.field, value) for value in values)))
    if isinstance(expr, Range):
        return models.FieldCondition(
            key=expr.field,
            range=models.Range(gt=expr.gt, gte=expr.gte, lt=expr.lt, lte=expr.lte),
        )
    return to_filter(expr)
