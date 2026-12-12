# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Synthetic engineering documents for the M6 benchmark: is a new file a revision? (ADR 0007).

Seeded and offline. Code only: generated data and results stay under ``bench/data/`` and
``bench/results/`` (gitignored). Every file of every night batch carries its ground truth: the
document family it belongs to, its revision number, and what kind of file it is.

- **Documents** look like engineering specifications: a header with a document number and
  revision code in one of five styles (one of them unreadable for the default extractor), a title,
  numbered sections, paragraphs drawn from six topic lexicons that overlap, tables rendered as
  text, requirement sentences that carry facts (a value with a unit), and a header and footer with
  page numbers on every page. Lengths: 5 to 200 pages at about 450 words per page.
- **Revisions** change the text by an edit size measured as the share of words removed plus added
  over twice the old length: tiny (under 2%), small (2 to 10%), medium (10 to 30%) and large (30
  to 60%). A format-noise layer (hyphenation, ligatures, header and footer changes, whitespace,
  OCR-style character errors at 0.5 to 3%) is applied to 30% of revisions on top of any size.
- **Renamed files:** 30% of revisions get a new file name and a new title; of those, 30% lose the
  identifier and 15% carry a changed one. 5% of the others keep name and title but change the
  identifier. 20% of families put the revision label in the file name, so every revision arrives
  under a new id with the same base name.
- **Hard negatives:** sibling documents from one template sharing 70 to 95% of the text (5% of them
  keep the template's document number by mistake), series documents (Part 1, Part 2) sharing front
  matter, documents whose numbers differ only in the last digits, synonym paraphrases of a
  document, and unrelated documents with the same title.
- **Duplicates:** byte-identical copies under new names, and text-identical re-exports (other
  bytes). Re-uploads of the same file under the same name the next night.
- **Night batches** of 5 to 40 files in random order; some families get two or three revisions in
  one night.
"""

from __future__ import annotations

import random
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace

DAY = 86_400_000
HOUR = 3_600_000
T0 = 1_767_225_600_000  # 2026-01-01T00:00:00Z
NAMESPACE = "m6"
WORDS_PER_PAGE = 450
CHUNK_WORDS = 150
BUCKETS = ("tiny", "small", "medium", "large")

# -- vocabulary ------------------------------------------------------------------------------

_GENERAL = [
    "assembly",
    "inspection",
    "procedure",
    "tolerance",
    "surface",
    "drawing",
    "supplier",
    "record",
    "batch",
    "sample",
    "acceptance",
    "test",
    "report",
    "operator",
    "tool",
    "fixture",
    "interval",
    "limit",
    "condition",
    "requirement",
    "method",
    "measurement",
    "deviation",
    "approval",
    "document",
    "revision",
    "release",
    "storage",
    "handling",
    "transport",
    "marking",
    "label",
    "package",
    "protection",
    "cleaning",
    "environment",
    "temperature",
    "humidity",
    "pressure",
    "load",
]
_TOPICS: dict[str, dict[str, Sequence[str]]] = {
    "pumps": {
        "components": [
            "impeller",
            "casing",
            "shaft",
            "seal",
            "bearing",
            "volute",
            "coupling",
            "diffuser",
            "wear-ring",
            "gland",
            "baseplate",
            "motor-adapter",
            "suction-flange",
            "discharge-flange",
            "drain-plug",
        ],
        "properties": [
            "flow-rate",
            "head",
            "efficiency",
            "vibration",
            "runout",
            "clearance",
            "torque",
            "speed",
            "leak-rate",
            "noise-level",
        ],
        "processes": ["balancing", "hydrostatic-testing", "alignment", "priming", "commissioning"],
        "materials": ["duplex-steel", "cast-iron", "bronze", "carbide", "ptfe"],
    },
    "valves": {
        "components": [
            "body",
            "bonnet",
            "stem",
            "disc",
            "seat",
            "gate",
            "ball",
            "actuator",
            "packing",
            "yoke",
            "gasket",
            "spring",
            "trim",
            "cage",
            "handwheel",
        ],
        "properties": [
            "shut-off-pressure",
            "seat-leakage",
            "stroke-time",
            "torque",
            "cv-value",
            "operating-pressure",
        ],
        "processes": ["shell-testing", "seat-testing", "lapping", "actuation-testing"],
        "materials": ["stainless-steel", "carbon-steel", "stellite", "graphite", "epdm"],
    },
    "electrical": {
        "components": [
            "cabinet",
            "busbar",
            "breaker",
            "relay",
            "terminal",
            "cable",
            "gland",
            "transformer",
            "contactor",
            "fuse",
            "panel",
            "earthing-bar",
            "meter",
            "enclosure",
            "feeder",
        ],
        "properties": [
            "rated-current",
            "insulation-resistance",
            "voltage-drop",
            "short-circuit-rating",
            "ip-rating",
            "temperature-rise",
        ],
        "processes": ["megger-testing", "wiring-check", "labelling", "torque-marking"],
        "materials": ["copper", "aluminium", "polycarbonate", "galvanised-steel", "xlpe"],
    },
    "structures": {
        "components": [
            "beam",
            "column",
            "bracket",
            "plate",
            "weld",
            "bolt",
            "anchor",
            "girder",
            "stiffener",
            "purlin",
            "brace",
            "splice",
            "baseplate",
            "gusset",
            "handrail",
        ],
        "properties": [
            "yield-strength",
            "deflection",
            "weld-size",
            "coating-thickness",
            "preload",
            "flatness",
        ],
        "processes": ["ultrasonic-testing", "blasting", "painting", "fit-up"],
        "materials": ["s355-steel", "s275-steel", "zinc-primer", "epoxy-coating", "grout"],
    },
    "software": {
        "components": [
            "module",
            "interface",
            "database",
            "scheduler",
            "logger",
            "parser",
            "api",
            "queue",
            "cache",
            "service",
            "controller",
            "adapter",
            "dashboard",
            "report-engine",
            "backup",
        ],
        "properties": [
            "response-time",
            "availability",
            "throughput",
            "error-rate",
            "retention-period",
            "memory-limit",
        ],
        "processes": ["code-review", "regression-testing", "deployment", "rollback"],
        "materials": ["container", "image", "script", "configuration", "schema"],
    },
    "hvac": {
        "components": [
            "chiller",
            "fan",
            "coil",
            "damper",
            "duct",
            "filter",
            "compressor",
            "condenser",
            "evaporator",
            "thermostat",
            "humidifier",
            "diffuser",
            "grille",
            "heat-exchanger",
        ],
        "properties": [
            "airflow",
            "cooling-capacity",
            "static-pressure",
            "noise-level",
            "supply-temperature",
            "filter-class",
        ],
        "processes": ["balancing", "leak-testing", "commissioning", "cleaning"],
        "materials": ["galvanised-sheet", "copper-tube", "mineral-wool", "aluminium-fin"],
    },
}
_UNITS = {
    "flow-rate": ("m3/h", 5, 900),
    "head": ("m", 5, 220),
    "efficiency": ("%", 40, 92),
    "vibration": ("mm/s", 1, 11),
    "runout": ("mm", 1, 9),
    "clearance": ("mm", 1, 25),
    "torque": ("Nm", 5, 600),
    "speed": ("rpm", 700, 3600),
    "leak-rate": ("ml/min", 1, 40),
    "noise-level": ("dB", 45, 95),
    "shut-off-pressure": ("bar", 2, 160),
    "seat-leakage": ("bubbles/min", 0, 40),
    "stroke-time": ("s", 2, 90),
    "cv-value": ("", 5, 900),
    "operating-pressure": ("bar", 2, 100),
    "rated-current": ("A", 6, 3200),
    "insulation-resistance": ("MOhm", 1, 500),
    "voltage-drop": ("%", 1, 8),
    "short-circuit-rating": ("kA", 6, 100),
    "ip-rating": ("IP", 20, 68),
    "temperature-rise": ("K", 10, 70),
    "yield-strength": ("MPa", 235, 460),
    "deflection": ("mm", 2, 60),
    "weld-size": ("mm", 3, 20),
    "coating-thickness": ("um", 60, 320),
    "preload": ("kN", 10, 400),
    "flatness": ("mm", 1, 10),
    "response-time": ("ms", 20, 2000),
    "availability": ("%", 95, 100),
    "throughput": ("req/s", 10, 5000),
    "error-rate": ("per million", 1, 500),
    "retention-period": ("days", 7, 3650),
    "memory-limit": ("MB", 64, 16384),
    "airflow": ("m3/h", 200, 40000),
    "cooling-capacity": ("kW", 5, 1500),
    "static-pressure": ("Pa", 50, 1500),
    "supply-temperature": ("degC", 6, 18),
    "filter-class": ("ISO ePM1 %", 50, 95),
}
_SYNONYMS = {
    "shall": "must",
    "inspection": "examination",
    "procedure": "method statement",
    "tolerance": "allowance",
    "surface": "face",
    "supplier": "vendor",
    "record": "log",
    "acceptance": "approval",
    "test": "trial",
    "operator": "technician",
    "tool": "instrument",
    "interval": "period",
    "limit": "bound",
    "condition": "state",
    "requirement": "provision",
    "measurement": "reading",
    "deviation": "nonconformity",
    "document": "file",
    "storage": "warehousing",
    "handling": "manipulation",
    "transport": "shipment",
    "marking": "identification",
    "package": "crate",
    "protection": "safeguarding",
    "cleaning": "washing",
    "checked": "verified",
    "before": "prior to",
    "after": "following",
    "each": "every",
    "verified": "confirmed",
    "installed": "fitted",
    "recorded": "logged",
    "replaced": "exchanged",
    "approved": "accepted",
    "kept": "retained",
}
_VERBS = [
    "inspected",
    "verified",
    "recorded",
    "cleaned",
    "measured",
    "replaced",
    "approved",
    "installed",
]
_HEADING_WORDS = [
    "Scope",
    "Normative references",
    "Terms and definitions",
    "General requirements",
    "Design",
    "Materials",
    "Manufacturing",
    "Inspection and testing",
    "Documentation",
    "Packing and transport",
    "Installation",
    "Commissioning",
    "Maintenance",
    "Quality assurance",
    "Safety",
    "Acceptance criteria",
]
HEADER_STYLES = ("labelled", "slash", "paired", "italian", "embedded")
"""How the first page prints the number and revision; ``embedded`` defeats the extractor."""


# -- the document model ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Block:
    """One heading, paragraph, table row or requirement sentence."""

    key: int
    kind: str
    text: str
    fact: tuple[str, str] | None = None

    @property
    def words(self) -> int:
        return len(self.text.split())


@dataclass(frozen=True, slots=True)
class Content:
    blocks: tuple[Block, ...]

    @property
    def words(self) -> int:
        return sum(block.words for block in self.blocks)

    def facts(self) -> dict[str, str]:
        return {b.fact[0]: b.fact[1] for b in self.blocks if b.fact is not None}


@dataclass(frozen=True, slots=True)
class Chunk:
    """One unit for the vector store: a few blocks of one page."""

    page: int
    index: int
    text: str
    facts: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class FileSpec:
    """One file of a night batch, with its ground truth."""

    file_id: int
    family: int
    seq: int
    """True revision number within the family (1, 2, ...)."""
    kind: str
    """``first``, ``revision``, ``hard-negative``, ``duplicate-bytes``, ``duplicate-text`` or
    ``reupload``."""
    doc_id: str
    title: str
    number: str | None
    """Document number printed in the header, ``None`` when absent."""
    rev_code: str
    header_style: str
    content: Content
    noise: int | None
    night: int
    released_at: int
    time_hint: int | None
    bucket: str | None = None
    edit_fraction: float | None = None
    renamed: bool = False
    label_in_name: bool = False
    id_change: str = "same"
    """``same``, ``absent`` (printed nothing or unreadable), ``changed`` (a new number)."""
    group: int | None = None
    group_kind: str = "solo"
    export: int = 0
    """Non-zero for a text-identical re-export: other bytes, same text."""
    day: float = 0.0
    """True release time in days after T0 (ground truth; ``time_hint`` may be missing)."""

    @property
    def is_detection_case(self) -> bool:
        """Files whose document id is new when they arrive (re-uploads keep their id)."""
        return self.kind != "reupload"


@dataclass
class Family:
    """One true document (a chain of revisions, possibly under several file names)."""

    family: int
    number: str
    topic: str
    group: int | None
    group_kind: str
    revisions: list[FileSpec] = field(default_factory=list)


@dataclass
class Corpus:
    seed: int
    families: dict[int, Family]
    files: list[FileSpec]
    nights: list[list[int]]
    """File ids per night, in arrival (random) order."""
    now: int

    def night_files(self, night: int) -> list[FileSpec]:
        by_id = {spec.file_id: spec for spec in self.files}
        return [by_id[i] for i in self.nights[night]]


# -- rendering ------------------------------------------------------------------------------


def _header_line(spec: FileSpec) -> str:
    number, code = spec.number, spec.rev_code
    if number is None:
        return f"Issue date: night {spec.night}"
    return {
        "labelled": f"Document No.: {number}   Revision: {code}",
        "slash": f"Doc. No. {number} / Rev. {code}",
        "paired": f"{number} Rev {code}",
        "italian": f"Documento n. {number} Rev. {code}",
        "embedded": f"Specification {number} ({code})",
    }[spec.header_style]


def _noisy(text: str, rng: random.Random, rate: float) -> str:
    """OCR-style errors, hyphenation, ligatures and spacing on one block of text."""
    words = text.split(" ")
    out: list[str] = []
    for original in words:
        word = original
        if len(word) > 8 and rng.random() < 0.02:
            cut = rng.randrange(3, len(word) - 3)
            word = f"{word[:cut]}-\n{word[cut:]}"
        if "fi" in word and rng.random() < 0.3:
            word = word.replace("fi", "ﬁ")
        if "fl" in word and rng.random() < 0.3:
            word = word.replace("fl", "ﬂ")
        chars = list(word)
        for i, char in enumerate(chars):
            if char.isalnum() and rng.random() < rate:
                chars[i] = {"m": "rn", "l": "1", "o": "0", "e": "c", "i": "l", "a": "o"}.get(
                    char, char
                )
        out.append("".join(chars))
        if rng.random() < 0.01:
            out.append("")
    return " ".join(out)


def render(spec: FileSpec) -> tuple[str, list[Chunk]]:
    """The file's text (pages separated by form feeds) and its chunks."""
    rng = random.Random(spec.noise) if spec.noise is not None else None
    rate = rng.uniform(0.005, 0.03) if rng is not None else 0.0
    blocks = list(spec.content.blocks)
    pages: list[list[Block]] = [[]]
    count = 0
    for block in blocks:
        if count >= WORDS_PER_PAGE and block.kind != "row":
            pages.append([])
            count = 0
        pages[-1].append(block)
        count += block.words
    total = len(pages)
    texts: list[str] = []
    chunks: list[Chunk] = []
    footer = (
        "Page {n} of {total}" if rng is None or rng.random() < 0.5 else "{title} - page {n}/{total}"
    )
    for number, page in enumerate(pages, start=1):
        lines = [
            f"{spec.title} | {spec.number or ''} Rev {spec.rev_code}".replace("|  Rev", "| Rev")
        ]
        if number == 1:
            lines += [spec.title.upper(), _header_line(spec)]
        current: list[str] = []
        facts: list[tuple[str, str]] = []
        words = 0

        def flush() -> None:
            nonlocal current, facts, words
            if current:
                chunks.append(Chunk(number, len(chunks), "\n".join(current), tuple(facts)))
            current, facts, words = [], [], 0

        for block in page:
            text = block.text if rng is None else _noisy(block.text, rng, rate)
            if block.kind == "heading" or words + block.words > CHUNK_WORDS:
                flush()
            current.append(text)
            words += block.words
            if block.fact is not None:
                facts.append(block.fact)
            lines.append(text)
        flush()
        lines.append(footer.format(n=number, total=total, title=spec.title))
        texts.append("\n".join(lines))
    return "\n\f\n".join(texts), chunks


def file_bytes(spec: FileSpec, text: str) -> bytes:
    """What the host receives: the text, plus an export marker for a re-export."""
    data = text.encode()
    return data + f"\x00export:{spec.export}".encode() if spec.export else data


# -- content generation ---------------------------------------------------------------------


class _Writer:
    """Draws blocks for one document from its topic and product name."""

    def __init__(self, rng: random.Random, topic: str, product: str, keys: Iterator[int]) -> None:
        self.rng = rng
        self.topic = topic
        self.product = product
        self.keys = keys
        self.lex = _TOPICS[topic]
        self.used: set[str] = set()
        self.requirement = 0

    def _component(self) -> str:
        if self.rng.random() < 0.2:
            other = _TOPICS[self.rng.choice(list(_TOPICS))]
            return self.rng.choice(list(other["components"]))
        return self.rng.choice(list(self.lex["components"]))

    def sentence(self) -> str:
        rng = self.rng
        general = rng.choice(_GENERAL)
        templates = (
            "The {c} of the {p} shall be {v} by the {g} team before {pr}.",
            "Each {c} shall be {v} against drawing {d} and the result recorded in the {g} log.",
            "{C} parts made of {m} shall be protected during {g} and {pr}.",
            "Step {n}: the operator shall check the {c} and report any {g} deviation within {h} "
            "hours.",
            "The supplier shall keep the {g} records of every {c} for {y} years after delivery.",
            "During {pr} the {c} of the {p} shall not exceed the {g} limit given in table {t}.",
            "Where the {c} is replaced, the {g} procedure shall be repeated and {v} again.",
        )
        component = self._component()
        return rng.choice(templates).format(
            c=component,
            C=component.capitalize(),
            p=self.product,
            v=rng.choice(_VERBS),
            g=general,
            pr=rng.choice(list(self.lex["processes"])),
            d=f"{rng.randint(100, 999)}-{rng.randint(10, 99)}",
            m=rng.choice(list(self.lex["materials"])),
            n=rng.randint(1, 60),
            h=rng.randint(2, 72),
            y=rng.randint(2, 30),
            t=rng.randint(1, 40),
        )

    def paragraph(self) -> Block:
        sentences = " ".join(self.sentence() for _ in range(self.rng.randint(3, 6)))
        return Block(next(self.keys), "para", sentences)

    def fact(self) -> Block:
        rng = self.rng
        while True:
            prop = rng.choice(list(self.lex["properties"]))
            component = rng.choice(list(self.lex["components"]))
            code = f"{component[:2].upper()}{rng.randint(1, 99)}"
            subject = f"{prop.replace('-', ' ')} of the {component} {code}"
            if subject not in self.used:
                self.used.add(subject)
                break
        unit, low, high = _UNITS.get(prop, ("", 1, 100))
        value = f"{rng.randint(low, high)} {unit}".strip()
        self.requirement += 1
        text = f"R-{self.requirement:03d}: The {subject} of the {self.product} shall be {value}."
        return Block(next(self.keys), "fact", text, (subject, value))

    def row(self) -> Block:
        rng = self.rng
        component = self._component()
        prop = rng.choice(list(self.lex["properties"]))
        unit, low, high = _UNITS.get(prop, ("", 1, 100))
        text = (
            f"| {component} | {prop} | {rng.randint(low, high)} {unit} | {rng.choice(_GENERAL)} |"
        )
        return Block(next(self.keys), "row", text)

    def heading(self, number: int) -> Block:
        return Block(next(self.keys), "heading", f"{number}. {self.rng.choice(_HEADING_WORDS)}")

    def section(self, number: int, words: int) -> list[Block]:
        blocks = [self.heading(number)]
        count = 0
        while count < words:
            roll = self.rng.random()
            block = self.fact() if roll < 0.18 else self.row() if roll < 0.28 else self.paragraph()
            blocks.append(block)
            count += block.words
        return blocks

    def document(self, pages: int) -> Content:
        target = pages * WORDS_PER_PAGE
        sections = max(3, min(16, pages // 3 + 3))
        blocks: list[Block] = []
        for number in range(1, sections + 1):
            blocks += self.section(number, target // sections)
        return Content(tuple(blocks))


def _pages(rng: random.Random) -> int:
    roll = rng.random()
    if roll < 0.60:
        return rng.randint(5, 12)
    if roll < 0.85:
        return rng.randint(13, 40)
    if roll < 0.97:
        return rng.randint(41, 100)
    return rng.randint(101, 200)


def _edit_fraction(old: Content, new: Content) -> float:
    old_keys = {block.key: block for block in old.blocks}
    new_keys = {block.key: block for block in new.blocks}
    removed = sum(block.words for key, block in old_keys.items() if key not in new_keys)
    added = sum(block.words for key, block in new_keys.items() if key not in old_keys)
    return (removed + added) / (2 * max(1, old.words))


def _bucket(fraction: float) -> str:
    if fraction < 0.02:
        return "tiny"
    if fraction < 0.10:
        return "small"
    if fraction < 0.30:
        return "medium"
    return "large"


def revise(content: Content, writer: _Writer, intent: str) -> Content:
    """A new revision with an edit of the intended size (the size is measured afterwards)."""
    rng = writer.rng
    blocks = list(content.blocks)
    body = [i for i, block in enumerate(blocks) if block.kind != "heading"]

    def change_values(count: int) -> None:
        facts = [i for i in body if blocks[i].fact is not None]
        for i in rng.sample(facts, min(count, len(facts))):
            block = blocks[i]
            assert block.fact is not None
            subject, value = block.fact
            number, _, unit = value.partition(" ")
            new_value = f"{int(number) + rng.randint(1, 9)} {unit}".strip()
            blocks[i] = Block(
                next(writer.keys),
                "fact",
                block.text.replace(f" {value}.", f" {new_value}."),
                (subject, new_value),
            )

    def replace_share(share: float) -> None:
        targets = rng.sample(body, max(1, int(share * len(body))))
        for i in targets:
            kind = blocks[i].kind
            blocks[i] = (
                writer.fact()
                if kind == "fact"
                else writer.row()
                if kind == "row"
                else (writer.paragraph())
            )

    total_words = max(1, content.words)
    if intent == "tiny":
        change_values(rng.randint(1, 2))
        para = [i for i in body if blocks[i].kind == "para" and blocks[i].words > 20]
        budget = int(0.004 * total_words)
        for i in rng.sample(para, min(len(para), max(1, budget // 40))):
            words = blocks[i].text.split()
            j = rng.randrange(len(words))
            words[j] = rng.choice(_GENERAL)
            blocks[i] = Block(next(writer.keys), "para", " ".join(words))
    elif intent == "small":
        change_values(rng.randint(1, 3))
        replace_share(rng.uniform(0.02, 0.07))
    elif intent == "medium":
        change_values(rng.randint(2, 4))
        replace_share(rng.uniform(0.04, 0.10))
        inserts = max(1, int(rng.uniform(0.04, 0.12) * len(body)))
        for _ in range(inserts):
            blocks.insert(rng.randrange(1, len(blocks) + 1), writer.paragraph())
        removals = [i for i, b in enumerate(blocks) if b.kind == "para"]
        for i in sorted(rng.sample(removals, max(1, len(removals) // 20)), reverse=True):
            del blocks[i]
        heads = [i for i, b in enumerate(blocks) if b.kind == "heading"]
        if len(heads) > 3:
            a = rng.randrange(1, len(heads) - 1)
            start, end = heads[a], heads[a + 1]
            section = blocks[start:end]
            del blocks[start:end]
            at = heads[rng.randrange(0, len(heads) - 1)]
            blocks[at:at] = section
    else:
        change_values(rng.randint(3, 6))
        replace_share(rng.uniform(0.32, 0.48))
        number = sum(1 for b in blocks if b.kind == "heading") + 1
        blocks += writer.section(number, int(0.12 * total_words))
    return Content(tuple(blocks))


# -- corpus ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sizes:
    solo: int = 80
    siblings: int = 130
    series: int = 40
    prefix: int = 40
    paraphrase: int = 40
    same_title: int = 40


SMALL = Sizes(solo=10, siblings=8, series=3, prefix=3, paraphrase=3, same_title=3)
"""A small corpus for tests and development runs."""


def _title(rng: random.Random, topic: str, product: str) -> str:
    kind = rng.choice(("Technical specification", "Procurement specification", "Test procedure",
                       "Installation requirements", "Design specification"))  # fmt: skip
    subject = rng.choice(list(_TOPICS[topic]["components"])).replace("-", " ")
    return f"{kind} for the {product} {subject}"


def _retitle(rng: random.Random, title: str) -> str:
    words = title.split(" for the ")
    if len(words) == 2 and rng.random() < 0.6:
        return f"{words[1].capitalize()} - {words[0].lower()}"
    return f"{title} (updated)"


def _number(rng: random.Random, prefix: str) -> str:
    return f"{prefix}-{rng.choice(('SPC', 'TPR', 'REQ', 'DSN'))}-{rng.randint(1000, 9999)}"


def _paraphrase(content: Content, rng: random.Random, keys: Iterator[int]) -> Content:
    """Synonym substitution and sentence reordering, no model involved."""
    out: list[Block] = []
    for block in content.blocks:
        if block.kind == "para":
            sentences = re.split(r"(?<=\.) ", block.text)
            rng.shuffle(sentences)
            words = " ".join(sentences).split(" ")
            words = [_SYNONYMS.get(word, word) if rng.random() < 0.8 else word for word in words]
            out.append(Block(next(keys), "para", " ".join(words)))
        elif block.kind == "fact" and block.fact is not None:
            out.append(Block(next(keys), "fact", block.text.replace("shall be", "must be"),
                             block.fact))  # fmt: skip
        else:
            out.append(Block(next(keys), block.kind, block.text))
    return Content(tuple(out))


def generate(seed: int, sizes: Sizes = Sizes(), *, nights_start: int = 0) -> Corpus:
    """Build one split: families, revisions, files and night batches."""
    rng = random.Random(seed)
    counter = iter(range(10**9))
    prefixes = [f"{chr(65 + rng.randrange(26))}{chr(65 + rng.randrange(26))}{i}" for i in range(9)]
    families: dict[int, Family] = {}
    drafts: list[tuple[Family, Content, _Writer, str, str, int]] = []
    group_id = 0

    def new_family(topic: str, number: str, group: int | None, kind: str) -> Family:
        family = Family(len(families) + 1, number, topic, group, kind)
        families[family.family] = family
        return family

    def writer_for(topic: str, product: str) -> _Writer:
        return _Writer(random.Random(rng.random()), topic, product, counter)

    for _ in range(sizes.solo):
        topic = rng.choice(list(_TOPICS))
        product = f"{rng.choice('PVKMTXR')}-{rng.randint(10, 990)}"
        writer = writer_for(topic, product)
        family = new_family(topic, _number(rng, rng.choice(prefixes)), None, "solo")
        drafts.append((family, writer.document(_pages(rng)), writer, _title(rng, topic, product),
                       product, 0))  # fmt: skip

    for _ in range(sizes.siblings):
        group_id += 1
        topic = rng.choice(list(_TOPICS))
        base_product = f"{rng.choice('PVKMTXR')}-{rng.randint(10, 990)}"
        template_writer = writer_for(topic, base_product)
        template = template_writer.document(_pages(rng))
        base_number = _number(rng, rng.choice(prefixes))
        title = _title(rng, topic, base_product)
        for index in range(rng.choice((2, 3, 3, 4))):
            product = base_product if index == 0 else f"{base_product[:2]}{rng.randint(10, 990)}"
            writer = writer_for(topic, product)
            share = rng.uniform(0.70, 0.95)
            blocks = [
                Block(next(counter), b.kind, b.text.replace(base_product, product), b.fact)
                for b in template.blocks
            ]
            if index:
                body = [i for i, b in enumerate(blocks) if b.kind != "heading"]
                for i in rng.sample(body, int((1 - share) * len(body))):
                    blocks[i] = writer.fact() if blocks[i].kind == "fact" else writer.paragraph()
                for i, block in enumerate(blocks):
                    if block.fact is not None and rng.random() < 0.5:
                        subject, value = block.fact
                        number, _, unit = value.partition(" ")
                        new_value = f"{int(number) + rng.randint(1, 20)} {unit}".strip()
                        blocks[i] = Block(next(counter), "fact",
                                          block.text.replace(f" {value}.", f" {new_value}."),
                                          (subject, new_value))  # fmt: skip
            copied = index and rng.random() < 0.05
            number = (
                base_number
                if copied
                else (base_number[:-4] + f"{(int(base_number[-4:]) + index) % 10000:04d}")
            )
            family = new_family(topic, number, group_id, "siblings")
            writer.used |= {b.fact[0] for b in blocks if b.fact is not None}
            drafts.append((family, Content(tuple(blocks)), writer,
                           title.replace(base_product, product), product, index))  # fmt: skip

    for _ in range(sizes.series):
        group_id += 1
        topic = rng.choice(list(_TOPICS))
        product = f"{rng.choice('PVKMTXR')}-{rng.randint(10, 990)}"
        front_writer = writer_for(topic, product)
        front = front_writer.document(max(2, _pages(rng) // 3)).blocks
        base = _number(rng, rng.choice(prefixes))
        title = _title(rng, topic, product)
        for part in range(1, rng.choice((2, 3, 3)) + 1):
            part_topic = rng.choice(list(_TOPICS))
            writer = writer_for(part_topic, product)
            part_blocks = writer.document(_pages(rng)).blocks
            content = Content(tuple(Block(next(counter), b.kind, b.text, b.fact) for b in front)
                              + part_blocks)  # fmt: skip
            family = new_family(part_topic, f"{base}-{part}", group_id, "series")
            writer.used |= {b.fact[0] for b in content.blocks if b.fact is not None}
            drafts.append((family, content, writer, f"{title} - Part {part}", product, part - 1))

    for kind, count in (("prefix", sizes.prefix), ("paraphrase", sizes.paraphrase),
                        ("same-title", sizes.same_title)):  # fmt: skip
        for _ in range(count):
            group_id += 1
            topic = rng.choice(list(_TOPICS))
            product = f"{rng.choice('PVKMTXR')}-{rng.randint(10, 990)}"
            writer = writer_for(topic, product)
            first = writer.document(_pages(rng))
            number = _number(rng, rng.choice(prefixes))
            title = _title(rng, topic, product)
            family = new_family(topic, number, group_id, kind)
            drafts.append((family, first, writer, title, product, 0))
            if kind == "prefix":
                other_topic = rng.choice([t for t in _TOPICS if t != topic])
                other_product = f"{rng.choice('PVKMTXR')}-{rng.randint(10, 990)}"
                other_writer = writer_for(other_topic, other_product)
                second = other_writer.document(_pages(rng))
                other_number = number[:-4] + f"{(int(number[-4:]) + 1) % 10000:04d}"
                other_title = _title(rng, other_topic, other_product)
            elif kind == "paraphrase":
                other_writer, other_product = writer, product
                second = _paraphrase(first, random.Random(rng.random()), counter)
                other_number = _number(rng, rng.choice(prefixes))
                other_title = f"{title} - operating summary"
            else:
                other_topic = rng.choice([t for t in _TOPICS if t != topic])
                other_product = f"{rng.choice('PVKMTXR')}-{rng.randint(10, 990)}"
                other_writer = writer_for(other_topic, other_product)
                second = other_writer.document(_pages(rng))
                other_number = _number(rng, rng.choice(prefixes))
                other_title = title
            other = new_family(topic, other_number, group_id, kind)
            other_writer.used |= {b.fact[0] for b in second.blocks if b.fact is not None}
            drafts.append((other, second, other_writer, other_title, other_product, 1))

    files = _revisions_and_files(rng, drafts, counter)
    return _schedule(rng, seed, families, files, nights_start)


def _file_name(rng: random.Random, number: str, title: str, style: int, code: str) -> str:
    short = " ".join(title.split()[-3:])
    names = (f"{number} {short}.pdf", f"{short} {number}.pdf", f"{title}.pdf",
             f"{short} Rev {code}.pdf")  # fmt: skip
    return names[style]


def _revisions_and_files(
    rng: random.Random,
    drafts: list[tuple[Family, Content, _Writer, str, str, int]],
    counter: Iterator[int],
) -> list[FileSpec]:
    """Revision chains, file names, identifiers and duplicates; times are set by the schedule."""
    files: list[FileSpec] = []
    for family, first_content, writer, title, _product, member in drafts:
        content = first_content
        hard = family.group is not None and member > 0
        count = rng.choices(
            (1, 2, 3, 4), (0.45, 0.3, 0.15, 0.1) if hard else (0.25, 0.3, 0.25, 0.2)
        )[0]
        label_in_name = rng.random() < 0.2
        style = 3 if label_in_name else rng.randrange(3)
        folder = f"{family.topic}/project-{rng.randint(1, 400):03d}"
        header = rng.choice(HEADER_STYLES)
        letters = rng.random() < 0.6
        number: str | None = family.number
        current_title = title
        name = f"{folder}/{_file_name(rng, family.number, title, style, 'A' if letters else '1')}"
        for seq in range(1, count + 1):
            code = chr(64 + seq) if letters else str(seq)
            renamed = seq > 1 and rng.random() < 0.30
            id_change = "same"
            bucket = fraction = None
            if seq > 1:
                intent = rng.choices(BUCKETS, (0.25, 0.30, 0.30, 0.15))[0]
                new_content = revise(content, writer, intent)
                fraction = _edit_fraction(content, new_content)
                bucket = _bucket(fraction)
                content = new_content
                if renamed:
                    current_title = _retitle(rng, current_title)
                    roll = rng.random()
                    if roll < 0.30:
                        id_change = "absent"
                    elif roll < 0.45:
                        id_change = "changed"
                elif rng.random() < 0.05:
                    id_change = "changed"
                if id_change == "changed":
                    number = _number(rng, family.number.split("-")[0])
                elif id_change == "absent":
                    number = None
                elif number is None:
                    number = family.number
            if renamed:
                if rng.random() < 0.2:
                    folder = f"{family.topic}/project-{rng.randint(1, 400):03d}"
                name = f"{folder}/{_file_name(rng, family.number, current_title, rng.randrange(3), code)}"
            elif label_in_name:
                name = f"{folder}/{_file_name(rng, family.number, current_title, 3, code)}"
            spec = FileSpec(
                file_id=next(counter),
                family=family.family,
                seq=seq,
                kind="first"
                if seq == 1 and not hard
                else "hard-negative"
                if seq == 1
                else "revision",
                doc_id=name
                if seq == 1 or renamed or label_in_name
                else family.revisions[-1].doc_id,
                title=current_title,
                number=number,
                rev_code=code,
                header_style=header,
                content=content,
                noise=rng.randrange(10**9) if seq > 1 and rng.random() < 0.30 else None,
                night=0,
                released_at=0,
                time_hint=None,
                bucket=bucket,
                edit_fraction=fraction,
                renamed=renamed,
                label_in_name=label_in_name and seq > 1,
                id_change=id_change,
                group=family.group,
                group_kind=family.group_kind,
            )
            family.revisions.append(spec)
            files.append(spec)
    return files


def _schedule(
    rng: random.Random,
    seed: int,
    families: dict[int, Family],
    files: list[FileSpec],
    nights_start: int,
) -> Corpus:
    """Release times, copies and night batches of 5 to 40 files."""
    order: list[tuple[float, int]] = []  # (day, file id)
    by_id = {spec.file_id: spec for spec in files}
    group_days: dict[int, set[int]] = {}
    starts: dict[int, float] = {}
    for family in families.values():
        while True:
            start = rng.uniform(0, 300)
            if family.group is None or int(start) not in group_days.get(family.group, set()):
                break
        if family.group is not None:
            group_days.setdefault(family.group, set()).add(int(start))
        starts[family.family] = start
        day = start
        for spec in family.revisions:
            order.append((day, spec.file_id))
            day += rng.uniform(0.02, 0.2) if rng.random() < 0.10 else rng.uniform(2, 40)
    order.sort()
    # In a group of look-alike documents, the first to arrive is a plain first upload; the
    # first upload of every later member is a hard negative.
    earliest: dict[int, int] = {}
    for family in sorted(families.values(), key=lambda f: starts[f.family]):
        if family.group is not None:
            earliest.setdefault(family.group, family.family)
    for family in families.values():
        first = family.revisions[0]
        hard = family.group is not None and earliest[family.group] != family.family
        by_id[first.file_id] = replace(first, kind="hard-negative" if hard else "first")
        family.revisions[0] = by_id[first.file_id]
    extras: list[tuple[float, FileSpec]] = []
    counter = max(by_id) + 1
    for day, file_id in order:
        spec = by_id[file_id]
        roll = rng.random()
        if roll < 0.04:
            folder, _, base = spec.doc_id.rpartition("/")
            extras.append((day + rng.uniform(0, 3), replace(spec, file_id=counter,
                           kind="duplicate-bytes", doc_id=f"{folder}/Copy of {base}")))  # fmt: skip
            counter += 1
        elif roll < 0.07:
            stem = spec.doc_id.removesuffix(".pdf")
            extras.append((day + rng.uniform(0, 3), replace(spec, file_id=counter,
                           kind="duplicate-text", doc_id=f"{stem} (export).pdf",
                           export=counter)))  # fmt: skip
            counter += 1
        elif roll < 0.10:
            extras.append((day + 1.0, replace(spec, file_id=counter, kind="reupload")))
            counter += 1
    timeline = sorted([(day, by_id[i]) for day, i in order] + extras, key=lambda item: item[0])
    nights: list[list[int]] = []
    final: list[FileSpec] = []
    position = 0
    night = nights_start
    while position < len(timeline):
        size = rng.randint(5, 40)
        batch = timeline[position : position + size]
        position += len(batch)
        while (
            position < len(timeline)
            and timeline[position][0] - batch[-1][0] < 0.25
            and timeline[position][1].family in {spec.family for _, spec in batch}
        ):
            batch.append(timeline[position])  # keep a same-day chain in one night
            position += 1
        released = T0 + (night + 1) * DAY + 2 * HOUR
        ids = []
        for offset, (day, spec) in enumerate(batch):
            hint = None if rng.random() < 0.15 else T0 + int(day * DAY)
            final.append(replace(spec, night=night, released_at=released + offset * 60_000,
                                 time_hint=hint, day=day))  # fmt: skip
            ids.append(spec.file_id)
        rng.shuffle(ids)
        nights.append(ids)
        night += 1
    final, nights = _copies_after_originals(rng, final, nights)
    night = len(nights) + nights_start
    finals = {spec.file_id: spec for spec in final}
    for family in families.values():
        family.revisions = [finals[spec.file_id] for spec in family.revisions]
    now = T0 + (night + 2) * DAY
    return Corpus(seed, families, sorted(final, key=lambda s: s.file_id), nights, now)


def _copies_after_originals(
    rng: random.Random, files: list[FileSpec], nights: list[list[int]]
) -> tuple[list[FileSpec], list[list[int]]]:
    """Move every copy (bytes or text) to a night after its original's, so that which file is the
    original never depends on the order inside a batch."""
    by_id = {spec.file_id: spec for spec in files}
    original_night = {
        (spec.family, spec.seq): spec.night
        for spec in files
        if spec.kind not in ("duplicate-bytes", "duplicate-text", "reupload")
    }
    nights = [list(ids) for ids in nights]
    for index in range(len(nights)):
        for file_id in list(nights[index]):
            spec = by_id[file_id]
            if spec.kind not in ("duplicate-bytes", "duplicate-text"):
                continue
            if original_night[(spec.family, spec.seq)] < spec.night:
                continue
            nights[index].remove(file_id)
            if index + 1 == len(nights):
                nights.append([])
            nights[index + 1].insert(rng.randrange(len(nights[index + 1]) + 1), file_id)
            first = nights_released(spec.night + 1)
            by_id[file_id] = replace(spec, night=spec.night + 1, released_at=first + 59 * 60_000)
    return list(by_id.values()), nights


def nights_released(night: int) -> int:
    """When the batch of a night is registered."""
    return T0 + (night + 1) * DAY + 2 * HOUR


def hard_negative_count(corpus: Corpus) -> int:
    return sum(1 for spec in corpus.files if spec.kind == "hard-negative")


def stats(corpus: Corpus) -> dict[str, object]:
    files = corpus.files
    kinds: dict[str, int] = {}
    for spec in files:
        kinds[spec.kind] = kinds.get(spec.kind, 0) + 1
    buckets: dict[str, int] = {}
    for spec in files:
        if spec.kind == "revision" and spec.bucket:
            buckets[spec.bucket] = buckets.get(spec.bucket, 0) + 1
    pages = [
        len(render(spec)[0].split("\f"))
        for spec in files
        if spec.kind in ("first", "hard-negative")
    ]
    return {
        "families": len(corpus.families),
        "files": len(files),
        "nights": len(corpus.nights),
        "kinds": kinds,
        "edit_buckets": buckets,
        "renamed": sum(spec.renamed for spec in files if spec.kind == "revision"),
        "label_in_name": sum(spec.label_in_name for spec in files if spec.kind == "revision"),
        "noisy": sum(spec.noise is not None for spec in files if spec.kind == "revision"),
        "pages_first_uploads": {
            "min": min(pages),
            "max": max(pages),
            "mean": round(sum(pages) / len(pages), 1),
        },
        "batch_sizes": {"min": min(map(len, corpus.nights)), "max": max(map(len, corpus.nights))},
    }
