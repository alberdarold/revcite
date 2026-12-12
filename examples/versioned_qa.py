# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Versioned question answering with revcite and Qdrant, fully offline.

Run it with ``uv run python examples/versioned_qa.py`` (it needs the ``qdrant`` extra:
``pip install "revcite[qdrant]"``). Qdrant runs in local mode, the clock is simulated, and the
embeddings are a stand-in (hashed words), so no model, server or network is needed. In a real
application, swap :func:`embed` for your embedding model and ``QdrantClient(location=":memory:")``
for your server.

The story: an assembly manual says the M8 flange bolts take 12 Nm (Rev.A). Rev.B raises the
value to 14 Nm and comes into force a week after it is released. Then an erratum, Rev.C (15 Nm),
is released late and backdated: it should have applied a day earlier. The example shows

1. current answers before and after a release comes into force;
2. an as-of answer for a future date;
3. a pinned citation, checked later: superseded, and the cited text has changed;
4. the two kinds of past answers: what applied at a date as known now (valid time), and what was
   answered at that date (recorded time), which differ after a backdated release;
5. one revision by its label, and context lookups that stay inside the hit's revision, ANDed with
   the host's own Qdrant filter.

The host application owns the vectors, the chunking and the answers; revcite only adds its payload
fields to each point and gives back filters and citations.
"""

from __future__ import annotations

import hashlib
import math
import re
import sys
import tempfile
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from qdrant_client import QdrantClient, models

from revcite import Citation, CitationCheck, Locator, ManualClock, Registry, RevisionFilter
from revcite.adapters.qdrant import QdrantAdapter, combine
from revcite.clock import from_ms, to_ms
from revcite.filters import Eq, all_of, same_revision_as

COLLECTION = "manuals"
NAMESPACE = "manuals"
DOC_ID = "pump-housing.pdf"
DIM = 256
QUESTION = "What torque for the M8 flange bolts?"
START = datetime(2026, 3, 2, 8, 0, tzinfo=UTC)
TENANT = models.Filter(
    must=[models.FieldCondition(key="tenant", match=models.MatchValue(value="acme"))]
)
"""The host's own filter: revcite's filter is ANDed with it, not instead of it."""

Passages = Sequence[tuple[int, str]]  # (page, text)

_COMMON: Passages = (
    (1, "Assembly manual for the pump housing. Read the safety notes first."),
    (4, "Use a calibrated torque wrench and check each bolt twice."),
)
REV_A: Passages = (*_COMMON, (4, "Tighten the M8 flange bolts to 12 Nm in a cross pattern."))
REV_B: Passages = (*_COMMON, (4, "Tighten the M8 flange bolts to 14 Nm in a cross pattern."))
REV_C: Passages = (
    *_COMMON,
    (4, "Tighten the M8 flange bolts to 15 Nm in a cross pattern."),
    (5, "Replace the gasket whenever the housing is opened."),
)


def embed(text: str) -> list[float]:
    """A stand-in for an embedding model: a normalised bag of hashed words."""
    vector = [0.0] * DIM
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        vector[int.from_bytes(hashlib.sha256(word.encode()).digest()[:4], "big") % DIM] += 1.0
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


@dataclass(frozen=True)
class Answer:
    """The best passage for a question, with its pinned citation."""

    text: str
    page: int
    citation: Citation
    payload: dict[str, object]

    def __str__(self) -> str:
        return f"{self.text}  [{self.citation.doc_id} {self.citation.label}, p. {self.page}]"


class ManualQA:
    """The host application: it owns embeddings and the Qdrant collection."""

    def __init__(self, root: Path, clock: ManualClock) -> None:
        self.clock = clock
        self.registry = Registry.open(root / "registry", clock=clock)
        self.client = QdrantClient(location=":memory:")
        self.client.create_collection(
            COLLECTION,
            vectors_config=models.VectorParams(size=DIM, distance=models.Distance.COSINE),
        )
        self.store = QdrantAdapter(self.client, COLLECTION, name="text")

    def close(self) -> None:
        self.registry.close()
        self.client.close()

    def release(
        self, passages: Passages, *, label: str, valid_from: datetime | None = None
    ) -> None:
        """Index a revision invisibly, then let revcite switch to it safely (ADR 0002)."""
        data = "\n".join(text for _, text in passages).encode()  # stands in for the PDF's bytes
        plan = self.registry.plan(NAMESPACE, DOC_ID, data)
        txn = self.registry.begin(plan, data, [self.store], label=label, valid_from=valid_from)
        points = []
        for chunk, (page, text) in enumerate(passages):
            unit = txn.unit_payload(
                Locator(page=page, chunk=chunk),
                unit_hash="sha256:" + hashlib.sha256(text.encode()).hexdigest(),
            )
            payload = {"text": text, "page": page, "tenant": "acme", **unit.fields}
            points.append(models.PointStruct(id=unit.unit_id, vector=embed(text), payload=payload))
        self.client.upsert(COLLECTION, points=points, wait=True)
        txn.commit()

    def ask(self, question: str, versions: RevisionFilter) -> Answer:
        """Retrieve the best passage among the versions the filter allows, and pin it."""
        hits = self.client.query_points(
            COLLECTION,
            query=embed(question),
            query_filter=combine(TENANT, versions.expr),
            limit=1,
        ).points
        if not hits:
            raise LookupError("no passage found")
        payload = dict(hits[0].payload or {})
        citation = self.registry.pin(payload, point_id=str(hits[0].id))
        return Answer(str(payload["text"]), int(str(payload["page"])), citation, payload)

    def same_page(self, answer: Answer) -> list[str]:
        """Context for an answer: its page, from the same revision only (never a neighbour's)."""
        where = all_of(same_revision_as(answer.payload), Eq("page", answer.page))
        points, _ = self.client.scroll(
            COLLECTION, scroll_filter=combine(TENANT, where), limit=50, with_payload=["text"]
        )
        return sorted(str((point.payload or {})["text"]) for point in points)


@dataclass(frozen=True)
class Walkthrough:
    """What :func:`run` found, step by step."""

    answers: dict[str, Answer]
    check: CitationCheck
    context: list[str]


def run(root: Path) -> Walkthrough:
    """Play the story in a registry under ``root``; return the answers."""
    clock = ManualClock(to_ms(START))
    qa = ManualQA(root, clock)
    answers: dict[str, Answer] = {}
    day = timedelta(days=1)
    try:
        qa.release(REV_A, label="Rev.A")
        answers["day 0: current"] = first = qa.ask(QUESTION, qa.registry.filter())

        clock.set(to_ms(START + 10 * day))
        qa.release(REV_B, label="Rev.B", valid_from=START + 17 * day)
        answers["day 10: current (Rev.B released, not yet in force)"] = qa.ask(
            QUESTION, qa.registry.filter()
        )
        answers["day 10: as of day 20"] = qa.ask(
            QUESTION, qa.registry.filter(as_of=START + 20 * day)
        )

        clock.set(to_ms(START + 17 * day + timedelta(hours=1)))
        answers["day 17: current"] = qa.ask(QUESTION, qa.registry.filter())
        clock.set(to_ms(START + 19 * day))
        answers["day 19: current"] = qa.ask(QUESTION, qa.registry.filter())

        clock.set(to_ms(START + 20 * day))
        qa.release(REV_C, label="Rev.C", valid_from=START + 18 * day)  # an erratum, backdated
        answers["day 20: current"] = in_force = qa.ask(QUESTION, qa.registry.filter())
        day_19 = from_ms(answers["day 19: current"].citation.recorded_at)
        answers["day 20: what applied on day 19, as known now"] = qa.ask(
            QUESTION, qa.registry.filter(as_of=day_19)
        )
        answers["day 20: what was answered on day 19"] = qa.ask(
            QUESTION, qa.registry.filter(as_of=day_19, time="recorded")
        )
        answers["day 20: Rev.A by its label"] = qa.ask(
            QUESTION, qa.registry.filter(revision=(NAMESPACE, DOC_ID, "Rev.A"))
        )
        return Walkthrough(answers, qa.registry.check(first.citation), qa.same_page(in_force))
    finally:
        qa.close()


def main() -> int:
    # Qdrant's local mode ignores payload indexes and warns about it; a server uses them.
    warnings.filterwarnings("ignore", message="Payload indexes have no effect")
    with tempfile.TemporaryDirectory() as folder:
        result = run(Path(folder))
    print(f"Q: {QUESTION}\n")
    for step, answer in result.answers.items():
        print(f"{step}\n    {answer}")
    check = result.check
    print(f"\nThe day-0 citation: {check.citation.to_uri()}")
    print(
        f"checked on day 20: {check.status.value}; now in force: {check.current_label}; "
        f"cited text still present: {check.text_still_present}"
    )
    print("\nContext for the day-20 answer (same page, same revision):")
    for text in result.context:
        print(f"    {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
