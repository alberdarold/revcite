# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Speed of revision detection and of the "in force now" filters on a Qdrant server (M6).

One gRPC client for the whole run. Measured, as fixed in PREREGISTRATION-M6.md:

- detection overhead: ``extract_identifiers`` plus ``plan()`` with all layers (fingerprint,
  identifiers, one probe call on the server) for new 20-page and 200-page documents, with 1,000 and
  then 10,000 live documents registered; 20 documents per setting (half of them start with the
  text of a live document), each timed once;
- probe round trips per planned document;
- added query latency of the version filters F0 (latest-only flag), F1 (revcite's full current
  filter) and F2 (two-field current filter) against no filter, on a 100,000-unit collection:
  30 warm-up queries, then 300 interleaved rounds, five repetitions;
- registry size, and host sockets in TIME_WAIT before and after.

Usage: ``python bench/m6_speed.py --qdrant-url http://127.0.0.1:6333`` (writes
``bench/results/m6-speed.json``).
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import latency
import m6_data
import numpy as np
from embedder import DIM, embed
from explore_current_filter import _payload as current_payload
from m6_systems import MODEL
from qdrant_client import QdrantClient, models

from revcite import Locator, ManualClock, Registry, extract_identifiers, filters
from revcite.adapters.qdrant import QdrantAdapter, QdrantProbe, to_filter

NS = "speed"
SAMPLES = 20
LIVE_PAGES = 3
HERE = Path(__file__).resolve().parent


def _document(
    rng: random.Random, pages: int, number: str, prefix: str = ""
) -> tuple[str, list[str]]:
    """A specification of ``pages`` pages: its text and its chunks (about 150 words each)."""
    topic = rng.choice(list(m6_data._TOPICS))
    product = f"{rng.choice('PVKMTXR')}-{rng.randint(10, 990)}"
    writer = m6_data._Writer(random.Random(rng.random()), topic, product, iter(range(10**9)))
    content = writer.document(pages)
    blocks = [block.text for block in content.blocks]
    header = f"Document No.: {number}   Revision: A\n"
    chunks: list[str] = []
    current: list[str] = []
    words = 0
    for text in blocks:
        current.append(text)
        words += len(text.split())
        if words >= m6_data.CHUNK_WORDS:
            chunks.append("\n".join(current))
            current, words = [], 0
    if current:
        chunks.append("\n".join(current))
    body = "\n".join(blocks)
    return header + (prefix + "\n" if prefix else "") + body, chunks


def load_live(
    reg: Registry, clock: ManualClock, adapter: QdrantAdapter, client: QdrantClient, count: int,
    start: int, rng: random.Random, texts: dict[str, str],
) -> None:  # fmt: skip
    """Register ``count`` live documents of three pages through begin, upsert and commit."""
    for index in range(start, start + count):
        doc_id = f"live/doc-{index:05d}.pdf"
        text, chunks = _document(rng, LIVE_PAGES, f"LIV-SPC-{index:05d}")
        texts[doc_id] = text
        vectors = [embed(chunk) for chunk in chunks]
        plan = reg.plan(NS, doc_id, text.encode(), text=text, detect=False,
                        identifiers=extract_identifiers(text))  # fmt: skip
        txn = reg.begin(plan, text.encode(), [adapter], label="A")
        points = []
        for number, vector in enumerate(vectors):
            unit = txn.unit_payload(Locator(chunk=number))
            points.append(
                models.PointStruct(
                    id=unit.unit_id, vector=vector.tolist(), payload=dict(unit.fields)
                )
            )
        client.upsert(adapter.collection, points=points, wait=True)
        txn.commit(wait=False)
        clock.advance(3_000)


def detection_samples(
    reg: Registry, probe: QdrantProbe, pages: int, rng: random.Random, texts: dict[str, str],
    live: int,
) -> dict[str, Any]:  # fmt: skip
    totals: list[float] = []
    calls: list[int] = []
    for sample in range(SAMPLES):
        prefix = texts[f"live/doc-{rng.randrange(live):05d}.pdf"] if sample % 2 == 0 else ""
        text, chunks = _document(rng, pages, f"NEW-SPC-{uuid.uuid4().hex[:6].upper()}", prefix)
        vectors = [embed(chunk).tolist() for chunk in chunks]
        data = text.encode()
        before = probe.calls
        started = time.perf_counter()
        reg.plan(NS, f"incoming/{uuid.uuid4().hex}.pdf", data, text=text,
                 identifiers=extract_identifiers(text), vectors=vectors, probe=probe,
                 auto_link=True)  # fmt: skip
        totals.append((time.perf_counter() - started) * 1000)
        calls.append(probe.calls - before)
    per_page = sorted(total / pages for total in totals)
    ordered = sorted(totals)
    return {
        "pages": pages,
        "live": live,
        "samples": SAMPLES,
        "plan_p50_ms": statistics.median(ordered),
        "plan_p95_ms": ordered[round(0.95 * len(ordered)) - 1],
        "page_p50_ms": statistics.median(per_page),
        "page_p95_ms": per_page[round(0.95 * len(per_page)) - 1],
        "probe_calls_max": max(calls),
    }


def filter_latency(client: QdrantClient, units: int, repeats: int) -> list[dict[str, Any]]:
    collection = f"m6_filters_{uuid.uuid4().hex[:6]}"
    client.create_collection(
        collection,
        vectors_config=models.VectorParams(size=latency.DIMS, distance=models.Distance.COSINE),
    )
    QdrantAdapter(client, collection).ensure_indexes()
    client.create_payload_index(collection, "is_latest", models.PayloadSchemaType.INTEGER)
    rng = np.random.default_rng(20261204)
    per_doc = latency.REVISIONS * latency.UNITS_PER_REVISION
    batch: list[models.PointStruct] = []
    for i in range(units):
        doc, rest = divmod(i, per_doc)
        seq = 1 + rest // latency.UNITS_PER_REVISION
        vector = rng.standard_normal(latency.DIMS).astype(np.float32)
        vector /= np.linalg.norm(vector)
        payload = current_payload(doc, seq)
        payload["rc_cur_from"] = payload.pop("cur_from")
        payload["rc_cur_to"] = payload.pop("cur_to")
        batch.append(
            models.PointStruct(id=str(uuid.uuid4()), vector=vector.tolist(), payload=payload)
        )
        if len(batch) == 1000:
            client.upsert(collection, points=batch, wait=True)
            batch = []
    if batch:
        client.upsert(collection, points=batch, wait=True)
    while client.get_collection(collection).status != models.CollectionStatus.GREEN:
        time.sleep(0.5)
    now = latency.NOW
    kinds = {
        "no filter": None,
        "F0 latest-only flag": models.Filter(
            must=[models.FieldCondition(key="is_latest", match=models.MatchValue(value=1))]
        ),
        "F1 revcite current (full)": to_filter(filters.visible(now, now)),
        "F2 revcite current (two fields)": to_filter(filters.in_force_now(now)),
    }
    try:
        latency.filters_to_compare = lambda: kinds  # measure() reads the filter kinds from here
        result = latency.repeated(client, collection, 300, 30, 20261204, repeats)
    finally:
        client.delete_collection(collection)
    base = result["no filter"]
    rows = []
    for name, values in result.items():
        if name == "no filter":
            continue
        rows.append({
            "filter": name,
            "key": name.split()[0],
            "units": units,
            "p50_ms": values["p50_ms"],
            "p95_ms": values["p95_ms"],
            "none_p50_ms": base["p50_ms"],
            "none_p95_ms": base["p95_ms"],
            "added_p50_ms": values["p50_ms"] - base["p50_ms"],
            "added_p95_ms": values["p95_ms"] - base["p95_ms"],
            "samples": values["n"],
        })  # fmt: skip
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="M6 speed on a Qdrant server")
    parser.add_argument("--qdrant-url", default="http://127.0.0.1:6333")
    parser.add_argument("--units", type=int, default=100_000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--live", type=int, default=10_000)
    args = parser.parse_args()
    before = latency.time_wait_sockets()
    client = QdrantClient(url=args.qdrant_url, prefer_grpc=True, grpc_port=6334, timeout=300)
    started = time.perf_counter()
    out: dict[str, Any] = {"server": client.info().version}
    rng = random.Random(20261204)
    collection = f"m6_live_{uuid.uuid4().hex[:6]}"
    client.create_collection(
        collection, vectors_config=models.VectorParams(size=DIM, distance=models.Distance.COSINE)
    )
    adapter = QdrantAdapter(client, collection, name="text")
    probe = QdrantProbe(client, collection, model=MODEL, name="text")
    clock = ManualClock(m6_data.T0)
    texts: dict[str, str] = {}
    with (
        tempfile.TemporaryDirectory() as folder,
        Registry.open(Path(folder) / "registry", clock=clock, switch_delay_ms=2_000) as reg,
    ):
        try:
            detection: list[dict[str, Any]] = []
            loaded = 0
            for live in (1_000, args.live):
                load_live(reg, clock, adapter, client, live - loaded, loaded, rng, texts)
                loaded = live
                while client.get_collection(collection).status != models.CollectionStatus.GREEN:
                    time.sleep(0.5)
                for pages in (20, 200):
                    detection.append(detection_samples(reg, probe, pages, rng, texts, live))
                    print(detection[-1], flush=True)
            out["detection"] = detection
            database = Path(folder) / "registry" / "registry.sqlite"
            out["memory"] = (
                f"registry file {database.stat().st_size / 1e6:.1f} MB for {loaded} documents "
                f"({database.stat().st_size / loaded / 1e3:.1f} kB each, including the WAL-free "
                "main file only); a fingerprint is 128 x 8 bytes plus 32 lookup rows"
            )
        finally:
            client.delete_collection(collection)
        out["filters"] = filter_latency(client, args.units, args.repeats)
        for row in out["filters"]:
            print(row, flush=True)
    client.close()
    out["time_wait"] = {"before": before, "after": latency.time_wait_sockets()}
    out["setup"] = (
        f"Qdrant {out['server']}, single node in Docker on this Mac, one gRPC client for the whole "
        f"run; live documents of {LIVE_PAGES} pages; {SAMPLES} planned documents per setting; "
        f"filters on {args.units:,} units, 30 warm-up queries and 300 interleaved rounds, "
        f"{args.repeats} repetitions (medians of p50 and p95)."
    )
    out["seconds"] = round(time.perf_counter() - started, 1)
    target = HERE / "results" / "m6-speed.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {target} in {out['seconds']} s; TIME_WAIT {out['time_wait']}")


if __name__ == "__main__":
    main()
