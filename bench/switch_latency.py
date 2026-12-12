# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Measure how long the two switch writes (B and A) take on Qdrant, to choose the switch delay.

The switch delay δ must exceed the time the B and A writes take on every store, plus the clock skew
between readers and writers (ADR 0002). Usage::

    uv run python bench/switch_latency.py                         # Qdrant local mode
    uv run python bench/switch_latency.py http://127.0.0.1:6333   # a Qdrant server

Prints median and maximum milliseconds per revision size, over a few repetitions.
"""

from __future__ import annotations

import statistics
import sys
import time
import uuid

from qdrant_client import QdrantClient, models

from revcite import filters
from revcite.adapters.qdrant import QdrantAdapter
from revcite.clock import END
from revcite.units import (
    DOC,
    REC_FROM,
    REC_TO,
    SEQ,
    STATE,
    VAL_FROM,
    VAL_TO,
    VAL_TO_PREV,
    VAL_TO_REC,
)

SIZES = (100, 1_000, 5_000)
BACKGROUND = 20_000  # other documents' points in the collection
REPEATS = 5


def _payload(doc: str, seq: int, state: str) -> dict[str, object]:
    return {
        DOC: doc,
        SEQ: seq,
        STATE: state,
        REC_FROM: 0 if state == "ready" else END,
        REC_TO: END,
        VAL_FROM: 0 if state == "ready" else END,
        VAL_TO: END,
        VAL_TO_REC: END,
        VAL_TO_PREV: END,
    }


def _fill(client: QdrantClient, collection: str, doc: str, seq: int, state: str, n: int) -> None:
    batch: list[models.PointStruct] = []
    for _ in range(n):
        batch.append(
            models.PointStruct(
                id=str(uuid.uuid4()), vector=[0.1, 0.2, 0.3, 0.4], payload=_payload(doc, seq, state)
            )
        )
        if len(batch) == 512:
            client.upsert(collection, points=batch, wait=True)
            batch = []
    if batch:
        client.upsert(collection, points=batch, wait=True)


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else None
    client = QdrantClient(url=url) if url else QdrantClient(location=":memory:")
    where = url or "local mode"
    print(f"Qdrant {where}; {BACKGROUND} background points; {REPEATS} repetitions")
    for size in SIZES:
        collection = f"latency_{uuid.uuid4().hex[:8]}"
        client.create_collection(
            collection, vectors_config=models.VectorParams(size=4, distance=models.Distance.COSINE)
        )
        adapter = QdrantAdapter(client, collection)
        adapter.ensure_indexes()
        _fill(client, collection, "other", 1, "ready", BACKGROUND)
        timings: list[float] = []
        for repeat in range(REPEATS):
            doc = f"doc-{repeat}"
            _fill(client, collection, doc, 1, "ready", size)
            _fill(client, collection, doc, 2, "writing", size)
            start = time.perf_counter()
            adapter.set_fields(
                filters.revision(doc, 1), {VAL_TO: 10, VAL_TO_REC: 10, VAL_TO_PREV: END}
            )
            adapter.set_fields(
                filters.writing(doc, 2), {STATE: "ready", REC_FROM: 10, VAL_FROM: 10}
            )
            timings.append((time.perf_counter() - start) * 1000)
        client.delete_collection(collection)
        print(
            f"{size:>6} units per revision: B+A median {statistics.median(timings):8.1f} ms, "
            f"max {max(timings):8.1f} ms"
        )


if __name__ == "__main__":
    main()
