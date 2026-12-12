# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The systems of the M6 benchmark, on one in-memory store with exact search (ADR 0007).

- D0: document id only (a renamed file is a new document);
- D1: M5 behaviour: the file-name hint, accepting the first candidate;
- D2: text fingerprint only (L3);
- D3: layered without vectors (L1, L2, L3);
- D4: full layered detection (L1 to L4), automatic links plus pending links nobody reviews;
- D5: oracle links (ground truth), an upper bound;
- F0: the latest-only flag of M5 (B3), keyed by document id, for the filter comparison;
- D4, links off: D4 with automatic links off (revcite's default since the owner's review). Not
  registered: used by the follow-up run, ``bench/m6_followup.py``.

All revcite-based systems register a night batch in ``plan_batch`` order, so the systems differ
only in how they decide. The store keeps its time fields in arrays, so the vector probe of D4 can
evaluate "in force now" over every unit at once.
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, cast

import m6_data
import numpy as np
from embedder import DIM, Vector, embed
from m6_data import Chunk, Corpus, FileSpec

from revcite import (
    BatchFile,
    Decision,
    DetectorConfig,
    DuplicateLabel,
    Locator,
    ManualClock,
    Outcome,
    Plan,
    Registry,
    extract_identifiers,
    filters,
)
from revcite.clock import END, from_ms
from revcite.filters import And, Eq, Expr, Range
from revcite.hashing import content_id
from revcite.probe import Neighbour
from revcite.units import (
    DOC,
    REC_FROM,
    REC_TO,
    STATE,
    VAL_FROM,
    VAL_TO,
    VAL_TO_PREV,
    VAL_TO_REC,
)

K = 5
MODEL = "revcite-bench-hash-384"
"""Name of ``bench/embedder.py`` (hashed words and trigrams); not a trained model."""
_TIME_FIELDS = (REC_FROM, REC_TO, VAL_FROM, VAL_TO, VAL_TO_REC, VAL_TO_PREV)


class Embeddings:
    """Chunk vectors, computed once per distinct text and shared by every system."""

    def __init__(self) -> None:
        self._cache: dict[bytes, Vector] = {}
        self.computed = 0

    def get(self, text: str) -> Vector:
        key = hashlib.blake2b(text.encode(), digest_size=16).digest()
        vector = self._cache.get(key)
        if vector is None:
            vector = embed(text)
            self._cache[key] = vector
            self.computed += 1
        return vector


@dataclass(frozen=True)
class Hit:
    score: float
    payload: Mapping[str, object]

    @property
    def seq(self) -> int:
        return int(str(self.payload["gt_seq"]))


class ColumnStore:
    """Points with payloads, vectors in one matrix, revcite's time fields in arrays.

    Implements revcite's ``Adapter`` protocol, host search restricted to one family, and
    revcite's ``OverlapProbe`` protocol (exact search over every unit in force).
    """

    def __init__(self, name: str = "text") -> None:
        self.name = name
        self.retention: Literal["keep", "delete_on_supersede"] = "keep"
        self._ids: list[str] = []
        self._row: dict[str, int] = {}
        self.payloads: list[dict[str, object]] = []
        self._matrix = np.zeros((1024, DIM), dtype=np.float32)
        self._times = np.zeros((1024, len(_TIME_FIELDS)), dtype=np.int64)
        self._ready = np.zeros(1024, dtype=bool)
        self._alive = np.zeros(1024, dtype=bool)
        self._by_doc: dict[str, set[int]] = {}
        self._by_family: dict[str, set[int]] = {}
        self._by_host: dict[str, set[int]] = {}
        self.calls = 0
        self.probe_calls = 0

    # -- rows -------------------------------------------------------------------------------

    def _grow(self) -> None:
        size = len(self._matrix)
        if len(self._ids) < size:
            return
        self._matrix = np.vstack([self._matrix, np.zeros((size, DIM), dtype=np.float32)])
        self._times = np.vstack([self._times, np.zeros((size, len(_TIME_FIELDS)), np.int64)])
        self._ready = np.concatenate([self._ready, np.zeros(size, dtype=bool)])
        self._alive = np.concatenate([self._alive, np.zeros(size, dtype=bool)])

    def _sync(self, row: int) -> None:
        payload = self.payloads[row]
        for column, name in enumerate(_TIME_FIELDS):
            value = payload.get(name)
            self._times[row, column] = int(value) if isinstance(value, int) else END
        self._ready[row] = payload.get(STATE) == "ready"

    def _index(self, row: int, add: bool) -> None:
        payload = self.payloads[row]
        for index, name in ((self._by_doc, DOC), (self._by_family, "gt_family"),
                            (self._by_host, "host_id")):  # fmt: skip
            value = payload.get(name)
            if isinstance(value, str):
                bucket = index.setdefault(value, set())
                if add:
                    bucket.add(row)
                else:
                    bucket.discard(row)

    def upsert(self, points: Sequence[tuple[str, Vector, dict[str, object]]]) -> None:
        self.calls += 1
        for point_id, vector, payload in points:
            row = self._row.get(point_id)
            if row is None:
                self._grow()
                row = len(self._ids)
                self._ids.append(point_id)
                self.payloads.append({})
                self._row[point_id] = row
            else:
                self._index(row, add=False)
            self.payloads[row] = dict(payload)
            self._matrix[row] = vector
            self._alive[row] = True
            self._index(row, add=True)
            self._sync(row)

    def _candidates(self, where: Expr | None) -> list[int]:
        items = where.items if isinstance(where, And) else (where,) if where else ()
        for item in items:
            if isinstance(item, Eq) and item.field == DOC:
                return sorted(self._by_doc.get(str(item.value), set()))
            if isinstance(item, Eq) and item.field == "gt_family":
                return sorted(self._by_family.get(str(item.value), set()))
            if isinstance(item, Eq) and item.field == "host_id":
                return sorted(self._by_host.get(str(item.value), set()))
        return [row for row in range(len(self._ids)) if self._alive[row]]

    def _matching(self, where: Expr | None) -> list[int]:
        return [
            row
            for row in self._candidates(where)
            if self._alive[row] and (where is None or filters.matches(where, self.payloads[row]))
        ]

    # -- revcite's Adapter protocol ---------------------------------------------------------

    def ensure_indexes(self) -> None:
        """Nothing to index."""

    def count(self, where: Expr) -> int:
        return len(self._matching(where))

    def set_fields(self, where: Expr, fields: Mapping[str, str | int]) -> None:
        self.calls += 1
        for row in self._matching(where):
            self.payloads[row].update(fields)
            self._sync(row)

    def delete(self, where: Expr) -> None:
        self.calls += 1
        for row in self._matching(where):
            self._index(row, add=False)
            self._alive[row] = False

    def scan(self, where: Expr, fields: Sequence[str]) -> Iterator[dict[str, object]]:
        for row in self._matching(where):
            yield {"_id": self._ids[row], **{name: self.payloads[row].get(name) for name in fields}}

    # -- host search ------------------------------------------------------------------------

    def search(self, vector: Vector, where: Expr, k: int) -> list[Hit]:
        rows = self._matching(where)
        if not rows:
            return []
        scores = self._matrix[rows] @ vector
        order = np.argsort(-scores, kind="stable")[:k]
        return [Hit(float(scores[i]), self.payloads[rows[i]]) for i in order]

    # -- revcite's OverlapProbe protocol ----------------------------------------------------

    @property
    def model(self) -> str:
        return MODEL

    def _visible(self, r: int, v: int) -> np.ndarray:
        rec_from, rec_to, val_from, val_to, val_to_rec, val_to_prev = self._times.T
        end = np.where(val_to_rec <= r, val_to, val_to_prev)
        return (
            self._alive & self._ready & (rec_from <= r) & (r < rec_to) & (val_from <= v) & (v < end)
        )

    def neighbours(
        self, vectors: Sequence[Sequence[float]], where: Expr, limit: int
    ) -> list[list[Neighbour]]:
        """Exact search under revcite's "in force now" filter (one 'round trip')."""
        self.probe_calls += 1
        r, v = _times_of(where)
        mask = self._visible(r, v)[: len(self._ids)]
        rows = np.flatnonzero(mask)
        if not len(rows):
            return [[] for _ in vectors]
        queries = np.asarray(vectors, dtype=np.float32)
        norms = np.linalg.norm(queries, axis=1, keepdims=True)
        queries = (queries / np.where(norms == 0, 1, norms)).astype(np.float32)
        scores = self._matrix[rows] @ queries.T
        out: list[list[Neighbour]] = []
        take = min(limit, len(rows))
        for column in range(scores.shape[1]):
            part = np.argpartition(-scores[:, column], take - 1)[:take]
            best = part[np.argsort(-scores[part, column], kind="stable")]
            out.append(
                [
                    (str(self.payloads[rows[i]][DOC]), self._ids[rows[i]], float(scores[i, column]))
                    for i in best
                ]
            )
        return out


def _times_of(where: Expr) -> tuple[int, int]:
    """Recorded and valid time of a ``filters.visible(r, v)`` expression."""
    found: dict[str, int] = {}

    def walk(expr: Expr) -> None:
        if isinstance(expr, Range) and expr.lte is not None and expr.field in (REC_FROM, VAL_FROM):
            found[expr.field] = expr.lte
        elif isinstance(expr, And):
            for item in expr.items:
                walk(item)

    walk(where)
    return found[REC_FROM], found[VAL_FROM]


# -- the systems ----------------------------------------------------------------------------


@dataclass
class Outcome6:
    """What a system did with one file."""

    decision: str
    outcome: str
    linked_to: str | None = None
    """Document key an automatic link (or D1's hint, D5's oracle) filed the file under."""
    pending: tuple[str, ...] = ()
    registered: str | None = None
    """Document key the file's revision was registered under (None if skipped)."""
    reasons: tuple[str, ...] = ()
    candidates: tuple[dict[str, object], ...] = ()


@dataclass
class Prepared:
    """A file rendered once: text, chunks, bytes, vectors, identifiers."""

    spec: FileSpec
    text: str
    chunks: list[Chunk]
    data: bytes
    vectors: list[Vector]
    identifiers: dict[str, str]


def prepare(spec: FileSpec, embeddings: Embeddings) -> Prepared:
    text, chunks = m6_data.render(spec)
    return Prepared(
        spec=spec,
        text=text,
        chunks=chunks,
        data=m6_data.file_bytes(spec, text),
        vectors=[embeddings.get(chunk.text) for chunk in chunks],
        identifiers=extract_identifiers(text),
    )


class System:
    """A revcite registry on a column store; subclasses decide what a plan becomes."""

    name = "?"
    detect = True
    auto_link = True
    """Automatic links as registered in M6 (revcite's default became ``False`` after the run)."""
    use_probe = False
    skip_duplicates = True

    def __init__(self, corpus: Corpus, config: DetectorConfig | None = None) -> None:
        self.corpus = corpus
        self.config = config
        self.store = ColumnStore()
        self._folder = tempfile.TemporaryDirectory()
        self.clock = ManualClock(m6_data.T0)
        self.registry = Registry.open(
            Path(self._folder.name) / "registry",
            clock=self.clock,
            switch_delay_ms=2_000,
            detector=config or DetectorConfig(),
        )
        self.outcomes: dict[int, Outcome6] = {}
        self.family_of_doc: dict[str, int] = {}
        self.doc_of_family: dict[int, str] = {}
        self.fast = False

    def close(self) -> None:
        self.registry.close()
        self._folder.cleanup()

    # -- ingestion --------------------------------------------------------------------------

    def ingest_night(self, night: int, prepared: Sequence[Prepared]) -> None:
        released = m6_data.T0 + (night + 1) * m6_data.DAY + 2 * m6_data.HOUR
        self.clock.set(max(released, self.registry.now()))
        files = [
            BatchFile(
                doc_id=item.spec.doc_id,
                source=item.data,
                text=item.text,
                identifiers=item.identifiers or None,
                vectors=cast("list[list[float]]", item.vectors) if self.use_probe else None,
                modified_at=None if item.spec.time_hint is None else from_ms(item.spec.time_hint),
            )
            for item in prepared
        ]
        steps = self.registry.plan_batch(
            m6_data.NAMESPACE,
            files,
            probe=self.store if self.use_probe else None,
            detect=self.detect,
            auto_link=self.auto_link,
        )
        for step in steps:
            self.handle(prepared[step.position], step.plan)

    def handle(self, item: Prepared, plan: Plan) -> None:
        """Register a plan as the host would; record the outcome."""
        outcome = _outcome(plan)
        if plan.outcome == Outcome.DUPLICATE and self.skip_duplicates:
            self.outcomes[item.spec.file_id] = outcome
            return
        if plan.decision == Decision.IDENTICAL:
            self.outcomes[item.spec.file_id] = outcome
            return
        outcome.registered = self.write(item, plan)
        self.outcomes[item.spec.file_id] = outcome

    def write(self, item: Prepared, plan: Plan) -> str:
        """begin, write the chunks, commit; returns the document key."""
        try:
            txn = self.registry.begin(
                plan, item.data, [self.store], label=item.spec.rev_code, confirm=True
            )
        except DuplicateLabel:  # a wrong merge (D1) can reuse a label: keep the file anyway
            txn = self.registry.begin(plan, item.data, [self.store], confirm=True)
        points: list[tuple[str, Vector, dict[str, object]]] = []
        for chunk, vector in zip(item.chunks, item.vectors, strict=True):
            unit = txn.unit_payload(
                Locator(page=chunk.page, chunk=chunk.index),
                unit_hash=content_id(chunk.text.encode()),
            )
            payload: dict[str, object] = {
                "gt_family": str(item.spec.family),
                "gt_seq": item.spec.seq,
                "facts": dict(chunk.facts),
                "host_id": item.spec.doc_id,
                **unit.fields,
            }
            points.append((unit.unit_id, vector, payload))
        for start in range(0, len(points), 64):
            self.store.upsert(points[start : start + 64])
        txn.commit(wait=False)
        self.clock.advance(3_000)
        self.family_of_doc.setdefault(txn.doc_key, item.spec.family)
        self.doc_of_family.setdefault(item.spec.family, txn.doc_key)
        return txn.doc_key

    # -- questions --------------------------------------------------------------------------

    def version_filter(self, kind: str, at: int) -> Expr:
        if kind == "valid":
            return self.registry.filter(as_of=from_ms(at)).expr
        return self.registry.filter(fast=self.fast).expr

    def search(self, family: int, vector: Vector, kind: str, at: int) -> list[Hit]:
        where = filters.all_of(Eq("gt_family", str(family)), self.version_filter(kind, at))
        return self.store.search(vector, where, K)


def _outcome(plan: Plan) -> Outcome6:
    auto = plan.auto_link
    evidence = plan.evidence
    return Outcome6(
        decision=plan.decision.value,
        outcome=plan.outcome.value,
        linked_to=auto.doc_key if auto is not None else None,
        pending=tuple(link.doc_key for link in plan.links if link.state.value == "pending"),
        reasons=evidence.reasons if evidence is not None else (),
        candidates=tuple(c.to_dict(content=False) for c in evidence.candidates)
        if evidence is not None
        else (),
    )


class IdOnly(System):
    """D0: the baseline host behaviour: same document id only."""

    name = "D0 id only"
    detect = False
    skip_duplicates = False


class NameHint(System):
    """D1: M5 behaviour: accept the first file-name candidate (filed as its revision)."""

    name = "D1 name hint (M5)"
    detect = False
    skip_duplicates = False

    def handle(self, item: Prepared, plan: Plan) -> None:
        if plan.decision == Decision.NEW_DOCUMENT and plan.candidates:
            target = plan.candidates[0].doc_id
            replanned = self.registry.plan(m6_data.NAMESPACE, target, item.data, detect=False)
            outcome = _outcome(replanned)
            outcome.outcome = "new_revision"
            outcome.linked_to = replanned.doc_key
            outcome.registered = self.write(item, replanned)
            self.outcomes[item.spec.file_id] = outcome
            return
        super().handle(item, plan)


class TextOnly(System):
    """D2: the text fingerprint alone (L3)."""

    name = "D2 text fingerprint only"


class NoVectors(System):
    """D3: layered without vectors (L1, L2, L3)."""

    name = "D3 layered, no vectors"


class Layered(System):
    """D4: full layered detection (L1 to L4); nobody reviews pending links."""

    name = "D4 layered"
    use_probe = True


class LayeredOff(Layered):
    """D4 with automatic links off: every would-be link stays pending (post-hoc, not registered)."""

    name = "D4 layered, automatic links off"
    auto_link = False


class Oracle(System):
    """D5: files every revision under its family's document (ground truth)."""

    name = "D5 oracle"
    detect = False

    def ingest_night(self, night: int, prepared: Sequence[Prepared]) -> None:
        """The oracle knows the true order of the files."""
        released = m6_data.T0 + (night + 1) * m6_data.DAY + 2 * m6_data.HOUR
        self.clock.set(max(released, self.registry.now()))
        for item in sorted(prepared, key=lambda p: (p.spec.day, p.spec.file_id)):
            plan = self._plain_plan(item.spec.doc_id, item)
            self.handle(item, plan)

    def _plain_plan(self, doc_id: str, item: Prepared) -> Plan:
        """A plan without detection that still stores the fingerprint and identifiers."""
        return self.registry.plan(
            m6_data.NAMESPACE,
            doc_id,
            item.data,
            text=item.text,
            identifiers=item.identifiers or None,
            detect=False,
        )

    def handle(self, item: Prepared, plan: Plan) -> None:
        spec = item.spec
        if spec.kind in ("duplicate-bytes", "duplicate-text"):
            self.outcomes[spec.file_id] = Outcome6("duplicate_of", "duplicate")
            return
        home = self.doc_of_family.get(spec.family)
        if home is not None and plan.doc_key != home:
            document = self.registry._store.get_document(home)
            assert document is not None
            assert document.doc_id is not None
            plan = self._plain_plan(document.doc_id, item)
            outcome = _outcome(plan)
            outcome.outcome = "new_revision"
            outcome.linked_to = home
            if plan.decision == Decision.IDENTICAL:
                self.outcomes[spec.file_id] = outcome
                return
            outcome.registered = self.write(item, plan)
            self.outcomes[spec.file_id] = outcome
            return
        super().handle(item, plan)


class LatestFlag:
    """F0: M5's latest-only flag, keyed by document id (no revcite)."""

    name = "F0 latest-only flag"

    def __init__(self, corpus: Corpus) -> None:
        self.corpus = corpus
        self.store = ColumnStore()
        self.seen: dict[str, int] = {}

    def ingest_night(self, night: int, prepared: Sequence[Prepared]) -> None:
        del night
        order = sorted(prepared, key=lambda p: (p.spec.time_hint or END, p.spec.file_id))
        for item in order:
            spec = item.spec
            stamp = self.seen.get(spec.doc_id, 0) + 1
            self.seen[spec.doc_id] = stamp
            points = [
                (
                    f"{spec.doc_id}@{stamp}#{chunk.index}",
                    vector,
                    {
                        "gt_family": str(spec.family),
                        "gt_seq": spec.seq,
                        "facts": dict(chunk.facts),
                        "host_id": spec.doc_id,
                        "stamp": stamp,
                        "is_latest": 1,
                    },
                )
                for chunk, vector in zip(item.chunks, item.vectors, strict=True)
            ]
            self.store.upsert(points)
            older = filters.all_of(Eq("host_id", spec.doc_id), Range("stamp", lt=stamp))
            self.store.set_fields(older, {"is_latest": 0})

    def search(self, family: int, vector: Vector, kind: str, at: int) -> list[Hit]:
        del kind, at
        where = filters.all_of(Eq("gt_family", str(family)), Eq("is_latest", 1))
        return self.store.search(vector, where, K)

    def close(self) -> None:
        """Nothing to close."""


def build(corpus: Corpus, configs: Mapping[str, DetectorConfig]) -> list[System]:
    """D0 to D5 with the calibrated configurations of D2, D3 and D4."""
    return [
        IdOnly(corpus),
        NameHint(corpus),
        TextOnly(corpus, configs["D2"]),
        NoVectors(corpus, configs["D3"]),
        Layered(corpus, configs["D4"]),
        Oracle(corpus),
    ]


@dataclass
class Run:
    """One pass of a corpus through some systems."""

    corpus: Corpus
    systems: list[System]
    baseline: LatestFlag | None = None
    embeddings: Embeddings = field(default_factory=Embeddings)

    def ingest(self) -> None:
        for night in range(len(self.corpus.nights)):
            prepared = [prepare(spec, self.embeddings) for spec in self.corpus.night_files(night)]
            for system in self.systems:
                system.ingest_night(night, prepared)
            if self.baseline is not None:
                self.baseline.ingest_night(night, prepared)
        for system in self.systems:
            system.clock.set(max(self.corpus.now, system.registry.now()))
