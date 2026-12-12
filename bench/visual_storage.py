# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Measure what one more revision costs in a page-image (multi-vector) collection.

revcite gives every revision its own points, so an unchanged page is embedded and stored again
in each revision. This script inserts the same number of pages for several revisions into a
multi-vector collection (late-interaction embeddings, for example 1,030 patch vectors of 128
dimensions per page) and reports the raw vector bytes per revision. With ``--container`` it also
reports the growth of Qdrant's storage folder on disk, measured with ``du`` inside the container.

Usage::

    uv run python bench/visual_storage.py http://127.0.0.1:6333 --container revcite-qdrant-test
"""

from __future__ import annotations

import argparse
import random
import subprocess
import uuid

from qdrant_client import QdrantClient, models


def _disk_kib(container: str) -> int:
    result = subprocess.run(
        ["docker", "exec", container, "du", "-sk", "/qdrant/storage"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return int(result.stdout.split()[0])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("url", help="Qdrant URL, for example http://127.0.0.1:6333")
    parser.add_argument("--pages", type=int, default=20)
    parser.add_argument("--vectors", type=int, default=1030, help="vectors per page")
    parser.add_argument("--dims", type=int, default=128)
    parser.add_argument("--revisions", type=int, default=3)
    parser.add_argument("--container", help="Docker container running Qdrant, to measure disk")
    args = parser.parse_args()

    client = QdrantClient(url=args.url, timeout=120)
    collection = f"visual_storage_{uuid.uuid4().hex[:8]}"
    client.create_collection(
        collection,
        vectors_config={
            "pages": models.VectorParams(
                size=args.dims,
                distance=models.Distance.COSINE,
                multivector_config=models.MultiVectorConfig(
                    comparator=models.MultiVectorComparator.MAX_SIM
                ),
            )
        },
    )
    rng = random.Random(1)
    raw = args.pages * args.vectors * args.dims * 4
    print(
        f"{args.pages} pages per revision, {args.vectors} vectors x {args.dims} dims per page, "
        f"float32: {raw / 2**20:.1f} MiB of raw vectors per revision"
    )
    try:
        start = _disk_kib(args.container) if args.container else None
        previous = start
        for revision in range(1, args.revisions + 1):
            for page in range(args.pages):
                vectors = [[rng.random() for _ in range(args.dims)] for _ in range(args.vectors)]
                client.upsert(
                    collection,
                    points=[
                        models.PointStruct(
                            id=str(uuid.uuid4()),
                            vector={"pages": vectors},
                            payload={"rc_seq": revision, "page": page + 1},
                        )
                    ],
                    wait=True,
                )
            line = f"revision {revision}: {client.count(collection).count} points in the collection"
            if args.container and previous is not None:
                now = _disk_kib(args.container)
                grown, total = (now - previous) / 1024, (now - (start or 0)) / 1024
                line += f"; disk +{grown:.1f} MiB (total {total:.1f} MiB)"
                previous = now
            print(line)
    finally:
        client.delete_collection(collection)
        client.close()


if __name__ == "__main__":
    main()
