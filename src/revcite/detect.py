# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Revision detection rules (ADR 0007): from the evidence about each candidate to one outcome.

The registry gathers the evidence (layers L0 to L4, see :meth:`revcite.Registry.plan`); this
module decides, with no input or output of its own, so the rules can be tested one by one.

Rules for an automatic link (outcome ``new_revision`` through a link), checked per candidate:

- **source_id**: the host-supplied source id (L1) equals the candidate's.
- **identifier**: same document number (L2), no conflicting revision code, and the content
  reaches a low floor (L3 or calibrated L4).
- **content**: no document-number pair at all (absent on at least one side), the text score (L3)
  and the vector score (L4, calibrated for the probe's model) both reach their high thresholds.
  Without usable vectors, the text score alone must reach ``text_only_high``.

and for the whole decision:

- exactly one candidate meets a rule, and no other candidate is close (a second candidate
  within ``close_margin`` of the best score, or meeting a rule too, makes the file unsure);
- a file name alone never links, and never lowers any threshold;
- automatic links are off unless the host asks for them (``auto_link=True``): by default a
  would-be link becomes pending. M6's pre-registered benchmark killed automatic linking
  (2 false links in 212, above the 0.5% limit), so it is opt-in.

A candidate with evidence above a low threshold, an agreeing identifier, or only a similar file
name, is *flagged*: the file is then ``unsure``, registered as its own document with pending links
to the flagged candidates. Nothing close: ``new_document``.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace

from revcite.model import CandidateEvidence

__all__ = ["DETECTOR_VERSION", "Candidate", "DetectorConfig", "Verdict", "decide"]

DETECTOR_VERSION = "detect-v1"
NEVER = 2.0
"""A threshold no score reaches: the rule is switched off."""

_RULE_RANK = {"source_id": 0, "identifier": 1, "content": 2}


@dataclass(frozen=True, slots=True)
class DetectorConfig:
    """Thresholds and switches of revision detection. Every decision records them.

    The defaults were calibrated on the calibration split of the M6 benchmark (synthetic data,
    seed 20261205, ``bench/m6_calibrate.py``) and frozen in ``bench/PREREGISTRATION-M6.md``. The
    vector thresholds hold only for the embedding model they were calibrated with
    (``embedding_model``): with any other model, vector overlap can flag a file for review but
    never supports an automatic link. Recalibrate with reviewer labels
    (:meth:`revcite.Registry.link_labels`) before trusting other values.
    """

    version: str = DETECTOR_VERSION
    text_low: float = 0.37
    """L3 two-way containment from which a candidate is flagged."""
    text_high: float = 0.62
    """L3 threshold of the content rule, together with ``vector_high``."""
    text_only_high: float = 0.94
    """L3 threshold of the content rule when no calibrated vectors are available."""
    vector_low: float = 0.18
    """L4 two-way coverage from which a candidate is flagged."""
    vector_high: float = 0.91
    identifier_text_floor: float = 0.76
    """Content floor of the identifier rule on L3."""
    identifier_vector_floor: float = 0.63
    """Content floor of the identifier rule on L4 (calibrated vectors only)."""
    close_margin: float = 0.10
    cutoff: float = 0.95
    """Cosine similarity from which two chunks count as matching (L4)."""
    sample: int = 32
    """Chunks of the new document sent to the probe, spread over the document."""
    neighbours: int = 16
    """Nearest units asked for per sampled chunk."""
    max_candidates: int = 5
    embedding_model: str = "revcite-bench-hash-384"
    """The embedding model the vector thresholds were calibrated for."""
    use_source_id: bool = True
    use_identifiers: bool = True
    use_text: bool = True
    use_vectors: bool = True

    def __post_init__(self) -> None:
        """Check the values."""
        if not 0 < self.sample <= 256 or not 0 < self.neighbours <= 256:
            raise ValueError("sample and neighbours must be between 1 and 256")
        if not 0 < self.max_candidates <= 50:
            raise ValueError("max_candidates must be between 1 and 50")
        if self.text_low > self.text_high or self.vector_low > self.vector_high:
            raise ValueError("a low threshold must not exceed its high threshold")

    def thresholds(self) -> dict[str, float]:
        """The numbers that decide, as recorded in every decision's evidence."""
        return {
            "text_low": self.text_low,
            "text_high": self.text_high,
            "text_only_high": self.text_only_high,
            "vector_low": self.vector_low,
            "vector_high": self.vector_high,
            "identifier_text_floor": self.identifier_text_floor,
            "identifier_vector_floor": self.identifier_vector_floor,
            "close_margin": self.close_margin,
            "cutoff": self.cutoff,
        }


@dataclass(frozen=True, slots=True)
class Candidate:
    """Everything known about one candidate document (a document in force now)."""

    doc_key: str
    namespace: str
    doc_id: str
    seq: int
    label: str | None
    jaccard: float | None = None
    new_in_old: float | None = None
    old_in_new: float | None = None
    coverage_new: float | None = None
    coverage_old: float | None = None
    vector_calibrated: bool = False
    source_id: bool = False
    doc_number: str = "absent"
    revision: str = "absent"
    same_revision_other_content: bool = False
    xmp: bool = False
    same_name: bool = False
    busy: bool = False
    """The candidate has a scheduled revision, a scheduled end or a change in progress."""
    conflicts: tuple[str, ...] = field(default=())
    unordered: bool = False
    """Registered earlier in the same batch, and nobody knows which of the two files is newer."""

    @property
    def text_score(self) -> float | None:
        """Two-way text containment (L3)."""
        if self.new_in_old is None or self.old_in_new is None:
            return None
        return min(self.new_in_old, self.old_in_new)

    @property
    def vector_score(self) -> float | None:
        """Two-way vector coverage (L4)."""
        if self.coverage_new is None or self.coverage_old is None:
            return None
        return min(self.coverage_new, self.coverage_old)

    def score(self) -> float:
        """The score candidates are ranked by: vector coverage if known, else text."""
        vector = self.vector_score
        if vector is not None:
            return vector
        text = self.text_score
        return text if text is not None else 0.0


@dataclass(frozen=True, slots=True)
class Verdict:
    """The outcome of :func:`decide`."""

    decision: str
    """``new_revision`` (an automatic link to ``best``), ``unsure`` or ``new_document``."""
    best: Candidate | None
    pending: tuple[Candidate, ...]
    rule: str | None
    reasons: tuple[str, ...]
    evidence: tuple[CandidateEvidence, ...]
    layers: tuple[str, ...]


def _assess(candidate: Candidate, config: DetectorConfig) -> tuple[str, str | None, list[str]]:
    """The candidate's level (``auto``, ``flag``, ``none``), the rule it meets, and conflicts."""
    conflicts: list[str] = []
    if candidate.doc_number == "conflict":
        conflicts.append("identifier-conflict")
    if candidate.revision == "older":
        conflicts.append("older-revision-code")
    if candidate.same_revision_other_content:
        conflicts.append("same-revision-code")
    text = candidate.text_score
    raw_vector = candidate.vector_score
    vector = raw_vector if candidate.vector_calibrated else None
    rule: str | None = None
    if candidate.source_id:
        rule = "source_id"
    elif not conflicts:
        if candidate.doc_number == "agree":
            if (text is not None and text >= config.identifier_text_floor) or (
                vector is not None and vector >= config.identifier_vector_floor
            ):
                rule = "identifier"
        elif text is not None:
            if vector is not None:
                if text >= config.text_high and vector >= config.vector_high:
                    rule = "content"
            elif text >= config.text_only_high:
                rule = "content"
    if rule is not None and candidate.busy:
        conflicts.append("candidate-busy")
        rule = None
    if rule is not None:
        return "auto", rule, conflicts
    flagged = (
        candidate.source_id
        or candidate.doc_number == "agree"
        or candidate.xmp
        or candidate.same_name
        or (text is not None and text >= config.text_low)
        or (raw_vector is not None and raw_vector >= config.vector_low)
    )
    return ("flag" if flagged else "none"), None, conflicts


def _evidence(candidate: Candidate, level: str, rule: str | None) -> CandidateEvidence:
    def rounded(value: float | None) -> float | None:
        return None if value is None else round(value, 4)

    return CandidateEvidence(
        namespace=candidate.namespace,
        doc_id=candidate.doc_id,
        seq=candidate.seq,
        label=candidate.label,
        level=level,
        rule=rule,
        jaccard=rounded(candidate.jaccard),
        new_in_old=rounded(candidate.new_in_old),
        old_in_new=rounded(candidate.old_in_new),
        text_score=rounded(candidate.text_score),
        coverage_new=rounded(candidate.coverage_new),
        coverage_old=rounded(candidate.coverage_old),
        vector_score=rounded(candidate.vector_score),
        vector_calibrated=candidate.vector_calibrated,
        source_id="agree" if candidate.source_id else "absent",
        doc_number=candidate.doc_number,
        revision=candidate.revision,
        xmp="agree" if candidate.xmp else "absent",
        same_name=candidate.same_name,
        conflicts=candidate.conflicts,
        order="unknown" if candidate.unordered else "known",
        doc_key=candidate.doc_key,
    )


def decide(
    candidates: Sequence[Candidate],
    config: DetectorConfig,
    *,
    auto_link: bool = False,
    unordered: Collection[str] = (),
) -> Verdict:
    """Apply the rules of ADR 0007 to the candidates of one file.

    Without ``auto_link=True``, a candidate that meets a rule yields ``unsure`` with a pending link
    (reason ``auto-link-off``) instead of ``new_revision``.

    ``unordered`` holds document keys registered earlier in the same batch whose order relative to
    this file is unknown: a link to one of them would guess the direction, so it stays pending.
    The evidence of every such candidate says so (``order``), whether or not it meets a rule, and
    the reasons include ``batch-order-unknown``.
    """
    assessed: list[tuple[Candidate, str, str | None]] = []
    for candidate in candidates:
        level, rule, conflicts = _assess(candidate, config)
        if level == "none":
            continue
        assessed.append(
            (
                replace(
                    candidate,
                    conflicts=tuple(conflicts),
                    unordered=candidate.doc_key in unordered,
                ),
                level,
                rule,
            )
        )
    if not assessed:
        return Verdict("new_document", None, (), None, (), (), ())
    assessed.sort(
        key=lambda item: (
            item[1] != "auto",
            _RULE_RANK.get(item[2] or "", 9),
            -item[0].score(),
            item[0].doc_id,
            item[0].doc_key,
        )
    )
    evidence = tuple(_evidence(c, level, rule) for c, level, rule in assessed)
    layers = _layers(assessed, config)
    flagged = tuple(c for c, _, _ in assessed)[: config.max_candidates]
    best, best_level, best_rule = assessed[0]
    if best_level == "auto":
        close = _close(best, best_rule, assessed, config)
        if close:
            pending = (best, *close)[: config.max_candidates]
            reasons = ("close-candidates", *_order_reasons(pending))
            return Verdict("unsure", best, pending, None, reasons, evidence, layers)
        if best.unordered:
            return Verdict(
                "unsure", best, (best,), None, ("batch-order-unknown",), evidence, layers
            )
        if not auto_link:
            return Verdict("unsure", best, (best,), None, ("auto-link-off",), evidence, layers)
        return Verdict("new_revision", best, (), best_rule, (), evidence, layers)
    reasons = (*_reasons(assessed, config), *_order_reasons(flagged))
    return Verdict("unsure", best, flagged, None, reasons, evidence, layers)


def _order_reasons(pending: Sequence[Candidate]) -> tuple[str, ...]:
    return ("batch-order-unknown",) if any(c.unordered for c in pending) else ()


def _close(
    best: Candidate,
    rule: str | None,
    assessed: Sequence[tuple[Candidate, str, str | None]],
    config: DetectorConfig,
) -> list[Candidate]:
    """Other candidates that compete with the best one."""
    others = [(c, level, r) for c, level, r in assessed if c.doc_key != best.doc_key]
    if rule == "source_id":
        return [c for c, _, _ in others if c.source_id]
    if rule == "identifier":
        return [c for c, _, _ in others if c.doc_number == "agree"]
    floor = best.score() - config.close_margin
    return [
        c
        for c, level, _ in others
        if level == "auto" or (c.doc_number != "conflict" and c.score() >= floor)
    ]


def _reasons(
    assessed: Sequence[tuple[Candidate, str, str | None]], config: DetectorConfig
) -> tuple[str, ...]:
    reasons: list[str] = []
    for candidate, _, _ in assessed:
        reasons.extend(candidate.conflicts)
        text, vector = candidate.text_score, candidate.vector_score
        content = (text is not None and text >= config.text_low) or (
            vector is not None and vector >= config.vector_low
        )
        if content:
            reasons.append("middle-band")
        if (
            vector is not None
            and not candidate.vector_calibrated
            and vector >= config.vector_high
            and (text is None or text >= config.text_high)
        ):
            reasons.append("vectors-uncalibrated")
        if candidate.doc_number == "agree" and not candidate.conflicts:
            reasons.append("identifier-without-content")
        if candidate.same_name and not content and candidate.doc_number != "agree":
            reasons.append("name-only")
        if candidate.xmp and not content:
            reasons.append("xmp-only")
    return tuple(dict.fromkeys(reasons))


def _layers(
    assessed: Sequence[tuple[Candidate, str, str | None]], config: DetectorConfig
) -> tuple[str, ...]:
    found: set[str] = set()
    for candidate, _, _ in assessed:
        if candidate.source_id:
            found.add("L1")
        if candidate.doc_number != "absent" or candidate.xmp:
            found.add("L2")
        text, vector = candidate.text_score, candidate.vector_score
        if text is not None and text >= config.text_low:
            found.add("L3")
        if vector is not None and vector >= config.vector_low:
            found.add("L4")
        if candidate.same_name:
            found.add("name")
    return tuple(layer for layer in ("L1", "L2", "L3", "L4", "name") if layer in found)
