# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The systems compared, on one in-memory vector store with exact search (benchmark plan).

All systems use the same embeddings, the same store and the same filter evaluation
(:func:`revcite.filters.matches`, which the conformance suite proves equal to Qdrant's), so the
differences come only from how each system handles versions:

- B0: naive overwrite (deterministic ids per chunk, no deletes);
- B1: wipe, then re-index;
- B2: keep all revisions, no filter;
- B3: latest-only flag, flipped after the new revision is written;
- R: revcite (safe replace, filters); R-noaccept ignores revcite's "possible revision of" hint.
"""

from __future__ import annotations

import json
import tempfile
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
from embedder import Vector, embed
from workload import NAMESPACE, Document, Revision

from revcite import Decision, Locator, ManualClock, Registry, filters
from revcite.clock import from_ms
from revcite.filters import Eq, Expr
from revcite.hashing import content_id

BATCH = 8
"""Points per write call: the host writes a revision in several calls, as real pipelines do."""


class InjectedFailure(Exception):
    """A write fails part-way (scenario S4)."""


@dataclass(frozen=True)
class Hit:
    score: float
    payload: Mapping[str, object]

    @property
    def seq(self) -> int:
        return int(str(self.payload["gt_seq"]))


class Store:
    """Points in memory with exact cosine search; also revcite's ``Adapter``."""

    def __init__(self, name: str = "text") -> None:
        self.name = name
        self.retention: Literal["keep", "delete_on_supersede"] = "keep"
        self.points: dict[str, tuple[Vector, dict[str, object]]] = {}
        self._by_number: dict[str, set[str]] = {}
        self._by_key: dict[str, set[str]] = {}
        self.cost: Counter[str] = Counter()
        self.on_op: Callable[[], None] | None = None
        self.fail_after: int | None = None
        """Raise :class:`InjectedFailure` once this many more host writes have happened."""

    # -- bookkeeping ------------------------------------------------------------------------

    def _index(self, point_id: str, payload: Mapping[str, object], add: bool) -> None:
        for index, field in ((self._by_number, "doc_number"), (self._by_key, "rc_doc")):
            value = payload.get(field)
            if isinstance(value, str):
                bucket = index.setdefault(value, set())
                if add:
                    bucket.add(point_id)
                else:
                    bucket.discard(point_id)

    def _candidates(self, where: Expr | None) -> Iterator[str]:
        items = where.items if isinstance(where, filters.And) else (where,) if where else ()
        for item in items:
            if isinstance(item, Eq) and item.field == "doc_number":
                return iter(sorted(self._by_number.get(str(item.value), set())))
            if isinstance(item, Eq) and item.field == "rc_doc":
                return iter(sorted(self._by_key.get(str(item.value), set())))
        return iter(list(self.points))

    def _matching(self, where: Expr | None) -> list[str]:
        return [
            pid
            for pid in self._candidates(where)
            if pid in self.points and (where is None or filters.matches(where, self.points[pid][1]))
        ]

    def _done(self) -> None:
        if self.on_op is not None:
            self.on_op()

    # -- host writes -------------------------------------------------------------------------

    def upsert(self, points: Sequence[tuple[str, Vector, dict[str, object]]]) -> None:
        if self.fail_after is not None:
            if self.fail_after <= 0:
                raise InjectedFailure("the store went away")
            self.fail_after -= 1
        for point_id, vector, payload in points:
            if point_id in self.points:
                self._index(point_id, self.points[point_id][1], add=False)
            self.points[point_id] = (vector, dict(payload))
            self._index(point_id, payload, add=True)
            self.cost["payload_bytes"] += len(json.dumps(payload, default=str))
        self.cost["calls"] += 1
        self.cost["written"] += len(points)
        self._done()

    # -- revcite's Adapter protocol ----------------------------------------------------------

    def ensure_indexes(self) -> None:
        """Nothing to index."""

    def count(self, where: Expr) -> int:
        return len(self._matching(where))

    def set_fields(self, where: Expr, fields: Mapping[str, str | int]) -> None:
        matched = self._matching(where)
        for pid in matched:
            self.points[pid][1].update(fields)
        self.cost["calls"] += 1
        self.cost["updated"] += len(matched)
        self.cost["payload_bytes"] += len(json.dumps(dict(fields))) * len(matched)
        self._done()

    def delete(self, where: Expr) -> None:
        matched = self._matching(where)
        for pid in matched:
            self._index(pid, self.points[pid][1], add=False)
            del self.points[pid]
        self.cost["calls"] += 1
        self.cost["deleted"] += len(matched)
        self._done()

    def scan(self, where: Expr, fields: Sequence[str]) -> Iterator[dict[str, object]]:
        for pid in self._matching(where):
            payload = self.points[pid][1]
            yield {"_id": pid, **{name: payload.get(name) for name in fields}}

    # -- search ------------------------------------------------------------------------------

    def search(self, vector: Vector, where: Expr, k: int) -> list[Hit]:
        ids = self._matching(where)
        if not ids:
            return []
        matrix = np.stack([self.points[pid][0] for pid in ids])
        scores = matrix @ vector
        order = np.argsort(-scores, kind="stable")[:k]
        return [Hit(float(scores[i]), self.points[ids[i]][1]) for i in order]


def host_payload(doc: Document, rev: Revision, chunk_index: int) -> dict[str, object]:
    chunk = rev.chunks[chunk_index]
    return {
        "doc_number": doc.number,
        "doc_id": rev.host_id,
        "gt_seq": rev.seq,
        "label": rev.label,
        "subject": chunk.subject or "",
        "value": chunk.value or "",
        "text": chunk.text,
    }


class System:
    """Common interface: ingest and withdraw in time order, then answer queries."""

    name = "?"

    def __init__(self) -> None:
        self.store = Store()
        self.updates = 0

    def release(self, doc: Document, rev: Revision, at: int) -> None:
        raise NotImplementedError

    def withdraw(self, doc: Document, at: int) -> None:
        raise NotImplementedError

    def version_filter(
        self, kind: str, number: str, at: int, revision: Revision | None
    ) -> Expr | None:
        """The version condition for a question (None: no condition)."""
        return None

    def search(
        self, number: str, text: str, kind: str, at: int, revision: Revision | None, k: int
    ) -> list[Hit]:
        where: Expr = Eq("doc_number", number)
        extra = self.version_filter(kind, number, at, revision)
        if extra is not None:
            where = filters.all_of(where, extra)
        return self.store.search(embed(text), where, k)

    def changes(self, doc: Document, old: Revision, new: Revision) -> set[str] | None:
        """Subjects changed between two revisions, or None if the system cannot tell."""
        return None

    def visible_now(self, number: str, now: int) -> Counter[int]:
        """Points of the document a current question could see, per ground-truth revision."""
        where: Expr = Eq("doc_number", number)
        extra = self.version_filter("current", number, now, None)
        if extra is not None:
            where = filters.all_of(where, extra)
        return Counter(int(str(p["gt_seq"])) for p in self.store.scan(where, ["gt_seq"]))

    def _write(self, points: list[tuple[str, Vector, dict[str, object]]]) -> None:
        for start in range(0, len(points), BATCH):
            self.store.upsert(points[start : start + BATCH])


class NaiveOverwrite(System):
    """B0: upsert with ids from (document, chunk position); no deletes, no history."""

    name = "B0 naive overwrite"

    def release(self, doc: Document, rev: Revision, at: int) -> None:
        self.updates += 1
        self._write(
            [
                (f"{rev.host_id}#{i}", embed(chunk.text), host_payload(doc, rev, i))
                for i, chunk in enumerate(rev.chunks)
            ]
        )

    def withdraw(self, doc: Document, at: int) -> None:
        self.store.delete(Eq("doc_number", doc.number))


class WipeReindex(System):
    """B1: delete the document's points, then write the new revision."""

    name = "B1 wipe and re-index"

    def release(self, doc: Document, rev: Revision, at: int) -> None:
        self.updates += 1
        self.store.delete(Eq("doc_id", rev.host_id))
        self._write(
            [
                (f"{rev.host_id}#{i}", embed(chunk.text), host_payload(doc, rev, i))
                for i, chunk in enumerate(rev.chunks)
            ]
        )

    def withdraw(self, doc: Document, at: int) -> None:
        self.store.delete(Eq("doc_number", doc.number))


class KeepAll(System):
    """B2: every revision indexed, nothing filtered."""

    name = "B2 keep all"

    def release(self, doc: Document, rev: Revision, at: int) -> None:
        self.updates += 1
        self._write(
            [
                (f"{rev.host_id}@{rev.seq}#{i}", embed(chunk.text), host_payload(doc, rev, i))
                for i, chunk in enumerate(rev.chunks)
            ]
        )

    def withdraw(self, doc: Document, at: int) -> None:
        """Keeps everything."""

    def version_filter(
        self, kind: str, number: str, at: int, revision: Revision | None
    ) -> Expr | None:
        return Eq("label", revision.label) if kind == "revision" and revision else None

    def changes(self, doc: Document, old: Revision, new: Revision) -> set[str] | None:
        return _set_diff(self.store, doc.number, old.label, new.label)


class LatestFlag(KeepAll):
    """B3: write the new revision as latest, then clear the flag on the older ones."""

    name = "B3 latest-only flag"

    def release(self, doc: Document, rev: Revision, at: int) -> None:
        self.updates += 1
        points = []
        for i, chunk in enumerate(rev.chunks):
            payload = {**host_payload(doc, rev, i), "is_latest": 1}
            points.append((f"{rev.host_id}@{rev.seq}#{i}", embed(chunk.text), payload))
        self._write(points)
        older: list[Expr] = [
            Eq("doc_id", rev.host_id),
            Eq("is_latest", 1),
            filters.Range("gt_seq", lt=rev.seq),
        ]
        self.store.set_fields(filters.all_of(*older), {"is_latest": 0})

    def withdraw(self, doc: Document, at: int) -> None:
        self.store.set_fields(Eq("doc_number", doc.number), {"is_latest": 0})

    def version_filter(
        self, kind: str, number: str, at: int, revision: Revision | None
    ) -> Expr | None:
        if kind == "revision" and revision is not None:
            return Eq("label", revision.label)
        return Eq("is_latest", 1)


def _set_diff(store: Store, number: str, old_label: str, new_label: str) -> set[str] | None:
    """What a host can do with labels but no change layer: compare the two chunk sets."""

    def texts(label: str) -> dict[str, str]:
        where = filters.all_of(Eq("doc_number", number), Eq("label", label))
        return {str(p["text"]): str(p["subject"]) for p in store.scan(where, ["text", "subject"])}

    old, new = texts(old_label), texts(new_label)
    if not old or not new:
        return None
    differing = (old.keys() - new.keys()) | (new.keys() - old.keys())
    return {old.get(text) or new.get(text) or "" for text in differing} - {""}


class Revcite(System):
    """R: revcite's registry, safe replace and filters, on the same store."""

    def __init__(self, *, accept_hints: bool = True) -> None:
        super().__init__()
        self.name = "R revcite" if accept_hints else "R revcite (hint ignored)"
        self.accept = accept_hints
        self._folder = tempfile.TemporaryDirectory()
        self.clock = ManualClock(0)
        self.registry = Registry.open(
            Path(self._folder.name) / "registry", clock=self.clock, switch_delay_ms=2_000
        )
        self._ids: dict[tuple[str, int], str] = {}  # (number, gt seq) -> registry doc id
        self._latest_id: dict[str, set[str]] = {}

    def close(self) -> None:
        self.registry.close()
        self._folder.cleanup()

    def release(self, doc: Document, rev: Revision, at: int) -> None:
        self.updates += 1
        self.clock.set(max(at, self.registry.now()))
        data = rev.text.encode()
        doc_id = rev.host_id
        # M5 behaviour: no text, so only the file-name hint; the host accepts the first one.
        plan = self.registry.plan(NAMESPACE, doc_id, data, detect=False)
        if self.accept and plan.decision == Decision.NEW_DOCUMENT and plan.candidates:
            doc_id = plan.candidates[0].doc_id  # the host accepts the hint
            plan = self.registry.plan(NAMESPACE, doc_id, data, detect=False)
        valid_from = None if rev.valid_from == rev.released_at else from_ms(rev.valid_from)
        txn = self.registry.begin(
            plan, data, [self.store], label=rev.label, valid_from=valid_from, confirm=True
        )
        points = []
        for i, chunk in enumerate(rev.chunks):
            unit = txn.unit_payload(
                Locator(page=chunk.page, chunk=chunk.index),
                unit_hash=content_id(chunk.text.encode()),
            )
            points.append(
                (unit.unit_id, embed(chunk.text), {**host_payload(doc, rev, i), **unit.fields})
            )
        try:
            self._write(points)
        except InjectedFailure:
            txn.abort("injected failure")  # the host's error handling; the old revision stays
            raise
        txn.commit()
        self._ids[(doc.number, rev.seq)] = doc_id
        self._latest_id.setdefault(doc.number, set()).add(doc_id)

    def withdraw(self, doc: Document, at: int) -> None:
        self.clock.set(max(at, self.registry.now()))
        for doc_id in sorted(self._latest_id.get(doc.number, ())):
            self.registry.withdraw(NAMESPACE, doc_id, [self.store])

    def version_filter(
        self, kind: str, number: str, at: int, revision: Revision | None
    ) -> Expr | None:
        if kind == "revision" and revision is not None:
            doc_id = self._ids.get((number, revision.seq))
            if doc_id is None:
                return filters.NOTHING
            return self.registry.filter(revision=(NAMESPACE, doc_id, revision.label)).expr
        if kind == "valid":
            return self.registry.filter(as_of=from_ms(at)).expr
        if kind == "recorded":
            return self.registry.filter(as_of=from_ms(at), time="recorded").expr
        return self.registry.filter().expr

    def changes(self, doc: Document, old: Revision, new: Revision) -> set[str] | None:
        old_id, new_id = self._ids.get((doc.number, old.seq)), self._ids.get((doc.number, new.seq))
        if old_id is None or old_id != new_id:
            return None
        payloads = {
            str(point["_id"]): point
            for point in self.store.scan(Eq("doc_number", doc.number), ["subject"])
        }
        diff = self.registry.diff(NAMESPACE, old_id, old.label, new.label)
        subjects = set()
        for change in diff.changes:
            if change.kind == "moved":  # same content, new place: not a change of a fact
                continue
            for ref in (change.old, change.new):
                if ref is not None and ref.unit_id in payloads:
                    subjects.add(str(payloads[ref.unit_id]["subject"]))
        return subjects - {""}
