# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Value objects of the registry (ADR 0001). All are immutable."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum

from revcite import validity
from revcite.clock import END, iso
from revcite.labels import LabelInfo

__all__ = [
    "BackendUnits",
    "BatchFile",
    "BatchStep",
    "CandidateEvidence",
    "Decision",
    "Document",
    "Event",
    "Evidence",
    "IndexState",
    "Lease",
    "Link",
    "LinkLabel",
    "LinkOrigin",
    "LinkProposal",
    "LinkState",
    "Match",
    "Outcome",
    "Plan",
    "RecoveryReport",
    "Revision",
    "State",
    "Status",
    "SwitchPlan",
    "VerifyReport",
]


class State(StrEnum):
    """Ingestion state of a revision."""

    WRITING = "writing"
    READY = "ready"
    ABORTED = "aborted"


class IndexState(StrEnum):
    """Whether a revision's units are in a vector store."""

    NONE = "none"
    """Never indexed (registry-only revision)."""
    INDEXED = "indexed"
    REMOVED = "removed"
    """Removed by a retention policy; the revision is then *archived*."""


class Status(StrEnum):
    """Document-control status, derived from the stored fields and the current time."""

    WRITING = "writing"
    ABORTED = "aborted"
    DRAFT = "draft"
    PENDING = "pending"
    CURRENT = "current"
    SUPERSEDED = "superseded"
    WITHDRAWN = "withdrawn"
    CANCELLED = "cancelled"
    ARCHIVED = "archived"
    PURGED = "purged"


class Decision(StrEnum):
    """The detailed decision of :meth:`revcite.Registry.plan` (see :class:`Outcome`)."""

    IDENTICAL = "identical"
    """Same document id, same bytes as the revision in force: nothing to do."""
    DUPLICATE_OF = "duplicate_of"
    """The same bytes, or the same text, already belong to another revision."""
    NEW_DOCUMENT = "new_document"
    NEW_REVISION = "new_revision"
    """A new revision of a known document id, or of another document through an automatic link
    (``Plan.links``)."""
    UNSURE = "unsure"
    """Probably related to an existing document, but not certain: registered as its own document
    with pending links for a later review (ADR 0007)."""


class Outcome(StrEnum):
    """The four outcomes of revision detection (ADR 0007)."""

    NEW_REVISION = "new_revision"
    DUPLICATE = "duplicate"
    NEW_DOCUMENT = "new_document"
    UNSURE = "unsure"


class LinkState(StrEnum):
    """State of a link between a newer document and the older one it continues (ADR 0007)."""

    AUTO = "auto"
    """Made by revcite's detector; the older document's revision ends where the newer begins."""
    CONFIRMED = "confirmed"
    """Confirmed by a reviewer (from pending), with the same effect as ``auto``."""
    PENDING = "pending"
    """Unsure: both documents stay in force and citations disclose the pair."""
    REJECTED = "rejected"
    """Rejected by a reviewer, undone, or void because the newer document was never released."""


class LinkOrigin(StrEnum):
    """Who brought a link into its present state (ADR 0010)."""

    RULE = "rule"
    """revcite's own detector (``auto_link=True``)."""
    MODEL = "model"
    """A decider outside revcite, through :meth:`revcite.Registry.apply_decision`."""
    PERSON = "person"
    """A reviewer, who confirmed, rejected or undid it."""


@dataclass(frozen=True, slots=True)
class Document:
    """A logical document. ``doc_id`` is chosen by the caller; ``doc_key`` is internal."""

    doc_key: str
    namespace: str
    doc_id: str | None
    title: str | None
    doc_number: str | None
    created_at: int
    next_seq: int
    purged_at: int | None

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Revision:
    """One revision of a document. Times are UTC milliseconds; ``END`` means open-ended."""

    doc_key: str
    seq: int
    rev_id: str | None
    size: int | None
    mime: str | None
    label: str | None
    state: State
    valid_from: int
    valid_to: int
    valid_to_recorded_at: int
    valid_to_prev: int
    valid_to_reason: str | None
    recorded_at: int
    retired_at: int
    supersedes: int | None
    approved_by: str | None
    approved_at: int | None
    source_uri: str | None
    created_by: str | None
    created_at: int
    change_note: str | None
    unit_count: int | None
    units_root: str | None
    index_state: IndexState
    blob_present: bool

    @property
    def released(self) -> bool:
        """Released, ready and not cancelled."""
        return validity.is_released(self)

    def visible(self, r: int, v: int) -> bool:
        """See :func:`revcite.validity.visible`."""
        return validity.visible(self, r, v)

    def status(self, now: int, *, purged: bool = False) -> Status:
        """Derive the status at time ``now`` (ADR 0001); nothing is stored."""
        if purged:
            return Status.PURGED
        if self.state == State.WRITING:
            return Status.WRITING
        if self.state == State.ABORTED:
            return Status.ABORTED
        if self.recorded_at == END:
            return Status.DRAFT
        archived = self.index_state == IndexState.REMOVED
        if self.retired_at <= now:
            return Status.ARCHIVED if archived else Status.CANCELLED
        if validity.visible(self, now, now):
            return Status.CURRENT
        if self.recorded_at > now or self.valid_from > now:
            return Status.PENDING
        if archived:
            return Status.ARCHIVED
        return Status.WITHDRAWN if self.valid_to_reason == "withdrawn" else Status.SUPERSEDED

    def to_dict(self, now: int | None = None) -> dict[str, object]:
        """A JSON-friendly dict; adds ``status`` and readable times when ``now`` is given."""
        data = asdict(self)
        data["state"] = self.state.value
        data["index_state"] = self.index_state.value
        if now is not None:
            data["status"] = self.status(now).value
            data["valid_from_iso"] = iso(self.valid_from)
            data["valid_to_iso"] = iso(self.valid_to)
            data["recorded_at_iso"] = iso(self.recorded_at)
        return data


@dataclass(frozen=True, slots=True)
class Match:
    """An existing revision that matches a planned file."""

    namespace: str
    doc_id: str
    seq: int
    label: str | None
    similarity: float | None = None


@dataclass(frozen=True, slots=True)
class Plan:
    """What would happen if a file were registered. Planning writes nothing."""

    decision: Decision
    namespace: str
    doc_id: str
    rev_id: str
    size: int
    mime: str | None
    doc_key: str | None
    current_seq: int | None
    """The revision the decision was compared with (current, or latest released)."""
    next_seq: int
    """The revision number a registration would get."""
    duplicates: tuple[Match, ...]
    """Revisions with exactly the same bytes (other documents, or older revisions of this one)."""
    candidates: tuple[Match, ...]
    """Near-duplicate suggestions (only for an unknown ``doc_id`` and when text is supplied)."""
    similarity_to_current: float | None
    warnings: tuple[str, ...]
    planned_at: int
    signature: tuple[int, ...] | None = field(default=None, repr=False, compare=False)
    label_hint: LabelInfo | None = None
    """What the document id (or file name) says about the revision, for display; never applied
    automatically."""
    requested_doc_id: str | None = None
    """The document id the caller asked for, when it differs from ``doc_id``: a file under the id
    of a document that a link continued is filed under the newest document of that chain."""
    links: tuple[LinkProposal, ...] = ()
    """``auto``: one link the registration will make. ``pending``: one per candidate of an unsure
    file."""
    evidence: Evidence | None = None
    """Which detection layers fired, their scores, thresholds and detector version (ADR 0007)."""
    identifiers: Mapping[str, str] = field(default_factory=dict)
    """Normalised identifiers that registration stores with the revision."""
    source_id: str | None = None
    shingles: int | None = field(default=None, repr=False, compare=False)
    text_hash: str | None = field(default=None, repr=False, compare=False)
    signature_version: str | None = field(default=None, repr=False, compare=False)

    @property
    def outcome(self) -> Outcome:
        """One of the four outcomes of ADR 0007."""
        if self.decision in (Decision.IDENTICAL, Decision.DUPLICATE_OF):
            return Outcome.DUPLICATE
        if self.decision == Decision.UNSURE:
            return Outcome.UNSURE
        if self.decision == Decision.NEW_DOCUMENT:
            return Outcome.NEW_DOCUMENT
        return Outcome.NEW_REVISION

    @property
    def auto_link(self) -> LinkProposal | None:
        """The automatic link this plan would make, if any."""
        return next((link for link in self.links if link.state == LinkState.AUTO), None)

    @property
    def needs_confirmation(self) -> bool:
        """``register()`` and ``begin()`` require ``confirm=True`` for a duplicate."""
        return self.decision == Decision.DUPLICATE_OF

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict (without internal keys and the signature)."""
        return {
            "decision": self.decision.value,
            "namespace": self.namespace,
            "doc_id": self.doc_id,
            "rev_id": self.rev_id,
            "size": self.size,
            "mime": self.mime,
            "current_seq": self.current_seq,
            "next_seq": self.next_seq,
            "duplicates": [asdict(m) for m in self.duplicates],
            "candidates": [asdict(m) for m in self.candidates],
            "label_hint": None
            if self.label_hint is None
            else {
                "label": self.label_hint.label,
                "stem": self.label_hint.stem,
                "issue": self.label_hint.issue,
                "revision": self.label_hint.revision,
                "version": self.label_hint.version,
                "date": None if self.label_hint.date is None else self.label_hint.date.isoformat(),
            },
            "similarity_to_current": self.similarity_to_current,
            "warnings": list(self.warnings),
            "needs_confirmation": self.needs_confirmation,
            "planned_at": iso(self.planned_at),
            "outcome": self.outcome.value,
            "requested_doc_id": self.requested_doc_id,
            "links": [link.to_dict() for link in self.links],
            "evidence": None if self.evidence is None else self.evidence.to_dict(),
            "identifiers": dict(self.identifiers),
        }


@dataclass(frozen=True, slots=True)
class CandidateEvidence:
    """What revision detection found about one candidate document (ADR 0007).

    Scores are ``None`` when a layer did not run (no text, no vectors, no probe).
    """

    namespace: str
    doc_id: str
    seq: int
    """The candidate's revision in force when planned."""
    label: str | None
    level: str
    """``auto`` (meets an automatic-link rule), ``flag`` (worth a review) or ``none``."""
    rule: str | None
    """The rule an ``auto`` candidate meets: ``source_id``, ``identifier`` or ``content``."""
    jaccard: float | None = None
    new_in_old: float | None = None
    """Estimated share of the new text's shingles found in the candidate's text."""
    old_in_new: float | None = None
    text_score: float | None = None
    """Two-way text containment: ``min(new_in_old, old_in_new)`` (layer L3)."""
    coverage_new: float | None = None
    """Share of the sampled new chunks with a close neighbour among the candidate's chunks."""
    coverage_old: float | None = None
    """Estimated share of the candidate's chunks matched by the new document."""
    vector_score: float | None = None
    """Two-way vector coverage: ``min(coverage_new, coverage_old)`` (layer L4)."""
    vector_calibrated: bool = False
    """Whether the L4 thresholds were calibrated for the probe's embedding model."""
    source_id: str = "absent"
    """``agree`` or ``absent``."""
    doc_number: str = "absent"
    """``agree``, ``conflict`` (both present, different) or ``absent``."""
    revision: str = "absent"
    """The new revision code against the candidate's: ``newer``, ``same``, ``older``,
    ``incomparable`` or ``absent``."""
    xmp: str = "absent"
    same_name: bool = False
    """The file names look alike (a weak hint, never enough for a link)."""
    conflicts: tuple[str, ...] = ()
    order: str = "known"
    """``unknown`` when both files came in one batch and nothing says which is newer."""
    doc_key: str = field(default="", repr=False, compare=False)

    def to_dict(self, *, content: bool = True) -> dict[str, object]:
        """A JSON-friendly dict; ``content=False`` leaves out names and labels (for the log)."""
        data = {
            name: getattr(self, name)
            for name in (
                "seq",
                "level",
                "rule",
                "jaccard",
                "new_in_old",
                "old_in_new",
                "text_score",
                "coverage_new",
                "coverage_old",
                "vector_score",
                "vector_calibrated",
                "source_id",
                "doc_number",
                "revision",
                "xmp",
                "same_name",
                "order",
            )
        }
        data["conflicts"] = list(self.conflicts)
        if content:
            data.update(namespace=self.namespace, doc_id=self.doc_id, label=self.label)
        else:
            data["doc_key"] = self.doc_key
        return data


@dataclass(frozen=True, slots=True)
class Evidence:
    """Why :meth:`revcite.Registry.plan` decided what it did (ADR 0007)."""

    detector: str
    """Detector version; it changes whenever a rule or a default threshold changes."""
    signature_version: str | None
    layers: tuple[str, ...]
    """The layers that produced evidence: ``L0`` exact bytes or text, ``L1`` source id, ``L2``
    identifiers, ``L3`` text fingerprint, ``L4`` vector overlap, ``name`` file name."""
    rule: str | None
    """The rule behind an automatic link, if any."""
    reasons: tuple[str, ...]
    """Codes explaining an ``unsure`` outcome (for example ``identifier-conflict``)."""
    candidates: tuple[CandidateEvidence, ...]
    thresholds: Mapping[str, float]
    incoming: Mapping[str, object]
    """What was known about the new file: shingle count, chunk count, identifiers present."""

    def to_dict(self, *, content: bool = True) -> dict[str, object]:
        """A JSON-friendly dict; ``content=False`` is the content-free form kept in the log."""
        incoming = dict(self.incoming)
        if not content:
            incoming.pop("identifiers", None)
        return {
            "detector": self.detector,
            "signature_version": self.signature_version,
            "layers": list(self.layers),
            "rule": self.rule,
            "reasons": list(self.reasons),
            "candidates": [c.to_dict(content=content) for c in self.candidates],
            "thresholds": dict(self.thresholds),
            "incoming": incoming,
        }


@dataclass(frozen=True, slots=True)
class LinkProposal:
    """A link a registration would make: newer document (the planned file) to ``target``."""

    state: LinkState
    target: Match
    rule: str | None
    doc_key: str = field(default="", repr=False, compare=False)

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict."""
        return {"state": self.state.value, "target": asdict(self.target), "rule": self.rule}


@dataclass(frozen=True, slots=True)
class Link:
    """A link from a newer document to the older document it continues (ADR 0007).

    ``auto`` and ``confirmed`` links end the older document's revision where the newer document's
    first revision begins, so only one of them is in force. ``pending`` links change nothing in
    the stores; citations disclose the pair. Names are ``None`` once a document was purged.
    """

    link_id: str
    namespace: str
    newer: str | None
    """Document id of the newer document."""
    older: str | None
    state: LinkState
    created_at: int
    decided_at: int | None
    decided_by: str | None
    reason: str | None
    detector: str
    evidence: Mapping[str, object] | None
    older_seq: int | None = None
    """The older document's revision that an ``auto`` or ``confirmed`` link ended."""
    origin: LinkOrigin | None = None
    """Who decided the present state; ``None`` while pending, and for a link that became void."""
    newer_key: str = field(default="", repr=False)
    older_key: str = field(default="", repr=False)

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict."""
        return {
            "link_id": self.link_id,
            "namespace": self.namespace,
            "newer": self.newer,
            "older": self.older,
            "state": self.state.value,
            "created_at": iso(self.created_at),
            "decided_at": None if self.decided_at is None else iso(self.decided_at),
            "decided_by": self.decided_by,
            "reason": self.reason,
            "detector": self.detector,
            "older_seq": self.older_seq,
            "origin": None if self.origin is None else self.origin.value,
            "evidence": None if self.evidence is None else dict(self.evidence),
        }


@dataclass(frozen=True, slots=True)
class LinkLabel:
    """A reviewer's decision on a link, kept as a label for recalibration (ADR 0007)."""

    link_id: str
    namespace: str
    decision: str
    """``confirm``, ``reject`` or ``undo``."""
    decided_at: int
    actor: str | None
    detector: str
    features: Mapping[str, object]
    """Content-free numbers from the link's evidence: scores and identifier relations."""


@dataclass(frozen=True, slots=True)
class BatchFile:
    """One file of a night batch for :meth:`revcite.Registry.plan_batch`.

    ``source`` must be bytes or a path (it is read twice). ``modified_at`` is a time hint (for
    example the file's modification time) used to order revisions of one document.
    """

    doc_id: str
    source: bytes | str | os.PathLike[str]
    text: str | None = None
    identifiers: Mapping[str, str] | None = None
    source_id: str | None = None
    vectors: Sequence[Sequence[float]] | None = field(default=None, repr=False)
    modified_at: datetime | None = None
    mime: str | None = None


@dataclass(frozen=True, slots=True)
class BatchStep:
    """One planned file of a batch, in the order the batch must be registered."""

    position: int
    """Position of the file in the list given to ``plan_batch``."""
    file: BatchFile
    plan: Plan
    group: int
    """Files that look related (same id, identifier, content) share a group."""
    order_basis: str
    """How the group was ordered: ``identifiers``, ``time``, ``unknown`` or ``single``."""


@dataclass(frozen=True, slots=True)
class Event:
    """One entry of the append-only, hash-chained audit log."""

    seq: int
    at: int
    actor: str | None
    type: str
    doc_key: str | None
    rev_seq: int | None
    body: Mapping[str, object]
    prev_hash: str
    hash: str

    def to_dict(self) -> dict[str, object]:
        """A JSON-friendly dict."""
        return {
            "seq": self.seq,
            "at": iso(self.at),
            "actor": self.actor,
            "type": self.type,
            "doc_key": self.doc_key,
            "rev_seq": self.rev_seq,
            "body": dict(self.body),
            "prev_hash": self.prev_hash,
            "hash": self.hash,
        }


@dataclass(frozen=True, slots=True)
class VerifyReport:
    """Result of :meth:`revcite.Registry.verify_log`."""

    ok: bool
    events: int
    head: str | None
    problems: tuple[str, ...]
    first_bad_seq: int | None = None


@dataclass(frozen=True, slots=True)
class Lease:
    """Exclusive right to change one document until ``expires_at`` (ADR 0002)."""

    doc_key: str
    owner: str
    seq: int
    expires_at: int


@dataclass(frozen=True, slots=True)
class SwitchPlan:
    """A scheduled switch from the previous revision to a new one at ``switch_at`` (ADR 0002).

    The ``pred_*`` fields keep the predecessor's previous end of validity, so the switch can be
    undone exactly.
    """

    doc_key: str
    seq: int
    status: str
    """``planned``, ``undoing`` (a failed switch being rolled back), ``done`` or ``aborted``."""
    switch_at: int
    valid_from: int
    valid_to: int
    predecessor: int | None
    pred_valid_to: int | None
    pred_valid_to_recorded_at: int | None
    pred_valid_to_prev: int | None
    pred_valid_to_reason: str | None
    adapters: tuple[str, ...]
    units: Mapping[str, int]
    """Expected number of units per store."""
    retention: Mapping[str, str]
    """Retention per store: ``keep`` or ``delete_on_supersede``."""
    planned_at: int
    finished_at: int | None = None
    pred_doc_key: str | None = None
    """The predecessor's document when it differs from ``doc_key``: an automatic link ends the
    older document's revision at the switch (ADR 0007)."""

    @property
    def predecessor_key(self) -> str:
        """The document whose revision ``predecessor`` ends at the switch."""
        return self.pred_doc_key or self.doc_key


@dataclass(frozen=True, slots=True)
class BackendUnits:
    """How many units of one revision live in one store, and whether retention removed them."""

    doc_key: str
    seq: int
    backend: str
    unit_count: int
    retention: str
    removed_at: int | None


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    """What :meth:`revcite.Registry.recover` did."""

    completed: tuple[tuple[str, int], ...] = ()
    """Switches rolled forward: ``(doc_key, seq)``."""
    aborted: tuple[tuple[str, int], ...] = ()
    """Unfinished revisions aborted and their units deleted."""
    orphans_deleted: tuple[tuple[str, str, int], ...] = ()
    """Invisible units without a live revision, deleted: ``(store, doc_key, seq)``."""
    archived: tuple[tuple[str, str, int], ...] = ()
    """Superseded units deleted by retention: ``(store, doc_key, seq)``."""
    skipped: tuple[str, ...] = ()
    """Work that could not be done (for example a store that was not passed in)."""
    operations: tuple[tuple[str, str], ...] = ()
    """Withdrawals, cancellations and purges finished: ``(doc_key, operation)``."""
    operations_undone: tuple[tuple[str, str], ...] = ()
    """Failed withdrawals or cancellations whose undo was finished: ``(doc_key, operation)``."""

    @property
    def ok(self) -> bool:
        """True when nothing was skipped."""
        return not self.skipped


@dataclass(frozen=True, slots=True)
class PendingOp:
    """A withdrawal, cancellation or purge recorded in the registry but not yet in every store.

    ``recover()`` finishes it (``applying``) or finishes its undo (``undoing``).
    """

    doc_key: str
    op: str
    """``withdraw``, ``cancel``, ``purge``, ``link`` or ``unlink``."""
    status: str
    """``applying`` or ``undoing``."""
    target: int
    """The revision the operation is about (0 for a purge)."""
    sync_at: int
    """The time T at which the new values take effect in the stores."""
    adapters: tuple[str, ...]
    before: tuple[validity.TimeChange, ...]
    after: tuple[validity.TimeChange, ...]
    """New values, in the order the stores are written."""
    created_at: int
    link_id: str | None = None
    """For ``link`` (a confirmed link) and ``unlink`` (an undone link): the link (ADR 0007)."""
    actor: str | None = None
    """Who started the operation; ``recover()`` keeps it."""
    decision_id: str | None = None
    """For a ``link`` made by a decider: its decision (ADR 0010)."""


@dataclass(frozen=True, slots=True)
class PurgeReport:
    """What :meth:`revcite.Registry.purge` removed."""

    namespace: str
    doc_id: str
    doc_key: str
    revisions: int
    units: Mapping[str, int]
    """Units deleted per store."""
    unit_ids: Mapping[str, tuple[str, ...]]
    """The deleted point ids per store, so the host can delete what it derived from them (for
    example page images)."""
    blobs_deleted: int
    also_purged: tuple[tuple[str, str], ...] = ()
    """Other documents purged in the same call because they shared an original file."""
    shared_files: tuple[str, ...] = ()
    """Content ids of the original files those documents shared, removed with them."""
    links: tuple[str, ...] = ()
    """Links that touched the purged documents: their evidence and labels were erased."""
    still_superseded: tuple[tuple[str, str], ...] = ()
    """Documents whose revision an automatic or confirmed link from a purged document had ended.
    They stay ended; ``undo_link`` can bring them back (ADR 0007)."""
    kept_files: tuple[str, ...] = ()
    """With ``on_shared="keep_content"``: content ids of this document's original files that other
    live documents still hold, so they were not deleted."""


@dataclass(frozen=True, slots=True)
class GcItem:
    """Units of one revision in one store that retention removes (or would remove)."""

    namespace: str
    doc_id: str | None
    doc_key: str
    seq: int
    label: str | None
    store: str
    units: int
    reason: str
    """``policy`` (keep last N or keep N days) or ``store-retention`` (``delete_on_supersede``)."""


@dataclass(frozen=True, slots=True)
class GcReport:
    """What :meth:`revcite.Registry.gc` deleted, or would delete in a dry run."""

    items: tuple[GcItem, ...]
    blobs: tuple[str, ...]
    """Original files no revision refers to any more."""
    skipped_stores: tuple[str, ...]
    """Stores that hold removable units but were not passed in."""
    dry_run: bool

    @property
    def units(self) -> int:
        """Total number of units removed (or to remove)."""
        return sum(item.units for item in self.items)
