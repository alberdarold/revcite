# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Run the scenarios of the benchmark plan and compute the retrieval-level metrics (no LLM)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from systems import (
    InjectedFailure,
    KeepAll,
    LatestFlag,
    NaiveOverwrite,
    Revcite,
    System,
    WipeReindex,
)
from workload import NOW, Document, Workload

K = 5


def build_systems() -> list[System]:
    return [
        NaiveOverwrite(),
        WipeReindex(),
        KeepAll(),
        LatestFlag(),
        Revcite(),
        Revcite(accept_hints=False),
    ]


def close(systems: Sequence[System]) -> None:
    for system in systems:
        if isinstance(system, Revcite):
            system.close()


@dataclass
class Tally:
    """Counts for one system in one scenario."""

    questions: int = 0
    stale: int = 0
    mixed: int = 0
    cited_right: int = 0
    value_right: int = 0
    missing: int = 0
    stale_changed: int = 0
    changed: int = 0

    def rates(self) -> dict[str, float]:
        n = self.questions or 1
        return {
            "questions": self.questions,
            "stale_answer_rate": self.stale / n,
            "version_mixing_rate": self.mixed / n,
            "citation_version_accuracy": self.cited_right / n,
            "value_accuracy": self.value_right / n,
            "missing_rate": self.missing / n,
            "stale_rate_on_changed_facts": self.stale_changed / (self.changed or 1),
            "changed_fact_questions": self.changed,
        }


@dataclass
class Results:
    retrieval: dict[str, dict[str, Tally]] = field(default_factory=dict)
    """scenario -> system -> tally"""
    changes: dict[str, dict[str, float]] = field(default_factory=dict)
    availability: dict[str, Counter[str]] = field(default_factory=dict)
    windows: dict[str, list[int]] = field(default_factory=dict)
    failure: dict[str, Counter[str]] = field(default_factory=dict)
    cost: dict[str, dict[str, float]] = field(default_factory=dict)


def _classify(seen: Counter[int], expected: dict[int, int]) -> str:
    if not seen:
        return "zero"
    if len(seen) > 1:
        return "two or more revisions"
    ((seq, count),) = seen.items()
    return "one revision, complete" if count == expected.get(seq) else "one revision, partial"


def replay(workload: Workload, systems: Sequence[System], results: Results) -> None:
    """Feed every release and withdrawal to every system, tracing the S3 updates."""
    for at, kind, doc, rev in workload.events():
        for system in systems:
            if kind == "withdraw":
                system.withdraw(doc, at)
                continue
            assert rev is not None
            traced = doc.number in workload.traced and rev is doc.revisions[-1]
            if not traced:
                system.release(doc, rev, at)
                continue
            expected = {r.seq: len(r.chunks) for r in doc.revisions}
            states: list[str] = []

            def probe(system: System = system, doc: Document = doc) -> None:
                states.append(_classify(system.visible_now(doc.number, NOW), expected))

            system.store.on_op = probe
            try:
                system.release(doc, rev, at)
            finally:
                system.store.on_op = None
            probe()  # the state once the update has returned
            results.availability.setdefault(system.name, Counter()).update(states)
            run = 0
            for state in [*states, "one revision, complete"]:
                if state == "one revision, complete":
                    if run:
                        results.windows.setdefault(system.name, []).append(run)
                    run = 0
                else:
                    run += 1
    for system in systems:
        cost = system.store.cost
        updates = system.updates or 1
        results.cost[system.name] = {
            "updates": system.updates,
            "write_calls_per_update": cost["calls"] / updates,
            "points_written_per_update": cost["written"] / updates,
            "points_updated_per_update": cost["updated"] / updates,
            "points_deleted_per_update": cost["deleted"] / updates,
            "payload_kib_per_update": cost["payload_bytes"] / updates / 1024,
            "points_stored": len(system.store.points),
        }


def evaluate(workload: Workload, systems: Sequence[System], results: Results) -> None:
    """Ask every question of every scenario; tally the metrics."""
    documents = {doc.number: doc for doc in workload.documents}
    for system in systems:
        if isinstance(system, Revcite):
            system.clock.set(max(NOW, system.registry.now()))
    for question in workload.questions:
        doc = documents[question.number]
        revision = doc.revisions[question.label_seq - 1] if question.label_seq else None
        kind = "current" if question.kind == "withdrawn" else question.kind
        for system in systems:
            at = question.at if question.at is not None else NOW
            hits = system.search(question.number, question.text, kind, at, revision, K)
            tally = results.retrieval.setdefault(question.scenario, {}).setdefault(
                system.name, Tally()
            )
            tally.questions += 1
            about = next((hit for hit in hits if hit.payload["subject"] == question.subject), None)
            stale = about is not None and (
                question.target is None
                or (about.seq != question.target and about.payload["value"] != question.value)
            )
            tally.stale += stale
            tally.mixed += len({hit.seq for hit in hits}) > 1
            if question.target is None:
                tally.cited_right += not hits
                tally.value_right += about is None
            else:
                tally.cited_right += bool(hits) and hits[0].seq == question.target
                tally.value_right += about is not None and about.payload["value"] == question.value
                tally.missing += about is None
            if question.changed_fact:
                tally.changed += 1
                tally.stale_changed += stale
    for system in systems:
        tp = fp = fn = unsupported = 0
        for cq in workload.change_questions:
            doc = documents[cq.number]
            old, new = doc.revisions[cq.old_seq - 1], doc.revisions[cq.new_seq - 1]
            reported = system.changes(doc, old, new)
            if reported is None:
                unsupported += 1
                reported = set()
            tp += len(reported & cq.truth)
            fp += len(reported - cq.truth)
            fn += len(cq.truth - reported)
        results.changes[system.name] = {
            "questions": len(workload.change_questions),
            "precision": tp / (tp + fp) if tp + fp else 0.0,
            "recall": tp / (tp + fn) if tp + fn else 0.0,
            "unsupported": unsupported,
        }


def failure_run(workload: Workload, results: Results) -> None:
    """S4: the last update of some documents fails part-way; what do current questions see?"""
    systems = build_systems()
    try:
        docs = [doc for doc in workload.documents if doc.number in workload.failing]
        events = [event for event in workload.events() if event[2].number in workload.failing]
        last = {doc.number: doc.revisions[-1] for doc in docs}
        for at, kind, doc, rev in events:
            for system in systems:
                if kind == "withdraw":
                    system.withdraw(doc, at)
                    continue
                assert rev is not None
                if rev is not last[doc.number]:
                    system.release(doc, rev, at)
                    continue
                batches = -(-len(rev.chunks) // 8)
                system.store.fail_after = max(1, batches // 2)
                try:
                    system.release(doc, rev, at)
                except InjectedFailure:
                    pass
                finally:
                    system.store.fail_after = None
                seen = system.visible_now(doc.number, NOW)
                previous = doc.revisions[-2]
                if len(seen) == 1 and seen.get(previous.seq) == len(previous.chunks):
                    state = "previous revision, complete"
                elif len(seen) == 1 and seen.get(rev.seq) == len(rev.chunks):
                    state = "new revision, complete"
                elif not seen:
                    state = "zero"
                elif len(seen) > 1:
                    state = "two or more revisions"
                else:
                    state = "one revision, partial"
                results.failure.setdefault(system.name, Counter())[state] += 1
    finally:
        close(systems)


def run(workload: Workload) -> Results:
    results = Results()
    systems = build_systems()
    try:
        replay(workload, systems, results)
        evaluate(workload, systems, results)
    finally:
        close(systems)
    failure_run(workload, results)
    return results


POOLED = ("S1", "S2", "S5-future", "S5-backdated", "S6-valid", "S6-recorded", "S6-revision", "S8")
"""Scenarios whose retrieval questions are pooled for the go / kill check."""


def pooled(results: Results, system: str) -> dict[str, float]:
    total = Tally()
    for scenario in POOLED:
        tally = results.retrieval.get(scenario, {}).get(system)
        if tally is None:
            continue
        for name in ("questions", "stale", "mixed", "cited_right", "value_right", "missing"):
            setattr(total, name, getattr(total, name) + getattr(tally, name))
        total.changed += tally.changed
        total.stale_changed += tally.stale_changed
    return total.rates()
