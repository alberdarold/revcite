# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Synthetic engineering specifications with exact ground truth, and the questions (M5).

Every fact of every revision is generated, so every question has one exact answer. The ground
truth (:func:`in_force`) is an independent, simple model of the semantics in ADR 0003; it does not
call revcite.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import UTC, datetime

DAY = 86_400_000
T0 = 1_767_225_600_000  # 2026-01-01T00:00:00Z
NOW = T0 + 365 * DAY
NAMESPACE = "specs"

_PARAMETERS = (
    ("tightening torque for fastener F{n}", "Nm", 5, 60),
    ("maximum operating pressure of valve V{n}", "bar", 2, 40),
    ("test duration for procedure P{n}", "min", 5, 120),
    ("minimum clearance between parts C{n}", "mm", 1, 25),
    ("storage temperature limit for sealant S{n}", "degC", 10, 40),
    ("calibration interval for gauge G{n}", "months", 3, 24),
    ("maximum leak rate of seal L{n}", "mbar l/s", 1, 9),
    ("cure time for adhesive A{n}", "h", 2, 48),
)
_GENERIC = (
    "The operator shall {verb} the housing for cracks before assembly.",
    "All fasteners shall be {verb}ed against the drawing before use.",
    "Records of each test shall be {verb}ed for ten years.",
    "Protective caps shall be {verb}ed until final installation.",
    "Deviations shall be {verb}ed to the quality office within two days.",
    "Tools shall be {verb}ed and labelled before each shift.",
)
_VERBS = ("check", "inspect", "verif", "review", "report", "clean")
_LABEL_STYLES = ("rev-letter", "issue-rev", "ecss", "iso-date")


@dataclass(frozen=True)
class Chunk:
    """One clause: the unit that is embedded and retrieved."""

    page: int
    index: int
    text: str
    subject: str | None = None
    value: str | None = None


@dataclass(frozen=True)
class Revision:
    """One revision of a document, as a host would receive it."""

    seq: int
    """Ground-truth revision number (1, 2, 3, ...)."""
    label: str
    host_id: str
    """The id the host files it under; differs from the document number after identity drift."""
    file_name: str
    released_at: int
    valid_from: int
    chunks: tuple[Chunk, ...]
    facts: dict[str, str]
    changes: tuple[tuple[str, str], ...] = ()
    """Fact-level changes from the previous revision: (subject, changed | added | removed)."""
    cosmetic: bool = False
    drift: bool = False

    @property
    def text(self) -> str:
        return "\n".join(chunk.text for chunk in self.chunks)


@dataclass(frozen=True)
class Document:
    number: str
    revisions: tuple[Revision, ...]
    withdrawn_at: int | None = None
    style: str = "rev-letter"


@dataclass(frozen=True)
class Question:
    scenario: str
    kind: str
    """current, valid, recorded, revision or withdrawn."""
    number: str
    subject: str | None
    text: str
    at: int | None = None
    label_seq: int | None = None
    """For revision questions: the ground-truth revision asked about."""
    target: int | None = None
    """The ground-truth revision that holds the answer, or None (nothing should be returned)."""
    value: str | None = None
    changed_fact: bool = False


@dataclass(frozen=True)
class ChangeQuestion:
    number: str
    old_seq: int
    new_seq: int
    truth: frozenset[str]


@dataclass
class Workload:
    documents: list[Document]
    questions: list[Question] = field(default_factory=list)
    change_questions: list[ChangeQuestion] = field(default_factory=list)
    traced: set[str] = field(default_factory=set)
    """Documents whose last update is traced in the availability scenario (S3)."""
    failing: set[str] = field(default_factory=set)
    """Documents whose last update fails part-way in S4."""

    def events(self) -> list[tuple[int, str, Document, Revision | None]]:
        """Releases and withdrawals in time order: (time, kind, document, revision)."""
        items: list[tuple[int, str, Document, Revision | None]] = []
        for doc in self.documents:
            items += [(rev.released_at, "release", doc, rev) for rev in doc.revisions]
            if doc.withdrawn_at is not None:
                items.append((doc.withdrawn_at, "withdraw", doc, None))
        return sorted(items, key=lambda item: (item[0], item[2].number))


def in_force(doc: Document, r: int, v: int) -> Revision | None:
    """Ground truth: the revision in force at valid time v, as known at recorded time r."""
    if doc.withdrawn_at is not None and doc.withdrawn_at <= r and doc.withdrawn_at <= v:
        return None
    known = [rev for rev in doc.revisions if rev.released_at <= r and rev.valid_from <= v]
    return max(known, key=lambda rev: rev.valid_from) if known else None


# -- generation ---------------------------------------------------------------------------


def _label(style: str, seq: int, when: int) -> str:
    """A revision label in one of four styles; dates are the real release dates (unique per day)."""
    day = datetime.fromtimestamp(when / 1000, UTC).date()
    if style == "rev-letter":
        return f"Rev.{chr(ord('A') + seq - 1)}"
    if style == "issue-rev":
        return f"Issue {1 + (seq - 1) // 2} Rev {(seq - 1) % 2}"
    if style == "ecss":
        return f"Rev.{seq}({day.day}{day.strftime('%B')}{day.year})"
    return day.isoformat()


def _file_name(number: str, label: str, drift: bool) -> str:
    return f"{number}_{label.replace(' ', '_')}.pdf" if drift else f"{number} {label}.pdf"


def _chunks(clauses: list[tuple[str, str | None, str | None]]) -> tuple[Chunk, ...]:
    return tuple(
        Chunk(page=1 + index // 4, index=index, text=text, subject=subject, value=value)
        for index, (text, subject, value) in enumerate(clauses)
    )


def generate(seed: int, documents: int) -> Workload:
    """Build the corpus: documents, revisions, dates, labels, drift and withdrawals."""
    rng = random.Random(seed)
    docs: list[Document] = []
    for d in range(documents):
        number = f"SPEC-{100 + d}"
        style = rng.choice(_LABEL_STYLES)
        used: set[str] = set()

        def new_fact() -> tuple[str, str, str]:
            while True:
                template, unit, low, high = rng.choice(_PARAMETERS)
                subject = template.format(n=rng.randint(1, 99))
                if subject not in used:
                    used.add(subject)
                    return subject, unit, str(rng.randint(low, high))

        facts: dict[str, tuple[str, str, str]] = {}  # subject -> (requirement id, value, unit)
        for _ in range(rng.randint(6, 9)):
            subject, unit, value = new_fact()
            facts[subject] = (f"R-{len(facts) + 1:02d}", value, unit)
        generic = [rng.choice(_GENERIC).format(verb=rng.choice(_VERBS)) for _ in range(3)]
        order = list(facts) + [f"generic:{i}" for i in range(len(generic))]
        rng.shuffle(order)

        def clauses() -> list[tuple[str, str | None, str | None]]:
            out: list[tuple[str, str | None, str | None]] = [
                (f"{number} specifies the assembly and test of the pump housing.", None, None)
            ]
            for key in order:
                if key.startswith("generic:"):
                    out.append((generic[int(key.split(":")[1])], None, None))
                else:
                    rid, value, unit = facts[key]
                    out.append(
                        (f"{rid}: The {key} shall be {value} {unit}.", key, f"{value} {unit}")
                    )
            return out

        revisions: list[Revision] = []
        released = T0 + rng.randint(1, 60) * DAY + rng.randint(0, DAY - 1)
        count = rng.randint(3, 5)
        drift_last = rng.random() < 0.10
        for seq in range(1, count + 1):
            changes: list[tuple[str, str]] = []
            cosmetic = False
            if seq > 1:
                if rng.random() < 0.15:
                    cosmetic = True
                    i = rng.randrange(len(generic))
                    if generic[i].endswith(" in writing."):
                        generic[i] = generic[i].replace(" shall ", " must ", 1)
                    else:
                        generic[i] = generic[i].removesuffix(".") + " in writing."
                else:
                    for subject in rng.sample(list(facts), k=min(len(facts), rng.randint(1, 2))):
                        rid, value, unit = facts[subject]
                        template = next(p for p in _PARAMETERS if p[1] == unit)
                        new = value
                        while new == value:
                            new = str(rng.randint(template[2], template[3]))
                        facts[subject] = (rid, new, unit)
                        changes.append((subject, "changed"))
                    if rng.random() < 0.3:
                        subject, unit, value = new_fact()
                        facts[subject] = (f"R-{len(used):02d}", value, unit)
                        order.insert(rng.randrange(len(order) + 1), subject)
                        changes.append((subject, "added"))
                    if rng.random() < 0.2 and len(facts) > 4:
                        gone = rng.choice([s for s in facts if (s, "changed") not in changes])
                        if (gone, "added") not in changes:
                            del facts[gone]
                            order.remove(gone)
                            changes.append((gone, "removed"))
                    if rng.random() < 0.15:
                        moved = order.pop(rng.randrange(len(order)))
                        order.insert(rng.randrange(len(order) + 1), moved)
            last = seq == count
            drift = last and drift_last and seq > 1
            valid_from = released
            if seq > 1 and not drift:
                roll = rng.random()
                if roll < 0.15:
                    valid_from = released + rng.randint(5, 40) * DAY
                elif roll < 0.25:
                    floor = revisions[-1].valid_from + DAY
                    valid_from = max(floor, released - rng.randint(1, 10) * DAY)
            label = _label(style, seq, released)
            host_id = _file_name(number, label, True) if drift else number
            revisions.append(
                Revision(
                    seq=seq,
                    label=label,
                    host_id=host_id,
                    file_name=_file_name(number, label, drift),
                    released_at=released,
                    valid_from=valid_from,
                    chunks=_chunks(clauses()),
                    facts={
                        subject: f"{value} {unit}" for subject, (_, value, unit) in facts.items()
                    },
                    changes=tuple(changes),
                    cosmetic=cosmetic,
                    drift=drift,
                )
            )
            gap = rng.randint(20, 80) * DAY + rng.randint(0, DAY - 1)
            released = max(released, valid_from) + gap
            if released > NOW - 2 * DAY:
                break
        withdrawn = None
        last_rev = revisions[-1]
        settled = max(last_rev.valid_from, last_rev.released_at)
        if not last_rev.drift and rng.random() < 0.06 and settled < NOW - 30 * DAY:
            withdrawn = settled + rng.randint(5, 20) * DAY + 12_345
        docs.append(
            Document(number=number, revisions=tuple(revisions), withdrawn_at=withdrawn, style=style)
        )
    workload = Workload(documents=docs)
    _pending_tail(workload, rng)
    return workload


def _pending_tail(workload: Workload, rng: random.Random) -> None:
    """Give about 8% of documents a last revision released recently but in force only later."""
    for position, doc in enumerate(workload.documents):
        last = doc.revisions[-1]
        if doc.withdrawn_at is not None or last.drift or rng.random() >= 0.08:
            continue
        if max(last.valid_from, last.released_at) >= NOW - 10 * DAY:
            continue
        released = NOW - rng.randint(3, 9) * DAY + 777
        facts = dict(last.facts)
        subject = rng.choice(sorted(facts))
        number, unit = facts[subject].split(" ", 1)
        facts[subject] = f"{int(number) + rng.randint(1, 5)} {unit}"
        chunks = tuple(
            Chunk(
                c.page,
                c.index,
                c.text.replace(f" {last.facts[subject]}.", f" {facts[subject]}."),
                c.subject,
                facts[subject],
            )
            if c.subject == subject
            else c
            for c in last.chunks
        )
        seq = last.seq + 1
        label = _label(doc.style, seq, released)
        pending = Revision(
            seq=seq,
            label=label,
            host_id=doc.number,
            file_name=f"{doc.number} {label}.pdf",
            released_at=released,
            valid_from=NOW + rng.randint(5, 30) * DAY,
            chunks=chunks,
            facts=facts,
            changes=((subject, "changed"),),
        )
        workload.documents[position] = Document(
            doc.number, (*doc.revisions, pending), None, doc.style
        )


# -- questions ----------------------------------------------------------------------------

COUNTS = {
    "S1": 400,
    "S2": 80,
    "S5-future": 80,
    "S5-backdated": 80,
    "S6-valid": 300,
    "S6-recorded": 300,
    "S6-revision": 200,
    "S7": 200,
    "S8": 60,
    "S3": 50,
    "S4": 50,
}
"""Pre-registered question counts (upper bounds: a scenario takes what the corpus offers)."""


def _ask(subject: str, number: str) -> str:
    return f"What is the {subject} in {number}?"


def _changed_before(doc: Document, rev: Revision, subject: str) -> bool:
    return any(
        (subject, "changed") in other.changes for other in doc.revisions if other.seq <= rev.seq
    )


def _safe_time(doc: Document, rng: random.Random, low: int, high: int) -> int:
    """A time between low and high, at least a minute away from every event of the document."""
    events = [rev.released_at for rev in doc.revisions] + [rev.valid_from for rev in doc.revisions]
    if doc.withdrawn_at is not None:
        events.append(doc.withdrawn_at)
    for _ in range(100):
        t = rng.randint(low, high)
        if all(abs(t - e) > 60_000 for e in events):
            return t
    return low


def questions(workload: Workload, seed: int) -> None:
    """Draw the questions of every scenario, with their exact answers."""
    rng = random.Random(seed + 1)
    docs = workload.documents
    out: list[Question] = []

    def take(scenario: str, pool: list[Question]) -> None:
        rng.shuffle(pool)
        out.extend(pool[: COUNTS[scenario]])

    steady = [
        d
        for d in docs
        if d.withdrawn_at is None
        and not d.revisions[-1].drift
        and d.revisions[-1].valid_from <= NOW
    ]
    pool = []
    for doc in steady:
        current = in_force(doc, NOW, NOW)
        assert current is not None
        for subject, value in current.facts.items():
            pool.append(
                Question(
                    "S1",
                    "current",
                    doc.number,
                    subject,
                    _ask(subject, doc.number),
                    NOW,
                    target=current.seq,
                    value=value,
                    changed_fact=_changed_before(doc, current, subject),
                )
            )
    take("S1", pool)

    pool = []
    for doc in docs:
        if doc.revisions[-1].drift and doc.withdrawn_at is None:
            current = in_force(doc, NOW, NOW)
            assert current is not None
            for subject, value in current.facts.items():
                pool.append(
                    Question(
                        "S2",
                        "current",
                        doc.number,
                        subject,
                        _ask(subject, doc.number),
                        NOW,
                        target=current.seq,
                        value=value,
                        changed_fact=_changed_before(doc, current, subject),
                    )
                )
    take("S2", pool)

    pool = []
    for doc in docs:
        if doc.revisions[-1].valid_from > NOW and doc.withdrawn_at is None:
            current = in_force(doc, NOW, NOW)
            assert current is not None
            for subject, value in current.facts.items():
                pool.append(
                    Question(
                        "S5-future",
                        "current",
                        doc.number,
                        subject,
                        _ask(subject, doc.number),
                        NOW,
                        target=current.seq,
                        value=value,
                        changed_fact=subject in dict(doc.revisions[-1].changes),
                    )
                )
    take("S5-future", pool)

    pool = []
    for doc in docs:
        for rev in doc.revisions:
            if rev.valid_from < rev.released_at - DAY:  # backdated: ask about the gap
                t = _safe_time(doc, rng, rev.valid_from + 1, rev.released_at - 1)
                for kind in ("valid", "recorded"):
                    r = NOW if kind == "valid" else t
                    target = in_force(doc, r, t)
                    for subject in [s for s, _ in rev.changes if s in rev.facts][:1] or list(
                        rev.facts
                    )[:1]:
                        answer = target.facts.get(subject) if target else None
                        if target is not None and answer is None:
                            continue
                        pool.append(
                            Question(
                                "S5-backdated",
                                kind,
                                doc.number,
                                subject,
                                _ask(subject, doc.number),
                                t,
                                target=target.seq if target else None,
                                value=answer,
                                changed_fact=True,
                            )
                        )
    take("S5-backdated", pool)

    for kind in ("valid", "recorded"):
        pool = []
        for doc in docs:
            first = doc.revisions[0].released_at
            for _ in range(3):
                t = _safe_time(doc, rng, first - 20 * DAY, NOW - DAY)
                target = in_force(doc, NOW if kind == "valid" else t, t)
                facts = target.facts if target else doc.revisions[0].facts
                subject = rng.choice(sorted(facts))
                pool.append(
                    Question(
                        f"S6-{kind}",
                        kind,
                        doc.number,
                        subject,
                        _ask(subject, doc.number),
                        t,
                        target=target.seq if target else None,
                        value=target.facts.get(subject) if target else None,
                        changed_fact=target is not None and _changed_before(doc, target, subject),
                    )
                )
        take(f"S6-{kind}", pool)

    pool = []
    for doc in docs:
        for rev in doc.revisions:
            if rev.released_at > NOW:
                continue
            subject = rng.choice(sorted(rev.facts))
            pool.append(
                Question(
                    "S6-revision",
                    "revision",
                    doc.number,
                    subject,
                    f"What does {rev.label} of {doc.number} say about the {subject}?",
                    NOW,
                    label_seq=rev.seq,
                    target=rev.seq,
                    value=rev.facts[subject],
                    changed_fact=_changed_before(doc, rev, subject),
                )
            )
    take("S6-revision", pool)

    pool = []
    for doc in docs:
        if doc.withdrawn_at is not None:
            last = doc.revisions[-1]
            for subject in last.facts:
                pool.append(
                    Question(
                        "S8",
                        "withdrawn",
                        doc.number,
                        subject,
                        _ask(subject, doc.number),
                        NOW,
                        target=None,
                        value=None,
                    )
                )
    take("S8", pool)
    workload.questions = out

    changes = []
    for doc in docs:
        pairs = [
            (a, b)
            for a, b in zip(doc.revisions, doc.revisions[1:], strict=False)
            if b.released_at <= NOW
        ]
        if pairs:
            old, new = rng.choice(pairs)
            truth = frozenset(subject for subject, _ in new.changes)
            changes.append(ChangeQuestion(doc.number, old.seq, new.seq, truth))
    rng.shuffle(changes)
    workload.change_questions = changes[: COUNTS["S7"]]

    eligible = [
        d.number
        for d in docs
        if len(d.revisions) >= 2
        and d.withdrawn_at is None
        and not d.revisions[-1].drift
        and d.revisions[-1].valid_from <= NOW
    ]
    rng.shuffle(eligible)
    traced = min(COUNTS["S3"], len(eligible) // 2)
    failing = min(COUNTS["S4"], len(eligible) - traced)
    workload.traced = set(eligible[:traced])
    workload.failing = set(eligible[traced : traced + failing])
