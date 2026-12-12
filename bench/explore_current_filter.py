# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Exploratory, after the registered M5 run: would a two-condition "current" filter be cheaper?

revcite's current filter evaluates seven conditions (ADR 0003). For the current mode and the
recorded-time mode (r = v = t), visibility over t is one interval per revision, so a store could
also keep that interval as two fields, ``cur_from`` and ``cur_to``, written by the same scheduled
switch (no write at T). This script measures such a filter against the latest-only flag and
revcite's current filter, under the registered run's conditions (gRPC, 30 warm-up queries, 300
interleaved rounds, three repetitions). It informs a design question; it does not change the
registered verdict.
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path

import latency
import numpy as np
from qdrant_client import QdrantClient, models

from revcite import filters
from revcite.adapters.qdrant import QdrantAdapter, to_filter
from revcite.clock import END


def _payload(doc: int, seq: int) -> dict[str, object]:
    payload = latency._payload(doc, seq)
    start = int(str(payload["rc_rec_from"]))
    end = start + 90 * latency.DAY if seq < latency.REVISIONS else END
    return {**payload, "cur_from": start, "cur_to": end}


def build(client: QdrantClient, collection: str, units: int, seed: int) -> None:
    client.create_collection(
        collection,
        vectors_config=models.VectorParams(size=latency.DIMS, distance=models.Distance.COSINE),
    )
    QdrantAdapter(client, collection).ensure_indexes()
    for name in ("is_latest", "cur_from", "cur_to"):
        client.create_payload_index(collection, name, models.PayloadSchemaType.INTEGER)
    rng = np.random.default_rng(seed)
    per_doc = latency.REVISIONS * latency.UNITS_PER_REVISION
    batch: list[models.PointStruct] = []
    for i in range(units):
        doc, rest = divmod(i, per_doc)
        seq = 1 + rest // latency.UNITS_PER_REVISION
        vector = rng.standard_normal(latency.DIMS).astype(np.float32)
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


def main() -> None:
    url, units = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 100_000
    now = latency.NOW
    kinds: dict[str, models.Filter | None] = {
        "latest-only flag": models.Filter(
            must=[models.FieldCondition(key="is_latest", match=models.MatchValue(value=1))]
        ),
        "revcite current (seven conditions)": to_filter(filters.visible(now, now)),
        "two-condition current (exploratory)": models.Filter(
            must=[
                models.FieldCondition(key="cur_from", range=models.Range(lte=now)),
                models.FieldCondition(key="cur_to", range=models.Range(gt=now)),
            ]
        ),
    }
    client = QdrantClient(url=url, prefer_grpc=True, grpc_port=6334, timeout=300)
    collection = f"explore_{uuid.uuid4().hex[:6]}"
    try:
        build(client, collection, units, 20261203)
        latency.filters_to_compare = lambda: kinds  # measure() reads the filter kinds from here
        result = latency.repeated(client, collection, 300, 30, 20261203, 3)
    finally:
        client.delete_collection(collection)
        client.close()
    flag = result["latest-only flag"]
    overhead = {
        name: {q: values[f"{q}_ms"] / flag[f"{q}_ms"] - 1 for q in ("p50", "p95")}
        for name, values in result.items()
    }
    out = {"units": units, "server_filters": result, "overhead_vs_flag": overhead}
    target = (
        Path(__file__).resolve().parent / "results" / f"exploratory-current-filter-{units}.json"
    )
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    for name, values in result.items():
        over = overhead[name]
        print(
            f"{name:40} p50 {values['p50_ms']:.2f} ms ({100 * over['p50']:+.1f}%)  "
            f"p95 {values['p95_ms']:.2f} ms ({100 * over['p95']:+.1f}%)"
        )


if __name__ == "__main__":
    main()
