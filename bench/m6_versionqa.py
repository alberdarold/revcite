# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Secondary M6 check on real text: VersionQA-Software (pre-registered, not part of any verdict).

Data: https://huggingface.co/datasets/VersionRAG/VersionQA-Software (revision 6b76a11a), questions
and chunking under CC BY 4.0, corpus text under the licences in its LICENSES.md. The local copy
in ``bench/data/`` is gitignored and never redistributed; this script writes metrics only.

The 882 files are versions of 50 documents (software documentation and changelogs). Every
version arrives under its own file path, the versions of a document in version order, one rank
per night. Ground truth: a version is a revision of its document's previous version. There are
no gold versions for the questions, so the end-to-end part reports only version mixing (the
top 5 hold two or more versions of one document) and the share of hits from each document's newest
version.

Usage: ``python bench/m6_versionqa.py`` (writes ``bench/results/m6-versionqa.json``).
"""

from __future__ import annotations

import csv
import json
import re
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pyarrow.parquet as pq  # type: ignore[import-untyped, import-not-found, unused-ignore]
from m6_configs import CONFIGS
from m6_systems import ColumnStore, Embeddings

from revcite import BatchFile, Locator, ManualClock, Outcome, Registry, filters
from revcite.clock import from_ms
from revcite.filters import Eq
from revcite.hashing import content_id

DATA = Path(__file__).resolve().parent / "data" / "VersionQA-Software"
NS = "versionqa"
T0 = 1_767_225_600_000
DAY = 86_400_000


@dataclass(frozen=True)
class Version:
    path: str
    document: str
    doc_type: str
    rank: int
    chunks: tuple[str, ...]

    @property
    def text(self) -> str:
        return "\n".join(self.chunks)


def _key(raw: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", raw)) or (0,)


def load() -> list[Version]:
    rows = pq.read_table(DATA / "chunks" / "chunks.parquet").to_pylist()
    files: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in rows:
        files[str(row["file_path"])].append(row)
    by_doc: dict[str, list[tuple[tuple[int, ...], str]]] = defaultdict(list)
    for path, chunks in files.items():
        by_doc[str(chunks[0]["document"])].append((_key(str(chunks[0]["version_raw"])), path))
    out: list[Version] = []
    for document, versions in by_doc.items():
        for rank, (_, path) in enumerate(sorted(versions)):
            chunks = sorted(files[path], key=lambda r: int(str(r["chunk_index"])))
            out.append(
                Version(
                    path,
                    document,
                    str(chunks[0]["doc_type"]),
                    rank,
                    tuple(str(c["text"]) for c in chunks),
                )
            )
    return out


def run_system(
    name: str, versions: list[Version], embeddings: Embeddings, *, auto_link: bool = True
) -> dict[str, object]:
    """One system over every version; ``auto_link=False`` only in the follow-up run."""
    config = CONFIGS.get(name)
    use_probe = name == "D4"
    store = ColumnStore()
    clock = ManualClock(T0)
    outcomes: dict[str, tuple[str, str | None, tuple[str, ...]]] = {}
    family_of: dict[str, str] = {}
    with (
        tempfile.TemporaryDirectory() as folder,
        Registry.open(
            Path(folder) / "r", clock=clock, switch_delay_ms=2_000, detector=config
        ) as reg,
    ):
        for rank in range(max(v.rank for v in versions) + 1):
            clock.set(max(T0 + (rank + 1) * DAY, reg.now()))
            night = [v for v in versions if v.rank == rank]
            files = [
                BatchFile(
                    v.path,
                    v.text.encode(),
                    text=v.text,
                    vectors=cast("list[list[float]]", [embeddings.get(c) for c in v.chunks])
                    if use_probe
                    else None,
                    modified_at=from_ms(T0 + rank * DAY),
                )
                for v in night
            ]
            for step in reg.plan_batch(NS, files, probe=store if use_probe else None,
                                       detect=name != "D0", auto_link=auto_link):  # fmt: skip
                plan = step.plan
                version = night[step.position]
                auto = plan.auto_link
                outcomes[version.path] = (
                    plan.outcome.value,
                    auto.doc_key if auto else None,
                    tuple(link.doc_key for link in plan.links if link.state.value == "pending"),
                )
                if plan.outcome == Outcome.DUPLICATE:
                    continue
                txn = reg.begin(plan, version.text.encode(), [store], confirm=True)
                points = []
                for index, chunk in enumerate(version.chunks):
                    unit = txn.unit_payload(
                        Locator(chunk=index), unit_hash=content_id(chunk.encode())
                    )
                    payload: dict[str, object] = {"document": version.document,
                                                  "rank": version.rank, **unit.fields}  # fmt: skip
                    points.append((unit.unit_id, embeddings.get(chunk), payload))
                store.upsert(points)
                txn.commit(wait=False)
                clock.advance(3_000)
                family_of.setdefault(txn.doc_key, version.document)
        clock.set(max(T0 + 400 * DAY, reg.now()))
        tallies: dict[str, Counter[str]] = defaultdict(Counter)
        for version in versions:
            outcome, linked, pending = outcomes[version.path]
            group = (
                f"{version.doc_type}, {'first version' if version.rank == 0 else 'later version'}"
            )
            if outcome == "new_revision" and linked is not None:
                result = (
                    "linked-right" if family_of.get(linked) == version.document else "linked-wrong"
                )
            elif outcome == "unsure":
                result = (
                    "unsure-right"
                    if version.document in {family_of.get(p) for p in pending}
                    else "unsure-other"
                )
            else:
                result = outcome
            tallies[group][result] += 1
        newest = {v.document: v.rank for v in versions}
        for v in versions:
            newest[v.document] = max(newest[v.document], v.rank)
        mixing = asked = 0
        newest_share = 0.0
        where = reg.filter().expr
        with (DATA / "evaluation" / "evaluation_set.csv").open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                hits = store.search(
                    embeddings.get(row["Question"]), filters.all_of(where, Eq("rc_ns", NS)), 5
                )
                asked += 1
                per_doc: dict[str, set[int]] = defaultdict(set)
                for hit in hits:
                    per_doc[str(hit.payload["document"])].add(int(str(hit.payload["rank"])))
                mixing += any(len(ranks) > 1 for ranks in per_doc.values())
                newest_share += sum(
                    1
                    for hit in hits
                    if int(str(hit.payload["rank"])) == newest[str(hit.payload["document"])]
                ) / max(1, len(hits))
    return {
        "detection": {group: dict(counter) for group, counter in sorted(tallies.items())},
        "questions": asked,
        "version_mixing_rate": mixing / asked if asked else None,
        "newest_version_share_of_hits": newest_share / asked if asked else None,
    }


def main() -> None:
    versions = load()
    embeddings = Embeddings()
    out: dict[str, object] = {
        "dataset": "VersionRAG/VersionQA-Software, revision 6b76a11a2337597adf555c2d953a0432b0d17634",
        "files": len(versions),
        "documents": len({v.document for v in versions}),
    }
    for name in ("D0", "D2", "D3", "D4"):
        out[name] = run_system(name, versions, embeddings)
        print(name, json.dumps(out[name])[:400], flush=True)
    target = Path(__file__).resolve().parent / "results" / "m6-versionqa.json"
    target.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
