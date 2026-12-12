# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Filter latency and update time on a Qdrant server, over one reused gRPC connection (M5).

Every document has four revisions of ten units; a quarter of the units are current. Queries search
the whole collection (top 5) with no filter, with the latest-only flag, with revcite's current
filter and with an as-of filter. The four kinds are interleaved round by round, so slow and fast
moments of the machine affect them alike. One client is used for the whole run: over REST,
qdrant-client 1.20 opened a new TCP connection per request, which is what broke a run in M4.
"""

from __future__ import annotations

import statistics
import subprocess
import time
import uuid
from collections.abc import Callable, Sequence

import numpy as np
from qdrant_client import QdrantClient, models

from revcite import filters
from revcite.adapters.qdrant import QdrantAdapter, to_filter
from revcite.clock import END
from revcite.units import (
    DOC,
    LABEL,
    NS,
    REC_FROM,
    REC_TO,
    SEQ,
    STATE,
    VAL_FROM,
    VAL_TO,
    VAL_TO_PREV,
    VAL_TO_REC,
)

DIMS = 384
REVISIONS = 4
UNITS_PER_REVISION = 10
DAY = 86_400_000
BASE = 1_767_225_600_000
NOW = BASE + 400 * DAY


def _payload(doc: int, seq: int) -> dict[str, object]:
    start = BASE + (seq - 1) * 90 * DAY
    end = BASE + seq * 90 * DAY if seq < REVISIONS else END
    return {
        "doc_number": f"SPEC-{doc}",
        "is_latest": int(seq == REVISIONS),
        NS: "specs",
        DOC: f"key-{doc}",
        SEQ: seq,
        STATE: "ready",
        LABEL: f"Rev.{seq}",
        REC_FROM: start,
        REC_TO: END,
        VAL_FROM: start,
        VAL_TO: end,
        VAL_TO_REC: start + 90 * DAY if seq < REVISIONS else END,
        VAL_TO_PREV: END,
    }


def build(client: QdrantClient, collection: str, units: int, seed: int) -> None:
    """Create and fill a collection, with revcite's payload indexes and the flag's index."""
    client.create_collection(
        collection, vectors_config=models.VectorParams(size=DIMS, distance=models.Distance.COSINE)
    )
    QdrantAdapter(client, collection).ensure_indexes()
    client.create_payload_index(collection, "is_latest", models.PayloadSchemaType.INTEGER)
    client.create_payload_index(collection, "doc_number", models.PayloadSchemaType.KEYWORD)
    rng = np.random.default_rng(seed)
    per_doc = REVISIONS * UNITS_PER_REVISION
    batch: list[models.PointStruct] = []
    for i in range(units):
        doc, rest = divmod(i, per_doc)
        seq = 1 + rest // UNITS_PER_REVISION
        vector = rng.standard_normal(DIMS).astype(np.float32)
        vector /= np.linalg.norm(vector)
        batch.append(
            models.PointStruct(
                id=str(uuid.uuid4()), vector=vector.tolist(), payload=_payload(doc, seq)
            )
        )
        if len(batch) == 1000:
            client.upsert(collection, points=batch, wait=True)
            batch = []
    if batch:
        client.upsert(collection, points=batch, wait=True)
    while client.get_collection(collection).status != models.CollectionStatus.GREEN:
        time.sleep(0.5)


def filters_to_compare() -> dict[str, models.Filter | None]:
    return {
        "no filter": None,
        "latest-only flag": models.Filter(
            must=[models.FieldCondition(key="is_latest", match=models.MatchValue(value=1))]
        ),
        "revcite current": to_filter(filters.visible(NOW, NOW)),
        "revcite as of a date": to_filter(filters.visible(NOW, BASE + 200 * DAY)),
    }


def measure(
    client: QdrantClient, collection: str, rounds: int, warmup: int, seed: int
) -> dict[str, dict[str, float]]:
    """p50 and p95 query latency in milliseconds per filter kind."""
    rng = np.random.default_rng(seed + 7)
    kinds = filters_to_compare()
    timings: dict[str, list[float]] = {name: [] for name in kinds}
    for step in range(warmup + rounds):
        query = rng.standard_normal(DIMS).astype(np.float32)
        query /= np.linalg.norm(query)
        for name, query_filter in kinds.items():
            start = time.perf_counter()
            client.query_points(
                collection, query=query.tolist(), query_filter=query_filter, limit=5
            )
            elapsed = (time.perf_counter() - start) * 1000
            if step >= warmup:
                timings[name].append(elapsed)
    return {name: _summary(values) for name, values in timings.items()}


def _summary(values: Sequence[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {
        "p50_ms": statistics.median(ordered),
        "p95_ms": ordered[max(0, round(0.95 * len(ordered)) - 1)],
        "n": len(ordered),
    }


def update_times(
    client: QdrantClient, collection: str, updates: int, seed: int
) -> dict[str, dict[str, float]]:
    """Wall time of one document update: the flag's two steps against revcite's three."""
    rng = np.random.default_rng(seed + 11)
    adapter = QdrantAdapter(client, collection)

    def points(
        doc: str, seq: int, payload: Callable[[], dict[str, object]]
    ) -> list[models.PointStruct]:
        out = []
        for _ in range(UNITS_PER_REVISION):
            vector = rng.standard_normal(DIMS).astype(np.float32)
            vector /= np.linalg.norm(vector)
            out.append(
                models.PointStruct(id=str(uuid.uuid4()), vector=vector.tolist(), payload=payload())
            )
        return out

    flag: list[float] = []
    revcite: list[float] = []
    for i in range(updates):
        doc = f"update-{i}"
        client.upsert(
            collection,
            points=points(doc, 1, lambda: {"doc_id": doc, "is_latest": 1, "gt_seq": 1}),
            wait=True,
        )
        start = time.perf_counter()
        client.upsert(
            collection,
            points=points(doc, 2, lambda: {"doc_id": doc, "is_latest": 1, "gt_seq": 2}),
            wait=True,
        )
        client.set_payload(
            collection,
            payload={"is_latest": 0},
            points=models.Filter(
                must=[
                    models.FieldCondition(key="doc_id", match=models.MatchValue(value=doc)),
                    models.FieldCondition(key="gt_seq", match=models.MatchValue(value=1)),
                ]
            ),
            wait=True,
        )
        flag.append((time.perf_counter() - start) * 1000)

        key = f"rkey-{i}"
        old = {
            DOC: key,
            SEQ: 1,
            STATE: "ready",
            REC_FROM: BASE,
            REC_TO: END,
            VAL_FROM: BASE,
            VAL_TO: END,
            VAL_TO_REC: END,
            VAL_TO_PREV: END,
        }
        client.upsert(collection, points=points(key, 1, lambda: dict(old)), wait=True)
        writing = {**old, SEQ: 2, STATE: "writing", REC_FROM: END, VAL_FROM: END}
        start = time.perf_counter()
        client.upsert(collection, points=points(key, 2, lambda: dict(writing)), wait=True)
        adapter.set_fields(
            filters.revision(key, 1), {VAL_TO: NOW, VAL_TO_REC: NOW, VAL_TO_PREV: END}
        )
        adapter.set_fields(filters.writing(key, 2), {STATE: "ready", REC_FROM: NOW, VAL_FROM: NOW})
        revcite.append((time.perf_counter() - start) * 1000)
    return {"latest-only flag": _summary(flag), "revcite safe replace": _summary(revcite)}


def time_wait_sockets() -> int:
    """Host sockets in TIME_WAIT towards Qdrant's ports (a check that connections were reused)."""
    out = subprocess.run(
        ["netstat", "-an", "-p", "tcp"], capture_output=True, text=True, check=False
    ).stdout
    return sum(
        1
        for line in out.splitlines()
        if "TIME_WAIT" in line and (".6333 " in line or ".6334 " in line)
    )


def repeated(
    client: QdrantClient, collection: str, rounds: int, warmup: int, seed: int, repeats: int
) -> dict[str, dict[str, float]]:
    """Median over ``repeats`` interleaved measurements of each filter's p50 and p95."""
    runs = [measure(client, collection, rounds, warmup, seed + i) for i in range(repeats)]
    return {
        name: {
            "p50_ms": statistics.median(run[name]["p50_ms"] for run in runs),
            "p95_ms": statistics.median(run[name]["p95_ms"] for run in runs),
            "n": sum(run[name]["n"] for run in runs),
            "repeats": repeats,
        }
        for name in runs[0]
    }


def run(
    url: str, sizes: Sequence[int], rounds: int, warmup: int, seed: int, repeats: int = 3
) -> dict[str, object]:
    before = time_wait_sockets()
    client = QdrantClient(url=url, prefer_grpc=True, grpc_port=6334, timeout=300)
    results: dict[str, object] = {"server": client.info().version, "sizes": {}}
    try:
        for size in sizes:
            collection = f"latency_{size}_{uuid.uuid4().hex[:6]}"
            started = time.perf_counter()
            build(client, collection, size, seed)
            built = time.perf_counter() - started
            try:
                latency = repeated(client, collection, rounds, warmup, seed, repeats)
                updates = update_times(client, collection, 30, seed) if size == min(sizes) else None
            finally:
                client.delete_collection(collection)
            results["sizes"][str(size)] = {  # type: ignore[index]
                "build_seconds": round(built, 1),
                "latency": latency,
                "updates": updates,
            }
    finally:
        client.close()
    results["time_wait_sockets"] = {"before": before, "after": time_wait_sockets()}
    return results
