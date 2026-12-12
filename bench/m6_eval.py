# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Metrics of the M6 benchmark: detection outcomes and end-to-end answers (ADR 0007).

Definitions are fixed in ``bench/PREREGISTRATION-M6.md``.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import m6_data
import workload
from m6_data import Corpus, FileSpec
from m6_systems import Embeddings, Hit, LatestFlag, System

from revcite import Citation, extract_identifiers

DETECTION_KINDS = {
    "first": "first upload",
    "hard-negative": "hard negative",
    "revision": "revision",
    "duplicate-bytes": "duplicate",
    "duplicate-text": "duplicate",
}


def wilson(failures: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval of a proportion."""
    if total == 0:
        return 0.0, 1.0
    p = failures / total
    centre = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return max(0.0, centre - half), min(1.0, centre + half)


# -- which files are detection cases --------------------------------------------------------


@dataclass(frozen=True)
class Case:
    """A file that arrives under a document id its family has not used just before."""

    spec: FileSpec
    truth: str
    """``first upload``, ``hard negative``, ``revision`` or ``duplicate``."""
    identifiers: str
    """For revisions: ``present`` (both carry the same number), ``absent`` or ``conflicting``."""


def cases(corpus: Corpus) -> list[Case]:
    """Detection cases, from the ground truth (the same files for every system)."""
    out: list[Case] = []
    for family in corpus.families.values():
        previous: FileSpec | None = None
        for spec in family.revisions:
            if spec.seq == 1 or spec.doc_id != (previous.doc_id if previous else None):
                out.append(Case(spec, DETECTION_KINDS[spec.kind], _id_condition(spec, previous)))
            previous = spec
    for spec in corpus.files:
        if spec.kind in ("duplicate-bytes", "duplicate-text"):
            out.append(Case(spec, "duplicate", "n/a"))
    return sorted(out, key=lambda case: case.spec.file_id)


_IDS: dict[int, dict[str, str]] = {}


def _ids(spec: FileSpec) -> dict[str, str]:
    if spec.file_id not in _IDS:
        _IDS[spec.file_id] = extract_identifiers(m6_data.render(spec)[0])
    return _IDS[spec.file_id]


def _id_condition(spec: FileSpec, previous: FileSpec | None) -> str:
    if previous is None or spec.kind != "revision":
        return "n/a"
    mine, theirs = _ids(spec).get("doc_number"), _ids(previous).get("doc_number")
    if mine is None or theirs is None:
        return "absent"
    return "present" if mine == theirs else "conflicting"


# -- detection metrics ----------------------------------------------------------------------


@dataclass
class DetectionTally:
    files: int = 0
    revisions: int = 0
    auto: int = 0
    false_auto: int = 0
    auto_right: int = 0
    silent: int = 0
    flagged: int = 0
    unsure: int = 0
    unsure_revisions: int = 0
    unsure_right: int = 0
    hard_negatives: int = 0

    def rates(self) -> dict[str, float | int | None]:
        low, high = wilson(self.false_auto, self.auto)
        return {
            "files": self.files,
            "revisions": self.revisions,
            "hard_negatives": self.hard_negatives,
            "auto_links": self.auto,
            "false_auto_links": self.false_auto,
            "false_link_rate": self.false_auto / self.auto if self.auto else None,
            "false_link_wilson_low": low,
            "false_link_wilson_high": high,
            "auto_link_precision": 1 - self.false_auto / self.auto if self.auto else None,
            "auto_link_recall": self.auto_right / self.revisions if self.revisions else None,
            "silent_miss_rate": self.silent / self.revisions if self.revisions else None,
            "flagged_recall": self.flagged / self.revisions if self.revisions else None,
            "unsure_rate_files": self.unsure / self.files if self.files else None,
            "unsure_rate_revisions": self.unsure_revisions / self.revisions
            if self.revisions
            else None,
            "unsure_precision": self.unsure_right / self.unsure if self.unsure else None,
            "unsure_files": self.unsure,
        }


def classify(case: Case, system: System) -> str:
    """``linked-right``, ``linked-wrong``, ``duplicate``, ``new``, ``unsure-right``,
    ``unsure-wrong`` for one detection case."""
    outcome = system.outcomes[case.spec.file_id]
    family = case.spec.family
    if outcome.outcome == "new_revision":
        # A link (or D1's hint, D5's oracle) names the document; without one, the id was already
        # known (an earlier file of the same batch): the file joined the document it was filed in.
        linked = system.family_of_doc.get(outcome.linked_to or outcome.registered or "")
        return "linked-right" if linked == family else "linked-wrong"
    if outcome.outcome == "duplicate":
        return "duplicate"
    if outcome.outcome == "unsure":
        families = {system.family_of_doc.get(key) for key in outcome.pending}
        return "unsure-right" if family in families else "unsure-wrong"
    return "new"


def detection(all_cases: Sequence[Case], system: System) -> dict[str, object]:
    """Detection metrics overall and per edit size, identifier condition, rename kind."""
    groups: dict[str, DetectionTally] = {}
    confusion: Counter[tuple[str, str]] = Counter()

    def tallies(case: Case) -> Iterable[DetectionTally]:
        keys = ["overall"]
        spec = case.spec
        if case.truth == "revision":
            keys.append(f"bucket:{spec.bucket}")
            if spec.bucket in ("small", "medium"):
                keys.append("bucket:small+medium")
            keys.append(f"identifier:{case.identifiers}")
            keys.append("name:label-in-name" if spec.label_in_name else "name:renamed")
            keys.append("noise:yes" if spec.noise is not None else "noise:no")
        for key in keys:
            yield groups.setdefault(key, DetectionTally())

    for case in all_cases:
        result = classify(case, system)
        confusion[(case.truth, result)] += 1
        for tally in tallies(case):
            tally.files += 1
            linked = result.startswith("linked")
            unsure = result.startswith("unsure")
            if case.truth == "hard negative":
                tally.hard_negatives += 1
            if linked:
                tally.auto += 1
                tally.false_auto += result == "linked-wrong"
            if unsure:
                tally.unsure += 1
                tally.unsure_right += result == "unsure-right" and case.truth in (
                    "revision",
                    "duplicate",
                )
            if case.truth == "revision":
                tally.revisions += 1
                tally.auto_right += result == "linked-right"
                tally.silent += result == "new"
                tally.flagged += result in ("linked-right", "unsure-right")
                tally.unsure_revisions += unsure
    return {
        "groups": {key: tally.rates() for key, tally in sorted(groups.items())},
        "confusion": {
            f"{truth} -> {result}": count for (truth, result), count in sorted(confusion.items())
        },
    }


# -- questions ------------------------------------------------------------------------------

COUNTS = {"current": 1200, "valid": 600}
"""Pre-registered question counts (upper bounds)."""


@dataclass(frozen=True)
class Question:
    family: int
    kind: str
    """``current`` or ``valid`` (as of a past time, valid time)."""
    stratum: str
    subject: str
    text: str
    at: int
    target: int
    value: str


def _documents(corpus: Corpus) -> dict[int, workload.Document]:
    """Families as M5 documents (revisions with release times and facts) for ``in_force``."""
    out: dict[int, workload.Document] = {}
    for family in corpus.families.values():
        revisions = []
        for spec in family.revisions:
            revisions.append(
                workload.Revision(
                    seq=spec.seq,
                    label=spec.rev_code,
                    host_id=spec.doc_id,
                    file_name=spec.doc_id,
                    released_at=spec.released_at,
                    valid_from=spec.released_at,
                    chunks=(),
                    facts=spec.content.facts(),
                )
            )
        out[family.family] = workload.Document(str(family.family), tuple(revisions))
    return out


def _stratum(corpus: Corpus, family_id: int) -> str:
    family = corpus.families[family_id]
    if any(spec.renamed or spec.label_in_name for spec in family.revisions):
        return "renamed in its history"
    if family.group is not None:
        return "look-alike group"
    return "plain"


def questions(corpus: Corpus, seed: int) -> list[Question]:
    """Current questions and as-of (valid time) questions with their exact answers."""
    rng = random.Random(seed + 1)
    docs = _documents(corpus)
    nights = [m6_data.T0 + (n + 1) * m6_data.DAY for n in range(len(corpus.nights))]
    pools: dict[str, list[Question]] = {"current": [], "valid": []}
    for family_id, doc in sorted(docs.items()):
        family = corpus.families[family_id]
        title = family.revisions[-1].title
        current = workload.in_force(doc, corpus.now, corpus.now)
        assert current is not None
        changed = [
            subject
            for subject, value in current.facts.items()
            if any(rev.facts.get(subject) not in (None, value) for rev in doc.revisions)
        ]
        others = sorted(set(current.facts) - set(changed))
        picks = rng.sample(changed, min(2, len(changed)))
        picks += rng.sample(others, min(2 - len(picks), len(others)))
        for subject in picks:
            pools["current"].append(
                Question(
                    family_id,
                    "current",
                    _stratum(corpus, family_id),
                    subject,
                    f"What is the {subject} in {title}?",
                    corpus.now,
                    current.seq,
                    current.facts[subject],
                )
            )
        if len(doc.revisions) < 2:
            continue
        first = doc.revisions[0].released_at
        for _ in range(100):
            t = rng.randint(first, corpus.now - m6_data.DAY)
            if all(abs(t - night) > 6 * m6_data.HOUR for night in nights):
                break
        target = workload.in_force(doc, corpus.now, t)
        if target is None:
            continue
        subject = rng.choice(sorted(target.facts))
        pools["valid"].append(
            Question(
                family_id,
                "valid",
                _stratum(corpus, family_id),
                subject,
                f"What is the {subject} in {title}?",
                t,
                target.seq,
                target.facts[subject],
            )
        )
    out: list[Question] = []
    for kind, pool in pools.items():
        rng.shuffle(pool)
        out += pool[: COUNTS[kind]]
    return out


@dataclass
class AnswerTally:
    questions: int = 0
    stale: int = 0
    mixed: int = 0
    cited_right: int = 0
    value_right: int = 0
    hidden: int = 0
    disclosed: int = 0
    stale_undisclosed: int = 0
    mixed_undisclosed: int = 0

    def rates(self) -> dict[str, float | int]:
        n = self.questions or 1
        return {
            "questions": self.questions,
            "stale_answer_rate": self.stale / n,
            "stale_undisclosed_rate": self.stale_undisclosed / n,
            "version_mixing_rate": self.mixed / n,
            "mixing_undisclosed_rate": self.mixed_undisclosed / n,
            "disclosed_conflict_rate": self.disclosed / n,
            "citation_revision_right": self.cited_right / n,
            "value_right": self.value_right / n,
            "answer_hidden_rate": self.hidden / n,
        }


@dataclass
class Answers:
    tallies: dict[str, dict[str, AnswerTally]] = field(default_factory=dict)
    """system -> group -> tally (groups: pooled, current, valid, and strata)."""
    hits: dict[str, list[tuple[str, ...]]] = field(default_factory=dict)
    """system -> the unit identities each question returned (for the F1/F2 comparison)."""


def _facts(hit: Hit) -> dict[str, str]:
    facts = hit.payload.get("facts")
    return dict(facts) if isinstance(facts, dict) else {}


def _identity(hit: Hit) -> str:
    payload = hit.payload
    return f"{payload.get('rc_doc', '')}:{payload.get('rc_seq', '')}:{sorted(_facts(hit).items())}"


def _disclosed(system: System, hits: Sequence[Hit]) -> bool:
    citations: list[Citation] = []
    for hit in hits:
        try:
            citations.append(system.registry.pin(hit.payload))
        except ValueError:
            continue
    return system.registry.disclose(citations).flagged


def answer(
    questions_: Sequence[Question],
    systems: Sequence[System | LatestFlag],
    embeddings: Embeddings,
    answers: Answers,
    *,
    label: str | None = None,
) -> None:
    """Ask every question of every system; tally the metrics."""
    for system in systems:
        name = label or system.name
        groups = answers.tallies.setdefault(name, {})
        identities = answers.hits.setdefault(name, [])
        pending = isinstance(system, System) and bool(system.registry.pending_links())
        for question in questions_:
            hits = system.search(question.family, embeddings.get(question.text), question.kind,
                                 question.at)  # fmt: skip
            identities.append(tuple(_identity(hit) for hit in hits))
            about = next((hit for hit in hits if question.subject in _facts(hit)), None)
            value = _facts(about).get(question.subject) if about else None
            stale = about is not None and about.seq != question.target and value != question.value
            mixed = len({hit.seq for hit in hits}) > 1
            disclosed = pending and isinstance(system, System) and _disclosed(system, hits)
            keys = ("pooled", question.kind, f"{question.kind}: {question.stratum}")
            for key in keys:
                tally = groups.setdefault(key, AnswerTally())
                tally.questions += 1
                tally.stale += stale
                tally.mixed += mixed
                tally.disclosed += disclosed
                tally.stale_undisclosed += stale and not disclosed
                tally.mixed_undisclosed += mixed and not disclosed
                tally.cited_right += bool(hits) and hits[0].seq == question.target
                tally.value_right += value == question.value
                tally.hidden += about is None
