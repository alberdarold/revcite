# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The revcite registry: documents, revisions, original files and the audit log.

Scope of M1: :meth:`Registry.plan`, registry-only :meth:`Registry.register` (no vector store),
:meth:`Registry.resolve`, :meth:`Registry.log` and :meth:`Registry.verify_log`. Indexed revisions
with the safe switch of ADR 0002 (``begin()``/``commit()``) come in M2.
"""

from __future__ import annotations

import contextlib
import csv
import dataclasses
import io
import json
import mimetypes
import os
import re
import secrets
import unicodedata
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from types import TracebackType
from typing import Literal, Self

from revcite import filters, neardup, validity
from revcite._linklog import LinkReplay, decision_problems, link_problems
from revcite._schema import SCHEMA_VERSION
from revcite.adapters import Adapter
from revcite.blobs import BlobSource, BlobStore, check_modes, make_dir
from revcite.citations import (
    Citation,
    CitationCheck,
    CitationMark,
    CitationStatus,
    Disclosure,
    DocRef,
    LinkedPair,
    PendingPair,
)
from revcite.clock import END, Clock, SystemClock, iso, to_ms
from revcite.deciding import (
    Answer,
    LinkBasis,
    LinkDecision,
    LinkDecisionRecord,
    LinkFacts,
    find_blockers,
)
from revcite.detect import Candidate, DetectorConfig, Verdict, decide
from revcite.diffing import Diff, TextSource, UnitRef, diff_units, with_summary
from revcite.errors import (
    ClockError,
    ConfirmationRequired,
    DecisionRefused,
    DuplicateLabel,
    HistoryConflict,
    IdenticalRevision,
    InvalidValidity,
    LeaseLost,
    PlanMismatch,
    ReplaceInProgress,
    RevciteError,
    SchemaError,
    SharedContent,
    StaleDecision,
    StalePlan,
    SwitchAborted,
    SwitchIncomplete,
)
from revcite.events import event_hash, genesis_hash, verify_chain
from revcite.export import register_rows, to_csv, to_json, to_prov_json
from revcite.filters import Eq, Expr, RevisionFilter
from revcite.hashing import content_id, content_id_stream, is_content_id, salted_digest
from revcite.identifiers import (
    compare_revisions,
    normalise_identifiers,
    normalise_revision,
    revision_key,
)
from revcite.judging import link_features
from revcite.labels import LabelInfo, parse_label
from revcite.model import (
    BackendUnits,
    BatchFile,
    BatchStep,
    Decision,
    Document,
    Event,
    Evidence,
    GcItem,
    GcReport,
    IndexState,
    Lease,
    Link,
    LinkLabel,
    LinkOrigin,
    LinkProposal,
    LinkState,
    Match,
    PendingOp,
    Plan,
    PurgeReport,
    RecoveryReport,
    Revision,
    State,
    Status,
    SwitchPlan,
    VerifyReport,
)
from revcite.probe import Neighbour, OverlapProbe
from revcite.replace import Hook, Transaction, apply_switch, undo_switch, units_digest
from revcite.store import RegistryStore, SQLiteStore
from revcite.units import (
    CUR_FROM,
    CUR_TO,
    DOC,
    LABEL,
    NS,
    REC_FROM,
    REC_TO,
    REV,
    SEQ,
    STATE,
    UNIT,
    VAL_FROM,
    VAL_TO,
    VAL_TO_PREV,
    VAL_TO_REC,
    Locator,
)
from revcite.validity import TimeChange

__all__ = ["CLOCK_TOLERANCE_MS", "Registry", "Scope", "TimeMode"]

TimeMode = Literal["current", "valid", "recorded"]
Originals = Literal["keep", "none"]
OnShared = Literal["raise", "keep_content"]
Scope = Literal["namespace", "registry"]

DB_FILE = "registry.sqlite"
BLOB_DIR = "blobs"
CLOCK_TOLERANCE_MS = 5 * 60 * 1000
"""How far the clock may lag behind the last event before revcite refuses to write."""
DEFAULT_SWITCH_DELAY_MS = 2_000
"""Default delay between planning a switch and the switch time T (ADR 0002)."""
DEFAULT_LEASE_MS = 15 * 60 * 1000
"""Default lease on a document while a new revision is written."""
SIMILARITY_WARNING = 0.3
MAX_CANDIDATES = 5
MAX_DOC_ID_BYTES = 4096
MAX_NAMESPACE_CHARS = 256
MAX_LABEL_CHARS = 256
MAX_FIELD_CHARS = 2048

_CITATION_STATUS = {
    Status.CURRENT: CitationStatus.FRESH,
    Status.SUPERSEDED: CitationStatus.SUPERSEDED,
    Status.WITHDRAWN: CitationStatus.WITHDRAWN,
    Status.PENDING: CitationStatus.PENDING,
    Status.DRAFT: CitationStatus.DRAFT,
    Status.CANCELLED: CitationStatus.CANCELLED,
    Status.ARCHIVED: CitationStatus.ARCHIVED,
    Status.PURGED: CitationStatus.PURGED,
}

_TOOK_EFFECT = frozenset({Status.SUPERSEDED, Status.WITHDRAWN, Status.ARCHIVED})

_REVISION_EVENTS = frozenset(
    {
        "rev.registered",
        "rev.begin",
        "rev.switch_planned",
        "rev.released",
        "rev.aborted",
        "rev.withdrawn",
        "rev.cancelled",
        "rev.linked",
        "rev.unlinked",
        "op.undone",
    }
)
_OP_EVENTS = {
    "withdraw": "rev.withdrawn",
    "cancel": "rev.cancelled",
    "link": "rev.linked",
    "unlink": "rev.unlinked",
}
_ACTIVE_LINKS = frozenset({LinkState.AUTO, LinkState.CONFIRMED})
_DIFFERENT = "different"
"""Reason of a link that a decider closed: two different documents."""
_CHAIN = "chain"
"""Reason of a link closed because a decider's link ended its older document (ADR 0010)."""
MAX_SOURCE_ID_CHARS = 512
_CHANGE_FIELDS = (
    "valid_to",
    "valid_to_recorded_at",
    "valid_to_prev",
    "valid_to_reason",
    "retired_at",
)
_DAY_MS = 86_400_000
_REASON_CODE = re.compile(r"[a-z][a-z0-9-]{0,39}")
_WRITING_FIELDS: dict[str, object] = {
    "state": "writing",
    "valid_to": END,
    "valid_to_recorded_at": END,
    "valid_to_reason": None,
    "recorded_at": END,
    "supersedes": None,
    "approved_by": None,
    "approved_at": None,
}
_RELEASE_FIELDS = (
    "valid_from",
    "valid_to",
    "valid_to_recorded_at",
    "valid_to_reason",
    "recorded_at",
    "supersedes",
)

_REVISION_FIELDS = (
    "rev_id",
    "size",
    "mime",
    "label",
    "valid_from",
    "valid_to",
    "valid_to_recorded_at",
    "valid_to_reason",
    "recorded_at",
    "supersedes",
    "created_by",
    "approved_by",
    "approved_at",
    "source_uri",
    "change_note",
)


class Registry:
    """Documents and their revisions, stored in one folder (``registry.sqlite`` and ``blobs/``).

    Open it with :meth:`open`. A ``Registry`` object is not thread-safe; open one per thread.
    Several processes on one host may share a registry folder on a local disk.
    """

    def __init__(
        self,
        root: Path,
        store: RegistryStore,
        blobs: BlobStore,
        clock: Clock,
        registry_id: str,
        detector: DetectorConfig,
        switch_delay_ms: int = DEFAULT_SWITCH_DELAY_MS,
        lease_ms: int = DEFAULT_LEASE_MS,
        originals: Originals = "keep",
    ) -> None:
        """Use :meth:`open` instead."""
        self._root = root
        self._store = store
        self._blobs = blobs
        self._clock = clock
        self._registry_id = registry_id
        self._genesis = genesis_hash(registry_id)
        self._detector = detector
        self._switch_delay = switch_delay_ms
        self._lease_ms = lease_ms
        self._originals: Originals = originals
        self._hook: Hook = _no_hook
        self._indexed: set[str] = set()

    @classmethod
    def open(
        cls,
        path: str | os.PathLike[str],
        *,
        clock: Clock | None = None,
        detector: DetectorConfig | None = None,
        create: bool = True,
        actor: str | None = None,
        switch_delay_ms: int = DEFAULT_SWITCH_DELAY_MS,
        lease_ms: int = DEFAULT_LEASE_MS,
        originals: Originals = "keep",
        dir_mode: int | None = None,
        file_mode: int | None = None,
    ) -> Self:
        """Open the registry in folder ``path``, creating it unless ``create`` is false.

        ``detector`` holds the thresholds of revision detection (ADR 0007); the defaults are
        calibrated on synthetic data, see :class:`~revcite.detect.DetectorConfig`. ``actor`` is
        recorded on the creation event of a new registry. ``switch_delay_ms`` is the delay δ
        between planning a switch and the switch time T; it must exceed the stores' write latency
        plus the clock skew between readers and writers (ADR 0002). ``lease_ms`` is how long a
        writer holds a document before another writer may take it over.

        ``originals`` says what :meth:`register` and :meth:`begin` do with the file they are given:
        ``"keep"`` (the default) stores a copy in ``blobs/``; ``"none"`` only hashes it, for hosts
        that keep their originals elsewhere or must not keep them at all. revcite never reads a
        stored original back, so planning, filters, citations and purge work the same either way;
        a revision registered with ``"none"`` has ``blob_present`` false, like an adopted one. The
        choice applies to each call of this ``Registry`` object; files already stored stay.

        ``dir_mode`` and ``file_mode`` let several users of one group share the registry folder,
        for example ``dir_mode=0o2770, file_mode=0o660``: they apply to the folders, the database
        and the blobs created from now on, whatever the umask (blobs keep only the read bits).
        Without them a new registry is private to its owner, as before.
        """
        if switch_delay_ms < 0 or lease_ms <= 0:
            raise ValueError("switch_delay_ms must be >= 0 and lease_ms > 0")
        if originals not in ("keep", "none"):
            raise ValueError(f"originals must be 'keep' or 'none', not {originals!r}")
        check_modes(dir_mode, file_mode)
        root = Path(path)
        database = root / DB_FILE
        if not database.exists():
            if not create:
                raise FileNotFoundError(f"no revcite registry in {root}")
            make_dir(root, dir_mode, parents=True)
            if file_mode is not None:
                _create_file(database, file_mode)
        the_clock = clock if clock is not None else SystemClock()
        store = SQLiteStore(database)
        try:
            registry_id = _initialise(store, the_clock, actor)
            blobs = BlobStore(root / BLOB_DIR, dir_mode=dir_mode, file_mode=file_mode)
        except BaseException:
            store.close()
            raise
        return cls(
            root,
            store,
            blobs,
            the_clock,
            registry_id,
            detector if detector is not None else DetectorConfig(),
            switch_delay_ms,
            lease_ms,
            originals,
        )

    def close(self) -> None:
        """Close the registry."""
        self._store.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def root(self) -> Path:
        """The registry folder."""
        return self._root

    @property
    def registry_id(self) -> str:
        """A random identifier fixed when the registry was created."""
        return self._registry_id

    @property
    def blobs(self) -> BlobStore:
        """The store of original files."""
        return self._blobs

    @property
    def originals(self) -> Originals:
        """Whether :meth:`register` and :meth:`begin` keep a copy of the file (``"keep"``)."""
        return self._originals

    @property
    def clock(self) -> Clock:
        """The clock used for recorded times."""
        return self._clock

    @property
    def detector(self) -> DetectorConfig:
        """The thresholds of revision detection (ADR 0007)."""
        return self._detector

    # -- planning -----------------------------------------------------------------------------

    def plan(
        self,
        namespace: str,
        doc_id: str,
        source: BlobSource,
        *,
        text: str | None = None,
        mime: str | None = None,
        scope: Scope = "namespace",
        identifiers: Mapping[str, str] | None = None,
        source_id: str | None = None,
        vectors: Sequence[Sequence[float]] | None = None,
        probe: OverlapProbe | None = None,
        detect: bool = True,
        auto_link: bool = False,
        config: DetectorConfig | None = None,
    ) -> Plan:
        """Tell what registering ``source`` under ``doc_id`` would mean. Writes nothing.

        For an unknown ``doc_id``, revision detection (ADR 0007) checks, cheapest and most certain
        first: the exact bytes and text (L0), the host's ``source_id`` (L1), the document number
        and revision code in ``identifiers`` (L2, see :func:`revcite.extract_identifiers`), a text
        fingerprint of ``text`` (L3), and, when the host passes the new document's chunk
        ``vectors`` with an :class:`~revcite.probe.OverlapProbe` on its store, the two-way overlap
        with the chunks of documents in force (L4). The outcome is one of four
        (:attr:`Plan.outcome`): ``new_revision`` (an automatic link to the document it continues,
        only with ``auto_link=True``), ``duplicate``, ``new_document`` or ``unsure`` (registered as
        its own document with pending links to review later). ``Plan.evidence`` says which layers
        fired, with the scores.

        - ``detect=False`` keeps only the exact checks: an unknown id is a new document.
        - ``auto_link=True`` lets revcite link a revision by itself when exactly one candidate meets
          a rule of ADR 0007. Off by default ("suggest only"): every would-be link stays pending,
          because M6's pre-registered benchmark killed automatic linking (2 false links in 212,
          above the 0.5% limit).
        - ``scope`` limits the search for exact duplicates to the namespace (default) or the whole
          registry. Revision detection always stays inside the namespace.

        A file under the id of a document that a link continued is filed under the newest
        document of that chain (``Plan.requested_doc_id`` keeps the id asked for).
        """
        return self._plan(
            namespace,
            doc_id,
            source,
            text=text,
            mime=mime,
            scope=scope,
            identifiers=identifiers,
            source_id=source_id,
            vectors=vectors,
            probe=probe,
            detect=detect,
            auto_link=auto_link,
            config=config,
        )

    def _plan(
        self,
        namespace: str,
        doc_id: str,
        source: BlobSource,
        *,
        text: str | None,
        mime: str | None,
        scope: Scope,
        identifiers: Mapping[str, str] | None,
        source_id: str | None,
        vectors: Sequence[Sequence[float]] | None,
        probe: OverlapProbe | None,
        detect: bool,
        auto_link: bool,
        config: DetectorConfig | None,
        unordered: Collection[str] = (),
        known: tuple[str, int, neardup.Fingerprint | None] | None = None,
    ) -> Plan:
        cfg = config if config is not None else self._detector
        ns = _clean_namespace(namespace)
        did = _clean_doc_id(doc_id)
        if scope not in ("namespace", "registry"):
            raise ValueError(f"unknown scope: {scope!r}")
        if (vectors is None) != (probe is None):
            raise ValueError("pass vectors and probe together")
        search_ns = ns if scope == "namespace" else None
        rev_id, size, print_ = known if known is not None else _read(source, text)
        idents = normalise_identifiers(identifiers)
        sid = _clean_field("source_id", source_id, MAX_SOURCE_ID_CHARS)
        label_hint = _label_hint(did, source)
        now = self.now()
        verdict: Verdict | None = None
        layers: tuple[str, ...] = ()
        requested: str | None = None
        with self._store.read():
            document = self._store.find_document(ns, did)
            if document is not None:
                head = self._family_head(document, now)
                if head.doc_key != document.doc_key and head.doc_id is not None:
                    requested, did, document = did, head.doc_id, head
            revisions = self._store.list_revisions(document.doc_key) if document else []
            reference = _reference(revisions, now)
            same = (
                (document.doc_key, reference.seq)
                if document is not None and reference is not None
                else None
            )
            duplicates = self._duplicates(
                rev_id, print_.text_hash if detect and print_ is not None else None, search_ns, same
            )
            candidates: tuple[Match, ...] = ()
            links: tuple[LinkProposal, ...] = ()
            if document is not None and reference is not None and reference.rev_id == rev_id:
                decision, layers = Decision.IDENTICAL, ("L0",)
            elif duplicates:
                decision, layers = Decision.DUPLICATE_OF, ("L0",)
            elif document is not None:
                decision, layers = Decision.NEW_REVISION, ("doc_id",)
            elif not detect:
                candidates = self._named_alike(label_hint, search_ns, did, now)
                decision = Decision.NEW_DOCUMENT
            else:
                verdict = self._detect(
                    ns,
                    did,
                    print_,
                    idents,
                    sid,
                    vectors,
                    probe,
                    label_hint,
                    cfg,
                    now,
                    auto_link=auto_link,
                    unordered=unordered,
                )
                decision = {
                    "new_revision": Decision.NEW_REVISION,
                    "unsure": Decision.UNSURE,
                    "new_document": Decision.NEW_DOCUMENT,
                }[verdict.decision]
                candidates = tuple(
                    Match(c.namespace, c.doc_id, c.seq, c.label, c.vector_score or c.text_score)
                    for c in verdict.evidence
                )
                links = _proposals(verdict)
                layers = verdict.layers
            similarity, conflicts = self._compare_with_current(
                document,
                reference,
                print_,
                idents,
                sid,
                check=decision == Decision.NEW_REVISION and not requested,
            )
            if did in unordered and decision == Decision.NEW_REVISION and not links:
                conflicts.append(
                    "another file of this batch has the same id and the order of the two is "
                    "unknown (no revision codes, no time hints)"
                )
        evidence = (
            _plan_evidence(cfg, print_, layers, verdict, vectors, probe, idents, sid, auto_link)
            if detect
            else None
        )
        return Plan(
            decision=decision,
            namespace=ns,
            doc_id=did,
            rev_id=rev_id,
            size=size,
            mime=mime or _guess_mime(source),
            doc_key=document.doc_key if document else None,
            current_seq=reference.seq if reference else None,
            next_seq=document.next_seq if document else 1,
            duplicates=duplicates,
            candidates=candidates,
            similarity_to_current=similarity,
            warnings=_warnings(decision, similarity, reference, links, conflicts, verdict),
            planned_at=now,
            signature=print_.signature if print_ is not None else None,
            label_hint=label_hint,
            requested_doc_id=requested,
            links=links,
            evidence=evidence,
            identifiers=idents,
            source_id=sid,
            shingles=print_.shingles if print_ is not None else None,
            text_hash=print_.text_hash if print_ is not None else None,
            signature_version=print_.version if print_ is not None else None,
        )

    def _compare_with_current(
        self,
        document: Document | None,
        reference: Revision | None,
        print_: neardup.Fingerprint | None,
        idents: Mapping[str, str],
        source_id: str | None,
        *,
        check: bool,
    ) -> tuple[float | None, list[str]]:
        """Inside a read: text similarity to the current revision, and identity conflicts."""
        if document is None or reference is None:
            return None, []
        similarity: float | None = None
        stored = self._store.get_fingerprint(document.doc_key, reference.seq)
        if print_ is not None and stored is not None and stored.version == print_.version:
            similarity = round(neardup.similarity(print_.signature, stored.signature), 3)
        conflicts = (
            _identity_conflicts(
                idents, source_id, self._store.get_identities(document.doc_key, reference.seq)
            )
            if check
            else []
        )
        return similarity, conflicts

    def _duplicates(
        self,
        rev_id: str,
        text_hash: str | None,
        namespace: str | None,
        same: tuple[str, int] | None,
    ) -> tuple[Match, ...]:
        """Inside a read: other revisions with the same bytes (L0) or the same words."""
        found: dict[tuple[str, int], tuple[Document, Revision, float | None]] = {
            (other_doc.doc_key, other.seq): (other_doc, other, None)
            for other_doc, other in self._store.revisions_with_content(rev_id, namespace)
            if other.state != State.ABORTED and (other_doc.doc_key, other.seq) != same
        }
        if text_hash is not None:
            for other_doc, other in self._store.revisions_with_text(text_hash, namespace):
                key = (other_doc.doc_key, other.seq)
                if other.state != State.ABORTED and key not in found and key != same:
                    found[key] = (other_doc, other, 1.0)
        return tuple(
            Match(doc.namespace, doc.doc_id or "", rev.seq, rev.label, score)
            for (doc, rev, score) in sorted(
                found.values(), key=lambda item: (item[0].namespace, item[0].doc_id or "")
            )
        )

    def _family_head(self, document: Document, now: int) -> Document:
        """Inside a read: the newest document of the chain an active link continued ``document``
        into, or ``document`` itself when it is in force or not continued."""
        current = document
        for _ in range(64):
            revisions = self._store.list_revisions(current.doc_key)
            if any(rev.visible(now, now) for rev in revisions):
                return current
            nxt = [
                link
                for link in self._store.list_links(doc_key=current.doc_key)
                if link.older_key == current.doc_key and link.state in _ACTIVE_LINKS
            ]
            if not nxt:
                return current
            newer = self._store.get_document(nxt[-1].newer_key)
            if newer is None or newer.purged_at is not None:
                return current
            current = newer
        return current  # pragma: no cover - chains are acyclic and short

    def _current_of(
        self, doc_key: str, now: int, cache: dict[str, tuple[Document, Revision] | None]
    ) -> tuple[Document, Revision] | None:
        """Inside a read: a live document with a revision in force now, cached per plan."""
        if doc_key not in cache:
            document = self._store.get_document(doc_key)
            found: tuple[Document, Revision] | None = None
            if document is not None and document.purged_at is None and document.doc_id is not None:
                current = next(
                    (rev for rev in self._store.list_revisions(doc_key) if rev.visible(now, now)),
                    None,
                )
                if current is not None:
                    found = (document, current)
            cache[doc_key] = found
        return cache[doc_key]

    def _detect(
        self,
        namespace: str,
        doc_id: str,
        print_: neardup.Fingerprint | None,
        idents: Mapping[str, str],
        source_id: str | None,
        vectors: Sequence[Sequence[float]] | None,
        probe: OverlapProbe | None,
        hint: LabelInfo | None,
        cfg: DetectorConfig,
        now: int,
        *,
        auto_link: bool,
        unordered: Collection[str],
    ) -> Verdict:
        """Inside a read: gather the evidence of layers L1 to L4 and apply the rules (ADR 0007)."""
        cache: dict[str, tuple[Document, Revision] | None] = {}
        keys: set[str] = set()

        def heads(pairs: Iterable[tuple[str, int]]) -> set[str]:
            out: set[str] = set()
            for doc_key, seq in pairs:
                current = self._current_of(doc_key, now, cache)
                if current is not None and current[1].seq == seq:
                    out.add(doc_key)
            return out

        source_keys: set[str] = set()
        if source_id is not None and cfg.use_source_id:
            source_keys = heads(
                self._store.revisions_with_identity(namespace, "source_id", source_id)
            )
            keys |= source_keys
        number = idents.get("doc_number") if cfg.use_identifiers else None
        if number is not None:
            keys |= heads(self._store.revisions_with_identity(namespace, "doc_number", number))
        xmp_values = [
            idents[name]
            for name in ("xmp_original_id", "xmp_derived_from")
            if cfg.use_identifiers and name in idents
        ]
        for value in xmp_values:
            keys |= heads(self._store.revisions_with_identity(namespace, "xmp_original_id", value))
        if print_ is not None and cfg.use_text and print_.version == neardup.VERSION:
            keys |= heads(
                self._store.candidate_revisions(namespace, neardup.buckets(print_.signature))
            )
        coverage: dict[str, tuple[set[int], set[str]]] = {}
        sample_size = 0
        if vectors is not None and probe is not None and cfg.use_vectors and vectors:
            sample = _sample(vectors, cfg.sample)
            sample_size = len(sample)
            where = filters.all_of(filters.visible(now, now), filters.namespace(namespace))
            found = probe.neighbours(sample, where, cfg.neighbours)
            coverage = _coverage(found, cfg.cutoff)
            keys |= set(coverage)
        named: set[str] = set()
        if hint is not None and hint.base:
            named = {
                key
                for key in self._store.documents_named(namespace, hint.base)
                if (current := self._current_of(key, now, cache)) is not None
                and current[0].doc_id != doc_id
            }
            keys |= named
        calibrated = probe is not None and probe.model == cfg.embedding_model
        candidates = [
            candidate
            for doc_key in sorted(keys)
            if (
                candidate := self._candidate(
                    doc_key,
                    now,
                    cache,
                    print_=print_,
                    idents=idents,
                    number=number,
                    xmp_values=xmp_values,
                    coverage=coverage,
                    sample_size=sample_size,
                    incoming_chunks=len(vectors or ()),
                    probe=probe,
                    calibrated=calibrated,
                    source_keys=source_keys,
                    named=named,
                    cfg=cfg,
                )
            )
            is not None
        ]
        blocked = {
            self._family_head(found_doc, now).doc_key
            for name in unordered
            if (found_doc := self._store.find_document(namespace, name)) is not None
        }
        return decide(candidates, cfg, auto_link=auto_link, unordered=blocked)

    def _candidate(
        self,
        doc_key: str,
        now: int,
        cache: dict[str, tuple[Document, Revision] | None],
        *,
        print_: neardup.Fingerprint | None,
        idents: Mapping[str, str],
        number: str | None,
        xmp_values: Sequence[str],
        coverage: Mapping[str, tuple[set[int], set[str]]],
        sample_size: int,
        incoming_chunks: int,
        probe: OverlapProbe | None,
        calibrated: bool,
        source_keys: Collection[str],
        named: Collection[str],
        cfg: DetectorConfig,
    ) -> Candidate | None:
        """Inside a read: the evidence about one candidate document (None if not in force)."""
        current = self._current_of(doc_key, now, cache)
        if current is None:
            return None
        document, revision = current
        theirs = self._store.get_identities(doc_key, revision.seq)
        jaccard = new_in_old = old_in_new = None
        other = self._store.get_fingerprint(doc_key, revision.seq) if print_ else None
        if (
            print_ is not None
            and cfg.use_text
            and other is not None
            and other.version == print_.version
        ):
            jaccard = neardup.similarity(print_.signature, other.signature)
            new_in_old, old_in_new = neardup.containment(jaccard, print_.shingles, other.shingles)
        coverage_new = coverage_old = None
        if sample_size:
            matched, units = coverage.get(doc_key, (set(), set()))
            total = self._unit_count(doc_key, revision, probe)
            coverage_new = len(matched) / sample_size
            coverage_old = (
                min(1.0, len(units) * incoming_chunks / (total * sample_size)) if total else 0.0
            )
        relation = "absent"
        if number is not None and "doc_number" in theirs:
            relation = "agree" if theirs["doc_number"] == number else "conflict"
        revision_relation = _revision_relation(idents.get("rev"), theirs.get("rev"))
        same_code = (
            relation == "agree"
            and revision_relation == "same"
            and (print_ is None or other is None or other.text_hash != print_.text_hash)
        )
        return Candidate(
            doc_key=doc_key,
            namespace=document.namespace,
            doc_id=document.doc_id or "",
            seq=revision.seq,
            label=revision.label,
            jaccard=jaccard,
            new_in_old=new_in_old,
            old_in_new=old_in_new,
            coverage_new=coverage_new,
            coverage_old=coverage_old,
            vector_calibrated=calibrated,
            source_id=doc_key in source_keys,
            doc_number=relation,
            revision=revision_relation,
            same_revision_other_content=same_code,
            xmp=bool(xmp_values) and theirs.get("xmp_original_id") in xmp_values,
            same_name=doc_key in named,
            busy=self._busy(doc_key, now),
        )

    def _unit_count(self, doc_key: str, revision: Revision, probe: OverlapProbe | None) -> int:
        """Inside a read: how many units of the revision the probed store holds."""
        if probe is not None:
            for row in self._store.list_backend_units(doc_key, revision.seq):
                if row.backend == probe.name and row.removed_at is None:
                    return row.unit_count
        return revision.unit_count or 0

    def _busy(self, doc_key: str, now: int) -> bool:
        """Inside a read: the document has a scheduled change, or a change in progress."""
        revisions = self._store.list_revisions(doc_key)
        for rev in revisions:
            if rev.state == State.WRITING:
                return True
            if rev.released and (rev.recorded_at > now or rev.valid_from > now):
                return True
            if rev.visible(now, now) and validity.end_as_known(rev, now) != END:
                return True
        lease = self._store.get_lease(doc_key)
        if lease is not None and lease.expires_at > now:
            return True
        return self._store.get_pending_op(doc_key) is not None

    def _named_alike(
        self, hint: LabelInfo | None, namespace: str | None, doc_id: str, now: int
    ) -> tuple[Match, ...]:
        """Inside a read: documents whose id names the same document with another revision label.

        Only a hint: ``Pump manual Rev.B.pdf`` next to ``Pump manual Rev.A.pdf``.
        """
        if hint is None or not hint.base:
            return ()
        cache: dict[str, tuple[Document, Revision] | None] = {}
        found: list[Match] = []
        for doc_key in self._store.documents_named(namespace, hint.base):
            current = self._current_of(doc_key, now, cache)
            if current is None:
                document = self._store.get_document(doc_key)
                reference = (
                    _reference(self._store.list_revisions(doc_key), now) if document else None
                )
                if document is None or document.doc_id is None or reference is None:
                    continue
                current = (document, reference)
            document, revision = current
            if document.doc_id == doc_id:
                continue
            found.append(
                Match(document.namespace, document.doc_id or "", revision.seq, revision.label)
            )
        return tuple(sorted(found, key=lambda match: (match.namespace, match.doc_id)))

    def plan_batch(
        self,
        namespace: str,
        files: Sequence[BatchFile],
        *,
        probe: OverlapProbe | None = None,
        detect: bool = True,
        auto_link: bool = False,
        config: DetectorConfig | None = None,
        scope: Scope = "namespace",
    ) -> Iterator[BatchStep]:
        """Plan a night batch in a fixed order, one file at a time (ADR 0007).

        Register each yielded plan before asking for the next one: every plan sees the files
        registered before it, so revisions A, B and C of one document in one batch become a chain.
        Files that look related (same id, source id, document number, bytes or text, or a text
        fingerprint above the low threshold) form a group; each group is ordered by revision codes
        when all its files carry comparable ones under one document number, else by the files'
        ``modified_at`` hints when all carry distinct ones. Otherwise the order inside the group is
        unknown, and a link between two of its files stays pending instead of guessing the
        direction. File names never decide the order. The order, and so the result, is the same
        for any order of ``files``. Automatic links need ``auto_link=True``, as in :meth:`plan`.
        """
        cfg = config if config is not None else self._detector
        prepared = [_prepare(file) for file in files]
        for step in _batch_order(prepared, cfg):
            file = files[step.position]
            plan = self._plan(
                namespace,
                file.doc_id,
                file.source,
                text=file.text,
                mime=file.mime,
                scope=scope,
                identifiers=file.identifiers,
                source_id=file.source_id,
                vectors=file.vectors if probe is not None else None,
                probe=probe if file.vectors is not None else None,
                detect=detect,
                auto_link=auto_link,
                config=cfg,
                unordered={files[p].doc_id for p in step.unordered},
                known=(
                    prepared[step.position].rev_id,
                    prepared[step.position].size,
                    prepared[step.position].print_,
                ),
            )
            yield BatchStep(step.position, file, plan, step.group, step.basis)

    # -- registering --------------------------------------------------------------------------

    def register(
        self,
        plan: Plan,
        source: BlobSource,
        *,
        label: str | None = None,
        valid_from: datetime | None = None,
        title: str | None = None,
        doc_number: str | None = None,
        actor: str | None = None,
        created_by: str | None = None,
        approved_by: str | None = None,
        approved_at: datetime | None = None,
        change_note: str | None = None,
        source_uri: str | None = None,
        confirm: bool = False,
    ) -> Revision:
        """Record a planned file as a released revision, in the registry only.

        No vector store is touched: use this for document registers and for revisions that are
        not indexed. The revision is in force from ``valid_from`` (default: now), under the rules
        of ADR 0003. An ``identical`` plan is a no-op that returns the existing revision. Plans
        that need confirmation (``duplicate_of``, ``possible_revision_of``) require
        ``confirm=True``. ``source`` must be the same bytes that were planned.
        """
        if plan.needs_confirmation and not confirm:
            raise ConfirmationRequired(
                f"the plan's decision is {plan.decision.value}; "
                "pass confirm=True to register anyway"
            )
        label = _clean_field("label", label, MAX_LABEL_CHARS)
        title = _clean_field("title", title)
        doc_number = _clean_field("doc_number", doc_number)
        actor = _clean_field("actor", actor)
        created_by = _clean_field("created_by", created_by)
        approved_by = _clean_field("approved_by", approved_by)
        change_note = _clean_field("change_note", change_note)
        source_uri = _clean_field("source_uri", source_uri)
        start = to_ms(valid_from) if valid_from is not None else None
        approved_ms = to_ms(approved_at) if approved_at is not None else None

        rev_id, size, kept = self._take_source(source)
        if rev_id != plan.rev_id:
            raise PlanMismatch("the file differs from the planned file; plan again")

        with self._store.write():
            now = self._tick()
            document = self._store.find_document(plan.namespace, plan.doc_id)
            revisions = self._store.list_revisions(document.doc_key) if document else []
            reference = _reference(revisions, now)
            _check_fresh(plan, document, reference)
            if plan.decision == Decision.IDENTICAL:
                if reference is None:  # pragma: no cover - guarded by the staleness check
                    raise StalePlan("nothing to compare with; plan again")
                return reference
            if document is not None:
                self._take_lease_over(document.doc_key, now, actor)
            if label is not None and any(
                rev.label == label and rev.state != State.ABORTED for rev in revisions
            ):
                raise DuplicateLabel(f"label {label!r} is already used by this document")
            older = self._check_link_targets(plan, now, registry_only=True)

            if document is None:
                document, salt = self._create_document(
                    plan.namespace, plan.doc_id, title, doc_number, now, actor
                )
            else:
                salt = self._salt(document.doc_key)

            effective = start if start is not None else now
            change = validity.plan_release(
                [rev for rev in revisions if rev.released], effective, now
            )
            seq = self._store.allocate_seq(document.doc_key)
            finite_end = change.valid_to != END
            revision = Revision(
                doc_key=document.doc_key,
                seq=seq,
                rev_id=rev_id,
                size=size,
                mime=plan.mime,
                label=label,
                state=State.READY,
                valid_from=effective,
                valid_to=change.valid_to,
                valid_to_recorded_at=now if finite_end else END,
                valid_to_prev=END,
                valid_to_reason="superseded" if finite_end else None,
                recorded_at=now,
                retired_at=END,
                supersedes=change.predecessor,
                approved_by=approved_by,
                approved_at=approved_ms,
                source_uri=source_uri,
                created_by=created_by,
                created_at=now,
                change_note=change_note,
                unit_count=None,
                units_root=None,
                index_state=IndexState.NONE,
                blob_present=kept,
            )
            self._store.insert_revision(revision)
            ended: dict[str, object] | None = None
            if change.predecessor is not None and change.predecessor_old_valid_to is not None:
                self._store.set_validity_end(
                    document.doc_key,
                    change.predecessor,
                    valid_to=effective,
                    recorded_at=now,
                    previous=change.predecessor_old_valid_to,
                    reason="superseded",
                )
                ended = {
                    "seq": change.predecessor,
                    "valid_to": effective,
                    "valid_to_recorded_at": now,
                    "valid_to_prev": change.predecessor_old_valid_to,
                    "valid_to_reason": "superseded",
                }
            self._store_detection_data(document.doc_key, seq, plan)
            auto_id = self._record_links(plan, document.doc_key, now, actor)
            if older is not None and auto_id is not None:
                ended = self._end_by_link(auto_id, older, effective, now)
            self._append(
                now,
                actor,
                "rev.registered",
                document.doc_key,
                seq,
                {
                    "seq": seq,
                    "rev_id": salted_digest(salt, rev_id),
                    "size": size,
                    "mime": plan.mime,
                    "label": _digest(salt, label),
                    "valid_from": effective,
                    "valid_to": change.valid_to,
                    "valid_to_recorded_at": revision.valid_to_recorded_at,
                    "valid_to_reason": revision.valid_to_reason,
                    "recorded_at": now,
                    "supersedes": change.predecessor,
                    "created_by": created_by,
                    "approved_by": approved_by,
                    "approved_at": approved_ms,
                    "source_uri": _digest(salt, source_uri),
                    "change_note": _digest(salt, change_note),
                    "decision": plan.decision.value,
                    "confirmed": confirm,
                    "ended": ended,
                    "evidence": _log_evidence(plan),
                },
            )
        return revision

    def _check_link_targets(
        self, plan: Plan, now: int, *, registry_only: bool = False
    ) -> str | None:
        """Inside a write: the plan's link targets must be unchanged. Returns the key of the
        document an automatic link will end, if any."""
        cache: dict[str, tuple[Document, Revision] | None] = {}
        older: str | None = None
        for proposal in plan.links:
            current = self._current_of(proposal.doc_key, now, cache)
            if current is None or current[1].seq != proposal.target.seq:
                raise StalePlan("a document the plan links to changed after the plan; plan again")
            if proposal.state == LinkState.AUTO:
                if self._busy(proposal.doc_key, now):
                    raise ReplaceInProgress(
                        "the document this file continues is being changed; plan again later"
                    )
                older = proposal.doc_key
        if (
            older is not None
            and registry_only
            and self._stores_holding(older, [rev.seq for rev in self._store.list_revisions(older)])
        ):
            raise ValueError(
                "the document this file continues has units in a vector store; register the "
                "file with begin() and those stores"
            )
        return older

    def _store_detection_data(self, doc_key: str, seq: int, plan: Plan) -> None:
        """Inside a write: the revision's fingerprint and identities, for later detection."""
        if plan.signature is not None and plan.shingles is not None:
            self._store.insert_signature(
                doc_key,
                seq,
                plan.namespace,
                plan.signature,
                version=plan.signature_version or neardup.VERSION,
                shingles=plan.shingles,
                text_hash=plan.text_hash,
            )
        values = dict(plan.identifiers)
        if plan.source_id is not None:
            values["source_id"] = plan.source_id
        if values:
            self._store.insert_identities(doc_key, seq, plan.namespace, values)

    def _record_links(self, plan: Plan, newer_key: str, now: int, actor: str | None) -> str | None:
        """Inside a write: store the plan's links and log them. Returns the automatic link's id."""
        auto_id: str | None = None
        evidence = plan.evidence
        for proposal in plan.links:
            link_id = secrets.token_hex(12)
            candidate = next(
                (
                    c
                    for c in (evidence.candidates if evidence else ())
                    if c.doc_key == proposal.doc_key
                ),
                None,
            )
            stored: dict[str, object] = {
                "rule": proposal.rule,
                "reasons": list(evidence.reasons) if evidence else [],
                "thresholds": dict(evidence.thresholds) if evidence else {},
                "signature_version": evidence.signature_version if evidence else None,
                "candidate": None if candidate is None else candidate.to_dict(),
                "created_state": proposal.state.value,
            }
            self._store.insert_link(
                Link(
                    link_id=link_id,
                    namespace=plan.namespace,
                    newer=None,
                    older=None,
                    state=proposal.state,
                    created_at=now,
                    decided_at=None,
                    decided_by=None,
                    reason=None,
                    detector=evidence.detector if evidence else self._detector.version,
                    evidence=stored,
                    origin=LinkOrigin.RULE if proposal.state == LinkState.AUTO else None,
                    newer_key=newer_key,
                    older_key=proposal.doc_key,
                )
            )
            self._append(
                now,
                actor,
                "link.created",
                newer_key,
                None,
                {
                    "link_id": link_id,
                    "newer": newer_key,
                    "older": proposal.doc_key,
                    "state": proposal.state.value,
                    "rule": proposal.rule,
                    "detector": evidence.detector if evidence else self._detector.version,
                    "candidate": None if candidate is None else candidate.to_dict(content=False),
                },
            )
            if proposal.state == LinkState.AUTO:
                auto_id = link_id
        return auto_id

    def _end_by_link(
        self, link_id: str, older: str, effective: int, now: int, switch_at: int | None = None
    ) -> dict[str, object]:
        """Inside a write: end the older document's revision in force at ``effective`` (registry
        only), and record the values before and after on the link."""
        released = [rev for rev in self._store.list_revisions(older) if rev.released]
        change = validity.plan_release(released, effective, now)
        if change.predecessor is None or change.predecessor_old_valid_to is None:
            raise InvalidValidity(
                "the new revision would take effect before the document it continues"
            )
        at = switch_at if switch_at is not None else now
        before = TimeChange.of(self._revision_in(older, change.predecessor))
        self._store.set_validity_end(
            older,
            change.predecessor,
            valid_to=effective,
            recorded_at=at,
            previous=change.predecessor_old_valid_to,
            reason="superseded",
        )
        after = TimeChange.of(self._revision_in(older, change.predecessor))
        self._store.update_link(
            link_id,
            state=LinkState.AUTO,
            origin=LinkOrigin.RULE,
            older_seq=change.predecessor,
            before=before,
            after=after,
        )
        return {
            "doc_key": older,
            "seq": change.predecessor,
            "valid_to": effective,
            "valid_to_recorded_at": at,
            "valid_to_prev": change.predecessor_old_valid_to,
            "valid_to_reason": "superseded",
        }

    def _revision_in(self, doc_key: str, seq: int) -> Revision:
        """Inside a transaction: a revision that must exist."""
        revision = self._store.get_revision(doc_key, seq)
        if revision is None:  # pragma: no cover - revisions are never deleted
            raise RevciteError(f"revision {seq} of {doc_key} is missing")
        return revision

    # -- safe replace (M2) --------------------------------------------------------------------

    def _take_source(self, source: BlobSource) -> tuple[str, int, bool]:
        """Content id and size of a file to register, and whether a copy of it was stored."""
        if self._originals == "keep":
            rev_id, size = self._blobs.put(source)
            return rev_id, size, True
        rev_id, size = _hash_source(source)
        return rev_id, size, False

    def begin(
        self,
        plan: Plan,
        source: BlobSource,
        adapters: Sequence[Adapter],
        *,
        label: str | None = None,
        valid_from: datetime | None = None,
        title: str | None = None,
        doc_number: str | None = None,
        actor: str | None = None,
        created_by: str | None = None,
        change_note: str | None = None,
        source_uri: str | None = None,
        confirm: bool = False,
    ) -> Transaction:
        """Start writing a new, invisible revision into the stores ``adapters`` (ADR 0002).

        Takes the document's lease, stores the original file and returns a
        :class:`~revcite.replace.Transaction`. Write each unit with the point id and payload
        fields from :meth:`~revcite.replace.Transaction.unit_payload`, then call
        :meth:`~revcite.replace.Transaction.commit`. The new revision is in force from
        ``valid_from`` (default: the switch time).
        """
        if plan.decision == Decision.IDENTICAL:
            raise IdenticalRevision("the file is identical to the current revision")
        if plan.needs_confirmation and not confirm:
            raise ConfirmationRequired(
                f"the plan's decision is {plan.decision.value}; pass confirm=True to go ahead"
            )
        stores = _check_adapters(adapters)
        label = _clean_field("label", label, MAX_LABEL_CHARS)
        title = _clean_field("title", title)
        doc_number = _clean_field("doc_number", doc_number)
        actor = _clean_field("actor", actor)
        created_by = _clean_field("created_by", created_by)
        change_note = _clean_field("change_note", change_note)
        source_uri = _clean_field("source_uri", source_uri)
        start = to_ms(valid_from) if valid_from is not None else END
        rev_id, size, kept = self._take_source(source)
        if rev_id != plan.rev_id:
            raise PlanMismatch("the file differs from the planned file; plan again")
        owner = secrets.token_hex(8)
        taken_over: tuple[str, int] | None = None
        with self._store.write():
            now = self._tick()
            document = self._store.find_document(plan.namespace, plan.doc_id)
            revisions = self._store.list_revisions(document.doc_key) if document else []
            _check_fresh(plan, document, _reference(revisions, now))
            if document is None:
                document, salt = self._create_document(
                    plan.namespace, plan.doc_id, title, doc_number, now, actor
                )
            else:
                salt = self._salt(document.doc_key)
                taken_over = self._take_lease_over(document.doc_key, now, actor)
                if label is not None and any(
                    rev.label == label and rev.state != State.ABORTED for rev in revisions
                ):
                    raise DuplicateLabel(f"label {label!r} is already used by this document")
            older = self._check_link_targets(plan, now)
            seq = self._store.allocate_seq(document.doc_key)
            self._store.insert_revision(
                Revision(
                    doc_key=document.doc_key,
                    seq=seq,
                    rev_id=rev_id,
                    size=size,
                    mime=plan.mime,
                    label=label,
                    state=State.WRITING,
                    valid_from=start,
                    valid_to=END,
                    valid_to_recorded_at=END,
                    valid_to_prev=END,
                    valid_to_reason=None,
                    recorded_at=END,
                    retired_at=END,
                    supersedes=None,
                    approved_by=None,
                    approved_at=None,
                    source_uri=source_uri,
                    created_by=created_by,
                    created_at=now,
                    change_note=change_note,
                    unit_count=None,
                    units_root=None,
                    index_state=IndexState.NONE,
                    blob_present=kept,
                )
            )
            self._store_detection_data(document.doc_key, seq, plan)
            self._record_links(plan, document.doc_key, now, actor)
            self._store.put_lease(Lease(document.doc_key, owner, seq, now + self._lease_ms))
            if older is not None:
                self._take_lease_over(older, now, actor)
                self._store.put_lease(Lease(older, owner, 0, now + self._lease_ms))
            self._append(
                now,
                actor,
                "rev.begin",
                document.doc_key,
                seq,
                {
                    "seq": seq,
                    "rev_id": salted_digest(salt, rev_id),
                    "size": size,
                    "mime": plan.mime,
                    "label": _digest(salt, label),
                    "valid_from": start,
                    "created_by": created_by,
                    "source_uri": _digest(salt, source_uri),
                    "change_note": _digest(salt, change_note),
                    "decision": plan.decision.value,
                    "confirmed": confirm,
                    "adapters": sorted(stores),
                    "evidence": _log_evidence(plan),
                },
            )
        if taken_over is not None:
            for adapter in stores.values():
                with contextlib.suppress(Exception):
                    adapter.delete(filters.writing(*taken_over))
        self._ensure_indexes(stores.values())
        transaction = Transaction(
            self,
            namespace=plan.namespace,
            doc_id=plan.doc_id,
            doc_key=document.doc_key,
            seq=seq,
            rev_id=rev_id,
            label=label,
            adapters=list(stores.values()),
            owner=owner,
            actor=actor,
            linked=older,
        )
        self._hook("begun")
        return transaction

    def recover(self, adapters: Sequence[Adapter], *, actor: str | None = None) -> RecoveryReport:
        """Bring the registry and the stores back to a consistent state (ADR 0002).

        Rolls planned switches forward, aborts revisions whose writer is gone, deletes invisible
        units that belong to no live revision, and applies pending retention deletions. Safe to
        run at start-up and at any time; running it twice changes nothing.
        """
        stores = _check_adapters(adapters)
        completed: list[tuple[str, int]] = []
        aborted: list[tuple[str, int]] = []
        skipped: list[str] = []
        rolled_back: list[tuple[str, int]] = []
        for plan in self.pending_switches():
            missing = sorted(set(plan.adapters) - set(stores))
            if missing:
                skipped.append(f"switch of {plan.doc_key} revision {plan.seq} needs {missing}")
                continue
            try:
                if plan.status == "undoing":
                    # A failed switch whose undo did not finish: finish the undo, never roll
                    # forward (the undo may already have deleted new units in some stores).
                    undo_switch(plan, stores, self._hook)
                    self._abort_revision(
                        plan.doc_key, plan.seq, reason="switch failed; undo finished", actor=actor
                    )
                    rolled_back.append((plan.doc_key, plan.seq))
                    continue
                apply_switch(plan, stores, self._hook)
                self._confirm_switch(plan, actor=actor, recovered=True)
                self._finish_switch(plan, stores, owner=None, wait=False, actor=actor)
            except Exception as exc:  # reported, and retried by the next run
                skipped.append(f"switch of {plan.doc_key} revision {plan.seq} failed: {exc}")
                continue
            completed.append((plan.doc_key, plan.seq))

        operations, undone = self._recover_operations(stores, actor, skipped)

        now = self.now()
        with self._store.read():
            writing = self._store.writing_revisions()
            leases = {rev.doc_key: self._store.get_lease(rev.doc_key) for rev in writing}
            switches = {
                (rev.doc_key, rev.seq): self._store.get_switch(rev.doc_key, rev.seq)
                for rev in writing
            }
        for rev in writing:
            lease = leases[rev.doc_key]
            if lease is not None and lease.seq == rev.seq and lease.expires_at > now:
                continue  # still being written
            switch = switches[(rev.doc_key, rev.seq)]
            if switch is not None and switch.status in ("planned", "undoing"):
                continue  # handled above (or skipped for a missing store)
            try:
                for adapter in stores.values():
                    adapter.delete(filters.writing(rev.doc_key, rev.seq))
            except Exception as exc:
                skipped.append(f"cleanup of {rev.doc_key} revision {rev.seq} failed: {exc}")
                continue
            self._abort_revision(
                rev.doc_key, rev.seq, reason="abandoned: lease expired", actor=actor
            )
            aborted.append((rev.doc_key, rev.seq))

        orphans = self._delete_orphans(stores)
        archived = self._apply_retention(stores, actor)
        return RecoveryReport(
            completed=tuple(completed),
            aborted=tuple(rolled_back + aborted),
            orphans_deleted=tuple(orphans),
            archived=tuple(archived),
            skipped=tuple(skipped),
            operations=tuple(operations),
            operations_undone=tuple(undone),
        )

    def adopt(
        self,
        namespace: str,
        doc_id: str,
        adapters: Sequence[Adapter],
        where: Expr | Mapping[str, Expr],
        *,
        rev_id: str | None = None,
        size: int | None = None,
        mime: str | None = None,
        label: str | None = None,
        valid_from: datetime | None = None,
        recorded_at: datetime | None = None,
        title: str | None = None,
        doc_number: str | None = None,
        actor: str | None = None,
        created_by: str | None = None,
        wait: bool = True,
    ) -> Revision:
        """Make the points a host already indexed into revision 1 of a new document.

        Nothing is re-embedded: the matching points (``where``, in the host's own payload
        fields, per store or one filter for all) get revcite's fields. The original file may be
        gone: ``rev_id`` is then the host's stored ``sha256:`` hash, or ``None``. ``recorded_at``
        imports the host's own indexing time; the event marks it as imported.

        Adopt every document before retrieval starts using revcite's filters: points without
        revcite's fields never match them.
        """
        ns = _clean_namespace(namespace)
        did = _clean_doc_id(doc_id)
        stores = _check_adapters(adapters)
        if rev_id is not None and not is_content_id(rev_id):
            raise ValueError("rev_id must be a 'sha256:<hex>' content identifier or None")
        selectors = {
            name: (where[name] if isinstance(where, Mapping) else where) for name in stores
        }
        label = _clean_field("label", label, MAX_LABEL_CHARS)
        title = _clean_field("title", title)
        doc_number = _clean_field("doc_number", doc_number)
        actor = _clean_field("actor", actor)
        created_by = _clean_field("created_by", created_by)
        start = to_ms(valid_from) if valid_from is not None else END
        imported = to_ms(recorded_at) if recorded_at is not None else None
        owner = secrets.token_hex(8)
        with self._store.write():
            now = self._tick()
            if self._store.find_document(ns, did) is not None:
                raise ValueError(f"{ns}/{did} is already registered; plan a new revision instead")
            document, salt = self._create_document(ns, did, title, doc_number, now, actor)
            seq = self._store.allocate_seq(document.doc_key)
            self._store.insert_revision(
                Revision(
                    doc_key=document.doc_key,
                    seq=seq,
                    rev_id=rev_id,
                    size=size,
                    mime=mime,
                    label=label,
                    state=State.WRITING,
                    valid_from=start,
                    valid_to=END,
                    valid_to_recorded_at=END,
                    valid_to_prev=END,
                    valid_to_reason=None,
                    recorded_at=END,
                    retired_at=END,
                    supersedes=None,
                    approved_by=None,
                    approved_at=None,
                    source_uri=None,
                    created_by=created_by,
                    created_at=now,
                    change_note=None,
                    unit_count=None,
                    units_root=None,
                    index_state=IndexState.NONE,
                    blob_present=False,
                )
            )
            self._store.put_lease(Lease(document.doc_key, owner, seq, now + self._lease_ms))
            self._append(
                now,
                actor,
                "rev.begin",
                document.doc_key,
                seq,
                {
                    "seq": seq,
                    "rev_id": _digest(salt, rev_id),
                    "size": size,
                    "mime": mime,
                    "label": _digest(salt, label),
                    "valid_from": start,
                    "created_by": created_by,
                    "source_uri": None,
                    "change_note": None,
                    "decision": "adopted",
                    "confirmed": True,
                    "adapters": sorted(stores),
                },
            )
        self._ensure_indexes(stores.values())
        tag: dict[str, str | int] = {
            NS: ns,
            DOC: document.doc_key,
            SEQ: seq,
            STATE: "writing",
            REC_FROM: END,
            REC_TO: END,
            VAL_FROM: END,
            VAL_TO: END,
            VAL_TO_REC: END,
            VAL_TO_PREV: END,
            CUR_FROM: END,
            CUR_TO: END,
        }
        if rev_id is not None:
            tag[REV] = rev_id
        if label is not None:
            tag[LABEL] = label
        counts: dict[str, int] = {}
        try:
            for name, adapter in stores.items():
                adapter.set_fields(selectors[name], tag)
                counts[name] = adapter.count(filters.writing(document.doc_key, seq))
        except Exception:
            self._abort_revision(document.doc_key, seq, reason="adoption failed", actor=actor)
            raise
        if not any(counts.values()):
            self._abort_revision(document.doc_key, seq, reason="no points matched", actor=actor)
            raise ValueError(f"no points matched the filter for {ns}/{did}")
        plan = self._plan_switch(
            doc_key=document.doc_key,
            seq=seq,
            owner=owner,
            adapters=stores,
            units=counts,
            unit_rows=[],
            approved_by=None,
            approved_at=None,
            actor=actor,
            switch_at=imported,
        )
        apply_switch(plan, stores, self._hook)
        revision = self._confirm_switch(plan, actor=actor, imported=imported is not None)
        self._finish_switch(plan, stores, owner=owner, wait=wait, actor=actor)
        return revision

    def pending_switches(self) -> list[SwitchPlan]:
        """Switches not finished: planned but not confirmed, or being undone after a failure."""
        with self._store.read():
            return self._store.list_switches("planned") + self._store.list_switches("undoing")

    def _plan_switch(
        self,
        *,
        doc_key: str,
        seq: int,
        owner: str,
        adapters: Mapping[str, Adapter],
        units: Mapping[str, int],
        unit_rows: Sequence[tuple[str, int, str, str, str, str | None]],
        approved_by: str | None,
        approved_at: int | None,
        actor: str | None,
        switch_at: int | None = None,
    ) -> SwitchPlan:
        """Check the lease, compute the validity change and store the switch plan."""
        with self._store.write():
            now = self._tick()
            lease = self._store.get_lease(doc_key)
            if lease is None or lease.owner != owner or lease.seq != seq or lease.expires_at <= now:
                raise LeaseLost(f"the lease on revision {seq} expired or was taken over")
            revision = self._store.get_revision(doc_key, seq)
            if revision is None or revision.state != State.WRITING:  # pragma: no cover
                raise LeaseLost(f"revision {seq} is no longer being written")
            at = switch_at if switch_at is not None else now + self._switch_delay
            released = [rev for rev in self._store.list_revisions(doc_key) if rev.released]
            effective = revision.valid_from if revision.valid_from != END else at
            link = self._applying_link(doc_key) if not released else None
            pred_doc: str | None = None
            if link is not None:
                older_lease = self._store.get_lease(link.older_key)
                if older_lease is None or older_lease.owner != owner:
                    raise LeaseLost("the lease on the document this file continues was lost")
                released = [
                    rev for rev in self._store.list_revisions(link.older_key) if rev.released
                ]
                pred_doc = link.older_key
                self._store.put_lease(
                    Lease(
                        link.older_key,
                        owner,
                        0,
                        max(older_lease.expires_at, at + self._lease_ms),
                    )
                )
            change = validity.plan_release(released, effective, max(at, now))
            if link is not None and change.predecessor is None:
                raise InvalidValidity(
                    "the new revision would take effect before the document it continues"
                )
            predecessor = next((rev for rev in released if rev.seq == change.predecessor), None)
            plan = SwitchPlan(
                doc_key=doc_key,
                seq=seq,
                status="planned",
                switch_at=at,
                valid_from=effective,
                valid_to=change.valid_to,
                predecessor=change.predecessor,
                pred_valid_to=predecessor.valid_to if predecessor else None,
                pred_valid_to_recorded_at=(
                    predecessor.valid_to_recorded_at if predecessor else None
                ),
                pred_valid_to_prev=predecessor.valid_to_prev if predecessor else None,
                pred_valid_to_reason=predecessor.valid_to_reason if predecessor else None,
                adapters=tuple(adapters),
                units=dict(units),
                retention={name: adapter.retention for name, adapter in adapters.items()},
                planned_at=now,
                pred_doc_key=pred_doc,
            )
            self._store.insert_switch(plan)
            self._store.insert_units(unit_rows)
            self._store.set_approval(doc_key, seq, approved_by, approved_at)
            self._store.put_lease(
                Lease(doc_key, owner, seq, max(lease.expires_at, at + self._lease_ms))
            )
            self._append(
                now,
                actor,
                "rev.switch_planned",
                doc_key,
                seq,
                {
                    "seq": seq,
                    "switch_at": at,
                    "valid_from": effective,
                    "valid_to": change.valid_to,
                    "predecessor": change.predecessor,
                    "predecessor_doc": pred_doc,
                    "adapters": list(adapters),
                    "units": dict(units),
                    "approved_by": approved_by,
                    "approved_at": approved_at,
                },
            )
        return plan

    def _confirm_switch(
        self,
        plan: SwitchPlan,
        *,
        actor: str | None,
        recovered: bool = False,
        imported: bool = False,
    ) -> Revision:
        """Record the released revision and the predecessor's end. Safe to repeat."""
        with self._store.write():
            now = self._tick()
            current = self._store.get_switch(plan.doc_key, plan.seq)
            revision = self._store.get_revision(plan.doc_key, plan.seq)
            if current is None or revision is None:  # pragma: no cover - plans are never deleted
                raise RevciteError(f"no switch plan for revision {plan.seq}")
            if current.status == "done":
                return revision
            if current.status == "aborted":
                raise RevciteError(f"the switch of revision {plan.seq} was aborted")
            finite = plan.valid_to != END
            total = sum(plan.units.values())
            self._store.release_revision(
                plan.doc_key,
                plan.seq,
                valid_from=plan.valid_from,
                valid_to=plan.valid_to,
                valid_to_recorded_at=plan.switch_at if finite else END,
                valid_to_reason="superseded" if finite else None,
                recorded_at=plan.switch_at,
                supersedes=plan.predecessor,
                unit_count=total,
                units_root=units_digest(self._store.list_units(plan.doc_key, plan.seq)),
                index_state=IndexState.INDEXED if total else IndexState.NONE,
            )
            ended: dict[str, object] | None = None
            if plan.predecessor is not None and plan.pred_valid_to is not None:
                key = plan.predecessor_key
                before = TimeChange.of(self._revision_in(key, plan.predecessor))
                self._store.set_validity_end(
                    key,
                    plan.predecessor,
                    valid_to=plan.valid_from,
                    recorded_at=plan.switch_at,
                    previous=plan.pred_valid_to,
                    reason="superseded",
                )
                ended = {
                    "seq": plan.predecessor,
                    "valid_to": plan.valid_from,
                    "valid_to_recorded_at": plan.switch_at,
                    "valid_to_prev": plan.pred_valid_to,
                    "valid_to_reason": "superseded",
                }
                if plan.pred_doc_key is not None:
                    ended["doc_key"] = plan.pred_doc_key
                    link = self._applying_link(plan.doc_key)
                    if link is not None:
                        self._store.update_link(
                            link.link_id,
                            state=LinkState.AUTO,
                            origin=LinkOrigin.RULE,
                            older_seq=plan.predecessor,
                            before=before,
                            after=TimeChange.of(self._revision_in(key, plan.predecessor)),
                        )
            for name, count in plan.units.items():
                self._store.insert_backend_units(
                    BackendUnits(
                        plan.doc_key,
                        plan.seq,
                        name,
                        count,
                        plan.retention.get(name, "keep"),
                        None,
                    )
                )
            self._store.set_switch_status(plan.doc_key, plan.seq, "done", now)
            late = now >= plan.switch_at and not imported
            self._append(
                now,
                actor,
                "rev.released",
                plan.doc_key,
                plan.seq,
                {
                    "seq": plan.seq,
                    "valid_from": plan.valid_from,
                    "valid_to": plan.valid_to,
                    "valid_to_recorded_at": plan.switch_at if finite else END,
                    "valid_to_reason": "superseded" if finite else None,
                    "recorded_at": plan.switch_at,
                    "supersedes": plan.predecessor,
                    "switch_at": plan.switch_at,
                    "units": dict(plan.units),
                    "late": late,
                    "recovered": recovered,
                    "imported": imported,
                    "ended": ended,
                },
            )
            if late:
                self._append(
                    now,
                    actor,
                    "rev.switch_late",
                    plan.doc_key,
                    plan.seq,
                    {"seq": plan.seq, "switch_at": plan.switch_at, "late_by": now - plan.switch_at},
                )
            released = self._store.get_revision(plan.doc_key, plan.seq)
        if released is None:  # pragma: no cover
            raise RevciteError(f"revision {plan.seq} disappeared")
        return released

    def _finish_switch(
        self,
        plan: SwitchPlan,
        adapters: Mapping[str, Adapter],
        *,
        owner: str | None,
        wait: bool,
        actor: str | None = None,
    ) -> None:
        """Wait for T if asked (or if retention must delete), apply retention, free the lease."""
        deleting = (
            [name for name in plan.adapters if plan.retention.get(name) == "delete_on_supersede"]
            if plan.predecessor is not None
            else []
        )
        if wait or deleting:
            self._clock.sleep_until(plan.switch_at)
            self._hook("waited")
        archived: list[str] = []
        if plan.predecessor is not None:
            for name in deleting:
                try:
                    adapters[name].delete(filters.revision(plan.doc_key, plan.predecessor))
                except Exception:  # noqa: S112 - recover() retries retention later
                    continue
                archived.append(name)
                self._hook(f"archived:{name}")
        with self._store.write():
            now = self._tick()
            if plan.predecessor is not None:
                for name in archived:
                    self._archive(plan.doc_key, plan.predecessor, name, now, actor)
            lease = self._store.get_lease(plan.doc_key)
            if lease is not None and lease.seq == plan.seq and owner in (None, lease.owner):
                if self._clock.now_ms() >= plan.switch_at:
                    self._store.delete_lease(plan.doc_key)
                else:
                    self._store.put_lease(
                        Lease(plan.doc_key, lease.owner, plan.seq, plan.switch_at)
                    )
            if plan.pred_doc_key is not None:
                older = self._store.get_lease(plan.pred_doc_key)
                if older is not None and older.seq == 0 and owner in (None, older.owner):
                    if self._clock.now_ms() >= plan.switch_at:
                        self._store.delete_lease(plan.pred_doc_key)
                    else:
                        self._store.put_lease(
                            Lease(plan.pred_doc_key, older.owner, 0, plan.switch_at)
                        )

    def _applying_link(self, doc_key: str) -> Link | None:
        """Inside a transaction: the automatic link of a new document not yet in effect."""
        return next(
            (
                link
                for link in self._store.list_links(doc_key=doc_key)
                if link.newer_key == doc_key
                and link.state == LinkState.AUTO
                and link.older_seq is None
            ),
            None,
        )

    def _apply_retention(
        self, stores: Mapping[str, Adapter], actor: str | None
    ) -> list[tuple[str, str, int]]:
        """Delete superseded units where the store's retention says so and the switch passed."""
        now = self.now()
        done: list[tuple[str, str, int]] = []
        with self._store.read():
            rows = [
                row
                for row in self._store.list_backend_units()
                if row.retention == "delete_on_supersede" and row.removed_at is None
            ]
            revisions = {
                (row.doc_key, row.seq): self._store.get_revision(row.doc_key, row.seq)
                for row in rows
            }
        for row in rows:
            revision = revisions[(row.doc_key, row.seq)]
            if (
                revision is None
                or row.backend not in stores
                or validity.end_as_known(revision, now) > now
            ):
                continue
            stores[row.backend].delete(filters.revision(row.doc_key, row.seq))
            with self._store.write():
                self._archive(row.doc_key, row.seq, row.backend, self._tick(), actor)
            done.append((row.backend, row.doc_key, row.seq))
        return done

    def _archive(self, doc_key: str, seq: int, backend: str, now: int, actor: str | None) -> None:
        """Inside a write transaction: record that retention removed units from one store."""
        self._store.mark_backend_removed(doc_key, seq, backend, now)
        rows = self._store.list_backend_units(doc_key, seq)
        if rows and all(row.removed_at is not None for row in rows):
            self._store.set_index_state(doc_key, seq, IndexState.REMOVED)
        self._append(now, actor, "units.archived", doc_key, seq, {"seq": seq, "backend": backend})

    def _mark_undoing(self, plan: SwitchPlan) -> None:
        """Persist that a failed switch is being undone, before the first undo write."""
        with self._store.write():
            now = self._tick()
            self._store.set_switch_status(plan.doc_key, plan.seq, "undoing", now)

    def _abort_revision(self, doc_key: str, seq: int, *, reason: str, actor: str | None) -> None:
        """Mark a revision that is being written as aborted and free its lease."""
        with self._store.write():
            now = self._tick()
            revision = self._store.get_revision(doc_key, seq)
            lease = self._store.get_lease(doc_key)
            owner = lease.owner if lease is not None and lease.seq == seq else None
            if lease is not None and lease.seq == seq:
                self._store.delete_lease(doc_key)
            if revision is None or revision.state != State.WRITING:
                return
            self._store.set_revision_state(doc_key, seq, State.ABORTED)
            switch = self._store.get_switch(doc_key, seq)
            if switch is not None and switch.status in ("planned", "undoing"):
                self._store.set_switch_status(doc_key, seq, "aborted", now)
            self._append(
                now, actor, "rev.aborted", doc_key, seq, {"seq": seq, "reason": reason[:200]}
            )
            self._void_links(doc_key, now, actor, owner)

    def _void_links(self, doc_key: str, now: int, actor: str | None, owner: str | None) -> None:
        """Inside a write: links of a new document whose first revision was aborted are void."""
        if any(rev.released for rev in self._store.list_revisions(doc_key)):
            return
        for link in self._store.list_links(doc_key=doc_key):
            if link.newer_key != doc_key or link.state not in (LinkState.AUTO, LinkState.PENDING):
                continue
            self._store.update_link(
                link.link_id,
                state=LinkState.REJECTED,
                origin=None,
                decided_at=now,
                reason="aborted",
            )
            self._append(
                now,
                actor,
                "link.rejected",
                doc_key,
                None,
                {
                    "link_id": link.link_id,
                    "reason": "aborted",
                    "state_before": link.state.value,
                    "origin": None,
                },
            )
            older = self._store.get_lease(link.older_key)
            if older is not None and older.seq == 0 and owner is not None and older.owner == owner:
                self._store.delete_lease(link.older_key)

    def _check_lease(self, doc_key: str, owner: str, seq: int) -> None:
        """Raise :class:`LeaseLost` unless ``owner`` holds a live lease on revision ``seq``."""
        now = self.now()
        with self._store.read():
            lease = self._store.get_lease(doc_key)
        if lease is None or lease.owner != owner or lease.seq != seq or lease.expires_at <= now:
            raise LeaseLost(f"the lease on revision {seq} expired or was taken over")

    def _renew_lease(self, doc_key: str, owner: str, lease_ms: int | None) -> None:
        with self._store.write():
            now = self._tick()
            lease = self._store.get_lease(doc_key)
            if lease is None or lease.owner != owner or lease.expires_at <= now:
                raise LeaseLost("the lease expired or was taken over")
            extra = lease_ms if lease_ms is not None else self._lease_ms
            self._store.put_lease(Lease(doc_key, owner, lease.seq, now + extra))

    def _take_lease_over(self, doc_key: str, now: int, actor: str | None) -> tuple[str, int] | None:
        """Inside a write transaction: refuse a live lease, take over an expired one.

        Returns the abandoned revision whose leftover units the caller should delete, if any.
        """
        if self._store.get_pending_op(doc_key) is not None:
            raise ReplaceInProgress(
                "a withdrawal, cancellation or purge of this document is pending; "
                "run recover() first"
            )
        lease = self._store.get_lease(doc_key)
        if lease is None:
            return None
        if lease.expires_at > now:
            raise ReplaceInProgress(
                f"revision {lease.seq} of this document is being written "
                f"(lease until {iso(lease.expires_at)})"
            )
        switch = self._store.get_switch(doc_key, lease.seq)
        if switch is not None and switch.status in ("planned", "undoing"):
            raise ReplaceInProgress("a switch of this document is pending; run recover() first")
        self._store.delete_lease(doc_key)
        stale = self._store.get_revision(doc_key, lease.seq)
        if stale is None or stale.state != State.WRITING:
            return None
        self._store.set_revision_state(doc_key, lease.seq, State.ABORTED)
        self._append(
            now,
            actor,
            "rev.aborted",
            doc_key,
            lease.seq,
            {"seq": lease.seq, "reason": "lease expired; taken over by a new writer"},
        )
        return (doc_key, lease.seq)

    def _create_document(
        self,
        namespace: str,
        doc_id: str,
        title: str | None,
        doc_number: str | None,
        now: int,
        actor: str | None,
    ) -> tuple[Document, bytes]:
        """Inside a write transaction: create a document and log it."""
        salt = secrets.token_bytes(32)
        document = Document(
            doc_key=secrets.token_hex(16),
            namespace=namespace,
            doc_id=doc_id,
            title=title,
            doc_number=doc_number,
            created_at=now,
            next_seq=1,
            purged_at=None,
        )
        self._store.insert_document(document, salt)
        self._append(
            now,
            actor,
            "doc.created",
            document.doc_key,
            None,
            {
                "namespace": namespace,
                "doc_id": salted_digest(salt, doc_id),
                "title": _digest(salt, title),
                "doc_number": _digest(salt, doc_number),
                "created_at": now,
            },
        )
        return document, salt

    def _ensure_indexes(self, adapters: Iterable[Adapter]) -> None:
        for adapter in adapters:
            if adapter.name not in self._indexed:
                adapter.ensure_indexes()
                self._indexed.add(adapter.name)

    # -- withdrawal, cancellation and purge (M4) -----------------------------------------------

    def withdraw(
        self,
        namespace: str,
        doc_id: str,
        adapters: Sequence[Adapter] = (),
        *,
        at: datetime | None = None,
        cancel_scheduled: bool = False,
        actor: str | None = None,
        wait: bool = True,
    ) -> Revision:
        """Withdraw a document: from ``at`` on, no revision of it is in force (ADR 0003).

        ``at`` defaults to the switch time, a moment from now. It may lie in the past (a backdated
        withdrawal) or in the future. Revisions scheduled to take effect after ``at`` must be
        cancelled first; ``cancel_scheduled=True`` cancels them in the same call. Pass every store
        that holds units of the document: the stores switch at the same instant as the registry
        (ADR 0002). Returns the withdrawn revision.
        """
        stores = _optional_stores(adapters)
        actor = _clean_field("actor", actor)
        document = self._live_document(namespace, doc_id)
        when = to_ms(at) if at is not None else None
        if cancel_scheduled:
            limit = when if when is not None else self.now() + self._switch_delay
            scheduled = [
                rev
                for rev in self.revisions(namespace, doc_id)
                if rev.released and rev.valid_from > limit
            ]
            for rev in sorted(scheduled, key=lambda item: item.valid_from, reverse=True):
                self.cancel(namespace, doc_id, rev.seq, adapters, actor=actor, wait=True)

        def plan(
            revisions: Sequence[Revision], now: int, switch_at: int
        ) -> tuple[int, list[tuple[validity.TimeChange, validity.TimeChange]]]:
            effective = when if when is not None else switch_at
            before, after = validity.plan_withdrawal(revisions, effective, now, switch_at)
            return before.seq, [(before, after)]

        pending, owner = self._start_op(document, "withdraw", stores, actor, plan)
        self._run_op(pending, stores, owner=owner, actor=actor, wait=wait)
        return self._revision(document.doc_key, pending.target)

    def cancel(
        self,
        namespace: str,
        doc_id: str,
        revision: str | int,
        adapters: Sequence[Adapter] = (),
        *,
        actor: str | None = None,
        wait: bool = True,
    ) -> Revision:
        """Cancel a released revision before it takes effect; its predecessor stays in force.

        ``revision`` is a label or a revision number. The revision must take effect after the
        switch time. Pass every store that holds units of the document. Returns the cancelled
        revision (status ``cancelled``).
        """
        stores = _optional_stores(adapters)
        actor = _clean_field("actor", actor)
        document = self._live_document(namespace, doc_id)
        seq = self._revision_number(document.doc_key, revision)

        def plan(
            revisions: Sequence[Revision], now: int, switch_at: int
        ) -> tuple[int, list[tuple[validity.TimeChange, validity.TimeChange]]]:
            return seq, validity.plan_cancel(revisions, seq, now, switch_at)

        pending, owner = self._start_op(document, "cancel", stores, actor, plan)
        self._run_op(pending, stores, owner=owner, actor=actor, wait=wait)
        return self._revision(document.doc_key, seq)

    def purge(
        self,
        namespace: str,
        doc_id: str,
        adapters: Sequence[Adapter] = (),
        *,
        reason: str = "erasure-request",
        include_duplicates: bool = False,
        on_shared: OnShared = "raise",
        actor: str | None = None,
    ) -> PurgeReport:
        """Erase a document: its units in every store, its original files and its metadata.

        Use it for hard deletes such as erasure requests (ADR 0005). Pass every store that holds
        units of the document. ``reason`` is a short code (for example ``erasure-request``), never
        free text: it goes into the permanent log. What stays is content-free: the opaque key,
        times and counts, and a ``doc.purged`` tombstone, so the log still verifies.

        If another document holds the same original file, the purge would leave that content in
        place, so it raises :class:`~revcite.errors.SharedContent` naming those documents;
        ``include_duplicates=True`` purges them in the same call. ``on_shared="keep_content"`` is
        for hosts where several documents may hold the same bytes on purpose (one file synced
        under two paths): only this document is erased, a stored original is deleted only when no
        other live document refers to it, and :attr:`PurgeReport.kept_files` names the ones kept.
        The report lists the deleted point ids, so the host can delete what it derived from them
        (for example page images).
        """
        if on_shared not in ("raise", "keep_content"):
            raise ValueError(f"on_shared must be 'raise' or 'keep_content', not {on_shared!r}")
        if on_shared == "keep_content" and include_duplicates:
            raise ValueError("include_duplicates and on_shared='keep_content' exclude each other")
        stores = _optional_stores(adapters)
        actor = _clean_field("actor", actor)
        code = _reason_code(reason)
        document = self._live_document(namespace, doc_id)
        if on_shared == "keep_content":
            group = self._sharing_group(document)
            kept = self._shared_files(group, only=document.doc_key)
            report = self._purge_one(document, stores, code, actor)
            return dataclasses.replace(report, kept_files=kept)
        group = self._sharing_group(document)
        shared = self._shared_files(group)
        if len(group) > 1 and not include_duplicates:
            others = tuple((doc.namespace, doc.doc_id or "") for doc in group[1:])
            names = ", ".join(f"{ns}/{did}" for ns, did in others)
            mine = self._shared_files([document, *group[1:]], only=document.doc_key)
            raise SharedContent(
                f"the same original file ({', '.join(mine)}) is also held by {names}; purge "
                "those documents too (include_duplicates=True), or the content stays in the "
                "registry",
                documents=others,
                rev_ids=mine,
            )
        reports = [self._purge_one(doc, stores, code, actor) for doc in group]
        purged = {(report.namespace, report.doc_id) for report in reports}
        return dataclasses.replace(
            reports[0],
            blobs_deleted=sum(report.blobs_deleted for report in reports),
            also_purged=tuple((report.namespace, report.doc_id) for report in reports[1:]),
            shared_files=shared,
            links=tuple(dict.fromkeys(i for report in reports for i in report.links)),
            still_superseded=tuple(
                dict.fromkeys(
                    pair
                    for report in reports
                    for pair in report.still_superseded
                    if pair not in purged
                )
            ),
        )

    def gc(
        self,
        adapters: Sequence[Adapter] = (),
        *,
        keep_last: int | None = None,
        keep_days: float | None = None,
        orphan_blob_age: timedelta = timedelta(hours=1),
        dry_run: bool = True,
        actor: str | None = None,
    ) -> GcReport:
        """Apply retention: delete the units of old revisions that the policy does not keep.

        - With neither ``keep_last`` nor ``keep_days``, every revision is kept (the default
          policy); only stores with ``delete_on_supersede`` lose their ended revisions.
        - ``keep_last=N`` keeps the N latest revisions that took effect, the current one included.
        - ``keep_days=D`` keeps revisions that ended less than D days ago.
        - Given both, a revision is kept if either rule keeps it.

        Current and scheduled revisions are never touched. A revision whose units are gone from
        every store becomes ``archived``; its registry entry and original file stay. Original files
        that no revision refers to any more are deleted once older than ``orphan_blob_age``.
        ``dry_run`` (the default) only reports; a real run deletes exactly what the dry run
        reported at the same moment.
        """
        stores = _optional_stores(adapters)
        actor = _clean_field("actor", actor)
        if keep_last is not None and keep_last < 1:
            raise ValueError("keep_last must be at least 1")
        if keep_days is not None and keep_days < 0:
            raise ValueError("keep_days must not be negative")
        now = self.now()
        items, skipped = self._gc_items(stores, keep_last, keep_days, now)
        blobs = self._orphan_blobs(now, orphan_blob_age)
        if dry_run:
            return GcReport(tuple(items), tuple(blobs), tuple(skipped), dry_run=True)
        for item in items:
            stores[item.store].delete(filters.revision(item.doc_key, item.seq))
            with self._store.write():
                self._archive(item.doc_key, item.seq, item.store, self._tick(), actor)
        for rev_id in blobs:
            self._blobs.delete(rev_id)
        with self._store.write():
            self._append(
                self._tick(),
                actor,
                "gc.run",
                None,
                None,
                {
                    "keep_last": keep_last,
                    "keep_days": keep_days,
                    "items": len(items),
                    "units": sum(item.units for item in items),
                    "blobs": len(blobs),
                },
            )
        return GcReport(tuple(items), tuple(blobs), tuple(skipped), dry_run=False)

    # -- links and the review queue (M6, ADR 0007) ---------------------------------------------

    def link(self, link_id: str) -> Link:
        """A link by id (``ValueError`` if there is none)."""
        with self._store.read():
            found = self._store.get_link(link_id)
        if found is None:
            raise ValueError(f"no link {link_id!r}")
        return found

    def links(self, namespace: str, doc_id: str) -> list[Link]:
        """Every link that touches a document, oldest first."""
        document = self._live_document(namespace, doc_id)
        with self._store.read():
            return self._store.list_links(doc_key=document.doc_key)

    def pending_links(self, namespace: str | None = None) -> list[Link]:
        """The review queue: pending links, oldest first, with their evidence.

        Only links whose newer document has a released revision are listed. Nothing here waits
        for a reviewer: a pending link that nobody decides stays pending, and both documents stay
        in force; citations disclose the pair (:meth:`disclose`).
        """
        ns = _clean_namespace(namespace) if namespace is not None else None
        with self._store.read():
            links = self._store.list_links(state=LinkState.PENDING, namespace=ns)
            return [
                link
                for link in links
                if link.newer is not None
                and link.older is not None
                and any(rev.released for rev in self._store.list_revisions(link.newer_key))
            ]

    def confirm_link(
        self,
        link_id: str,
        adapters: Sequence[Adapter] = (),
        *,
        actor: str | None = None,
        wait: bool = True,
    ) -> Link:
        """A reviewer confirms a pending link: the older document's revision in force ends at the
        switch time, with reason ``superseded``, and the newer document continues it.

        Pass every store that holds units of the older document. Written to the log and kept as
        a label (:meth:`link_labels`).
        """
        stores = _optional_stores(adapters)
        actor = _clean_field("actor", actor)
        link = self.link(link_id)
        if link.state != LinkState.PENDING:
            raise ValueError(f"only a pending link can be confirmed (this one is {link.state})")
        now = self.now()
        with self._store.read():
            newer_current = any(
                rev.visible(now, now) for rev in self._store.list_revisions(link.newer_key)
            )
            older = self._store.get_document(link.older_key)
        if not newer_current or older is None or older.purged_at is not None:
            raise ValueError("both documents must be live and the newer one in force")

        def plan(
            revisions: Sequence[Revision], now: int, switch_at: int
        ) -> tuple[int, list[tuple[validity.TimeChange, validity.TimeChange]]]:
            before, after = validity.plan_withdrawal(
                revisions, switch_at, now, switch_at, reason="superseded"
            )
            return before.seq, [(before, after)]

        pending, owner = self._start_op(older, "link", stores, actor, plan, link_id=link_id)
        self._run_op(pending, stores, owner=owner, actor=actor, wait=wait)
        return self.link(link_id)

    def reject_link(
        self, link_id: str, *, actor: str | None = None, reason: str = "rejected"
    ) -> Link:
        """A reviewer rejects a pending link: the two documents stay separate and in force.

        ``reason`` is a short code. Written to the log and kept as a label.
        """
        actor = _clean_field("actor", actor)
        code = _reason_code(reason)
        with self._store.write():
            now = self._tick()
            link = self._store.get_link(link_id)
            if link is None:
                raise ValueError(f"no link {link_id!r}")
            if link.state != LinkState.PENDING:
                raise ValueError(f"only a pending link can be rejected (this one is {link.state})")
            self._refuse_while_deciding(link)
            self._store.update_link(
                link_id,
                state=LinkState.REJECTED,
                decided_at=now,
                decided_by=actor,
                origin=LinkOrigin.PERSON,
                reason=code,
            )
            self._label(link, "reject", now, actor)
            self._append(
                now,
                actor,
                "link.rejected",
                link.newer_key,
                None,
                {
                    "link_id": link_id,
                    "reason": code,
                    "state_before": link.state.value,
                    "origin": LinkOrigin.PERSON.value,
                },
            )
        return self.link(link_id)

    def undo_link(
        self,
        link_id: str,
        adapters: Sequence[Adapter] = (),
        *,
        actor: str | None = None,
        reason: str = "undone",
        wait: bool = True,
    ) -> Link:
        """Undo an automatic or confirmed link: the older document's revision is in force again
        from the switch time on, exactly as if the link had never been made, and the newer
        document stays as a document of its own (ADR 0007).

        This corrects a past validity boundary, which the frozen-past rule of ADR 0003 otherwise
        forbids: current and as-of-valid-time answers are exact after the undo; an as-of
        recorded-time answer over the time the link was in effect stays exact until the older
        revision's end changes again (the log keeps the full history). Pass every store that holds
        units of the older document. ``reason`` is a short code. If a decider made the link, the
        other pending links it had closed (:meth:`apply_decision`) are pending again.
        """
        stores = _optional_stores(adapters)
        actor = _clean_field("actor", actor)
        code = _reason_code(reason)
        link = self.link(link_id)
        if link.state not in _ACTIVE_LINKS or link.older_seq is None:
            raise ValueError(f"only an automatic or confirmed link can be undone ({link.state})")
        with self._store.read():
            before, after = self._store.link_changes(link_id)
            older = self._store.get_document(link.older_key)
        if before is None or after is None or older is None or older.purged_at is not None:
            raise ValueError("the older document was purged, or the link never took effect")
        seq = link.older_seq

        def plan(
            revisions: Sequence[Revision], now: int, switch_at: int
        ) -> tuple[int, list[tuple[validity.TimeChange, validity.TimeChange]]]:
            validity.check_settled(revisions, now)
            revision = next((rev for rev in revisions if rev.seq == seq), None)
            if revision is None or TimeChange.of(revision) != after:
                raise HistoryConflict(
                    "the older document changed after the link took effect; the link cannot be "
                    "undone automatically"
                )
            restored = TimeChange(
                seq,
                before.valid_to,
                switch_at,
                after.valid_to,
                before.valid_to_reason,
                before.retired_at,
            )
            return seq, [(after, restored)]

        pending, owner = self._start_op(
            older, "unlink", stores, actor, plan, link_id=link_id, reason=code
        )
        self._run_op(pending, stores, owner=owner, actor=actor, wait=wait, reason=code)
        return self.link(link_id)

    # -- decisions without a person (M8, ADR 0010) ----------------------------------------------

    def record_decision(
        self, decision: LinkDecision, *, actor: str | None = None
    ) -> LinkDecisionRecord:
        """Keep a decider's decision about a pending link and change nothing else.

        For a trial run that only records, and so that an unsure pair need not be judged again
        (:meth:`link_decisions`). Raises :class:`~revcite.errors.StaleDecision` when the link is
        no longer pending.
        """
        actor = _clean_field("actor", actor)
        with self._store.write():
            now = self._tick()
            link = self._undecided(decision)
            for doc_key, seq in (
                (link.newer_key, decision.basis.newer_seq),
                (link.older_key, decision.basis.older_seq),
            ):
                if self._store.get_revision(doc_key, seq) is None:
                    raise ValueError(f"the basis names revision {seq}, which does not exist")
            return self._keep_decision(decision, link, now, actor)

    def apply_decision(
        self,
        decision: LinkDecision,
        adapters: Sequence[Adapter] = (),
        *,
        actor: str | None = None,
        wait: bool = True,
    ) -> Link:
        """Act on a decider's decision about a pending link, without a person (ADR 0010).

        - ``revision``: the older document's revision in force ends at the switch time and the
          newer document continues it, through the same switch as :meth:`confirm_link`. The link
          becomes ``auto`` with origin ``model``. Other pending links to the ended document are
          closed (reason ``chain``). Pass every store that holds units of the older document.
        - ``different``: the link is closed (``rejected``, reason ``different``) and the pair is
          no longer disclosed. :meth:`reopen_link` is the way back.
        - ``unsure``: as :meth:`record_decision`. Both documents stay in force.

        The facts are checked again inside the transaction that starts the switch. A ``revision``
        answer that they forbid raises :class:`~revcite.errors.DecisionRefused` (see
        :func:`revcite.deciding.blockers`); a pair that changed since it was judged raises
        :class:`~revcite.errors.StaleDecision`. Neither changes anything. The decision is stored
        with its decider (:meth:`link_decisions`), never as a reviewer's label. ``actor`` is
        whoever runs the decider. Never call a model between the steps of a transaction: judge
        first, then call this.
        """
        stores = _optional_stores(adapters)
        actor = _clean_field("actor", actor)
        if decision.verdict == Answer.UNSURE:
            self.record_decision(decision, actor=actor)
            return self.link(decision.link_id)
        if decision.verdict == Answer.DIFFERENT:
            return self._close_as_different(decision, actor)
        with self._store.read():
            older = self._store.get_document(self._undecided(decision).older_key)
        if older is None:  # pragma: no cover - documents are never deleted
            raise RevciteError(f"the older document of link {decision.link_id} is missing")

        def plan(
            revisions: Sequence[Revision], now: int, switch_at: int
        ) -> tuple[int, list[tuple[validity.TimeChange, validity.TimeChange]]]:
            link = self._undecided(decision)
            facts = self._facts(link, now, switch_at)
            blocked = find_blockers(facts)
            if blocked != ("not-in-force",) and facts.basis != decision.basis:
                raise StaleDecision("a document got another revision after the pair was judged")
            if blocked:
                raise DecisionRefused(
                    f"revcite does not link this pair: {', '.join(blocked)}", blockers=blocked
                )
            before, after = validity.plan_withdrawal(
                revisions, switch_at, now, switch_at, reason="superseded"
            )
            return before.seq, [(before, after)]

        pending, owner = self._start_op(
            older, "link", stores, actor, plan, link_id=decision.link_id, decision=decision
        )
        self._run_op(pending, stores, owner=owner, actor=actor, wait=wait)
        return self.link(decision.link_id)

    def _close_as_different(self, decision: LinkDecision, actor: str | None) -> Link:
        with self._store.write():
            now = self._tick()
            link = self._undecided(decision)
            if self._facts(link, now, now).basis != decision.basis:
                raise StaleDecision("a document changed after the pair was judged")
            record = self._keep_decision(decision, link, now, actor)
            self._close_link(link, now, actor, record, reason=_DIFFERENT)
            self._store.mark_decision_applied(record.decision_id)
        return self.link(decision.link_id)

    def reopen_link(self, link_id: str, *, actor: str | None = None) -> Link:
        """A person puts a pair that a decider closed as different back to pending.

        Both documents are disclosed as a possible pair again. Written to the log and kept as a
        label (``reopen``: somebody disagrees with ``different``, without saying ``revision``).
        """
        actor = _clean_field("actor", actor)
        with self._store.write():
            now = self._tick()
            link = self._store.get_link(link_id)
            if link is None:
                raise ValueError(f"no link {link_id!r}")
            if (
                link.state != LinkState.REJECTED
                or link.origin != LinkOrigin.MODEL
                or link.reason != _DIFFERENT
            ):
                raise ValueError("only a link that a decider closed as different can be reopened")
            if link.newer is None or link.older is None:
                raise ValueError("one of the documents was purged")
            self._store.reopen_link(link_id)
            self._label(link, "reopen", now, actor)
            self._append(
                now,
                actor,
                "link.reopened",
                link.newer_key,
                None,
                {"link_id": link_id, "reason": "reopened", "origin": None},
            )
        return self.link(link_id)

    def link_decisions(
        self, link_id: str | None = None, *, namespace: str | None = None
    ) -> list[LinkDecisionRecord]:
        """Decisions of deciders, oldest first: about one link, in one namespace, or all.

        Compare a record's ``decider`` and ``basis`` with today's to avoid judging a pair twice.
        """
        ns = _clean_namespace(namespace) if namespace is not None else None
        with self._store.read():
            return self._store.list_link_decisions(link_id=link_id, namespace=ns)

    def _facts_of(self, link: Link) -> LinkFacts:
        """What :mod:`revcite.deciding` needs to know about a link, read now."""
        now = self.now()
        with self._store.read():
            return self._facts(link, now, now + self._switch_delay)

    def _facts(self, link: Link, now: int, switch_at: int) -> LinkFacts:
        """Inside a transaction: the facts about a pair, from the revisions in force."""

        def in_force(doc_key: str) -> Revision | None:
            return next(
                (
                    rev
                    for rev in self._store.list_revisions(doc_key)
                    if rev.visible(now, now) and rev.visible(switch_at, switch_at)
                ),
                None,
            )

        newer, older = in_force(link.newer_key), in_force(link.older_key)
        mine = self._store.get_identities(newer.doc_key, newer.seq) if newer else {}
        theirs = self._store.get_identities(older.doc_key, older.seq) if older else {}
        numbers = (mine.get("doc_number"), theirs.get("doc_number"))
        labels = [
            normalise_revision(rev.label) if rev is not None and rev.label else None
            for rev in (newer, older)
        ]
        candidate = (link.evidence or {}).get("candidate")
        return LinkFacts(
            newer=newer,
            older=older,
            codes=_revision_relation(mine.get("rev"), theirs.get("rev")),
            labels=_revision_relation(*labels),
            numbers="absent"
            if None in numbers
            else ("agree" if numbers[0] == numbers[1] else "conflict"),
            order_known=isinstance(candidate, Mapping) and candidate.get("order") == "known",
            rival=newer is not None and self._has_rival(link, newer.seq, now),
        )

    def _has_rival(self, link: Link, newer_seq: int, now: int) -> bool:
        """Inside a transaction: the newer document continues another document, or the latest
        decision about another pending link of it says so."""
        for other in self._store.list_links(doc_key=link.newer_key):
            if other.newer_key != link.newer_key or other.link_id == link.link_id:
                continue
            if other.state in _ACTIVE_LINKS:
                return True
            if other.state != LinkState.PENDING:
                continue
            decisions = self._store.list_link_decisions(link_id=other.link_id)
            if not decisions or decisions[-1].decision.verdict != Answer.REVISION:
                continue
            target = next(
                (r for r in self._store.list_revisions(other.older_key) if r.visible(now, now)),
                None,
            )
            judged = decisions[-1].decision.basis
            if target is not None and judged == LinkBasis(newer_seq, target.seq):
                return True
        return False

    def _undecided(self, decision: LinkDecision) -> Link:
        """Inside a transaction: the pending link a decision is about."""
        link = self._store.get_link(decision.link_id)
        if link is None:
            raise ValueError(f"no link {decision.link_id!r}")
        if link.state != LinkState.PENDING:
            raise StaleDecision(f"the link is no longer pending (it is {link.state})")
        self._refuse_while_deciding(link)
        return link

    def _refuse_while_deciding(self, link: Link) -> None:
        """Inside a transaction: refuse while a decider's link is on its way to the stores. The
        link still says ``pending`` then, and finishing it would overrule whatever came between."""
        pending = self._store.get_pending_op(link.older_key)
        if pending is not None and pending.link_id == link.link_id and pending.decision_id:
            raise ReplaceInProgress(
                "a decision about this link is being applied; run recover() if it was interrupted"
            )

    def _keep_decision(
        self, decision: LinkDecision, link: Link, now: int, actor: str | None
    ) -> LinkDecisionRecord:
        """Inside a write: store a decision and log it."""
        record = LinkDecisionRecord(secrets.token_hex(12), decision, now, actor, applied=False)
        self._store.insert_link_decision(record)
        self._append(
            now,
            actor,
            "link.decided",
            link.newer_key,
            None,
            {"decision_id": record.decision_id, **decision.to_dict()},
        )
        return record

    def _close_link(
        self,
        link: Link,
        now: int,
        actor: str | None,
        record: LinkDecisionRecord,
        *,
        reason: str,
        cause: str | None = None,
    ) -> None:
        """Inside a write: a decision closes a pending link. ``cause`` is the link that made
        this one pointless."""
        decider = record.decision.decider
        self._store.update_link(
            link.link_id,
            state=LinkState.REJECTED,
            origin=LinkOrigin.MODEL,
            decided_at=now,
            decided_by=decider,
            reason=reason,
        )
        self._append(
            now,
            actor,
            "link.closed",
            link.newer_key,
            None,
            {
                "link_id": link.link_id,
                "reason": reason,
                "origin": LinkOrigin.MODEL.value,
                "decider": decider,
                "decision_id": record.decision_id,
                "cause": cause,
            },
        )

    def link_labels(self, namespace: str | None = None) -> list[LinkLabel]:
        """Reviewers' decisions (confirm, reject, undo, reopen) with content-free features, for
        recalibrating the detector. Decisions of a decider are not labels
        (:meth:`link_decisions`)."""
        ns = _clean_namespace(namespace) if namespace is not None else None
        with self._store.read():
            return self._store.list_link_labels(ns)

    def export_link_labels(
        self, fmt: Literal["csv", "json"] = "csv", *, namespace: str | None = None
    ) -> str:
        """The labels as a table: one row per decision, one column per feature."""
        labels = self.link_labels(namespace)
        features = sorted({name for label in labels for name in label.features})
        rows = [
            {
                "link_id": label.link_id,
                "namespace": label.namespace,
                "decision": label.decision,
                "decided_at": iso(label.decided_at),
                "actor": label.actor,
                "detector": label.detector,
                **{name: label.features.get(name) for name in features},
            }
            for label in labels
        ]
        if fmt == "json":
            return json.dumps(rows, indent=2, sort_keys=True) + "\n"
        if fmt != "csv":
            raise ValueError(f"unknown format: {fmt!r}")
        buffer = io.StringIO()
        writer = csv.DictWriter(
            buffer,
            fieldnames=[
                "link_id",
                "namespace",
                "decision",
                "decided_at",
                "actor",
                "detector",
                *features,
            ],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)
        return buffer.getvalue()

    def disclose(self, citations: Iterable[Citation]) -> Disclosure:
        """Mark the citations whose document has a pending link (ADR 0007).

        While a link is pending both documents stay in force, so an answer may mix two versions.
        The result names, for each such citation, the other document and its revision in force;
        :meth:`~revcite.citations.Disclosure.text` builds a sentence the host can show. Links made
        without a person are listed apart (``Disclosure.automatic``): the host decides whether an
        answer mentions them.
        """
        now = self.now()
        marks: list[CitationMark] = []
        automatic: list[tuple[Citation, tuple[LinkedPair, ...]]] = []
        with self._store.read():
            cache: dict[str, tuple[Document, Revision] | None] = {}
            for citation in citations:
                document = self._store.get_document(citation.doc_key) if citation.doc_key else None
                if document is None:
                    try:
                        document = self._store.find_document(
                            _clean_namespace(citation.namespace), _clean_doc_id(citation.doc_id)
                        )
                    except ValueError:
                        document = None
                if document is None or document.purged_at is not None:
                    continue
                pairs: list[PendingPair] = []
                for link in self._store.list_links(
                    state=LinkState.PENDING, doc_key=document.doc_key
                ):
                    other_key = (
                        link.older_key if link.newer_key == document.doc_key else link.newer_key
                    )
                    other = self._current_of(other_key, now, cache)
                    if other is None:
                        continue
                    other_doc, other_rev = other
                    pairs.append(
                        PendingPair(
                            link_id=link.link_id,
                            other=DocRef(
                                other_doc.namespace,
                                other_doc.doc_id or "",
                                other_rev.seq,
                                other_rev.label,
                            ),
                            other_is_newer=link.newer_key == other_key,
                            since=link.created_at,
                        )
                    )
                if pairs:
                    marks.append(CitationMark(citation, tuple(pairs)))
                linked = self._automatic_pairs(document.doc_key, now, cache)
                if linked:
                    automatic.append((citation, linked))
        return Disclosure(tuple(marks), tuple(automatic))

    def _automatic_pairs(
        self, doc_key: str, now: int, cache: dict[str, tuple[Document, Revision] | None]
    ) -> tuple[LinkedPair, ...]:
        """Inside a read: the links of a document that were made without a person."""
        pairs: list[LinkedPair] = []
        for link in self._store.list_links(state=LinkState.AUTO, doc_key=doc_key):
            if link.older_seq is None or link.newer is None or link.older is None:
                continue
            newer_is_other = link.older_key == doc_key
            if newer_is_other:
                current = self._current_of(link.newer_key, now, cache)
                other = current[1] if current is not None else None
            else:
                other = self._store.get_revision(link.older_key, link.older_seq)
            if other is None:
                continue
            name = link.newer if newer_is_other else link.older
            pairs.append(
                LinkedPair(
                    link_id=link.link_id,
                    other=DocRef(link.namespace, name, other.seq, other.label),
                    other_is_newer=newer_is_other,
                    decided_by=link.decided_by,
                    since=link.decided_at if link.decided_at is not None else link.created_at,
                )
            )
        return tuple(pairs)

    def _decide_link(self, pending: PendingOp, now: int, reason: str | None) -> None:
        """Inside a write: a confirmed or undone link reached every store.

        The decision belongs to whoever started the operation, also when ``recover()``
        finishes it after a crash.
        """
        link_id = pending.link_id or ""
        actor = pending.actor
        link = self._store.get_link(link_id)
        if link is None:  # pragma: no cover - links are never deleted
            return
        if pending.op == "link" and pending.decision_id is not None:
            self._finish_decision(pending, link, now)
            return
        if pending.op == "link":
            self._store.update_link(
                link_id,
                state=LinkState.CONFIRMED,
                decided_at=now,
                decided_by=actor,
                origin=LinkOrigin.PERSON,
                older_seq=pending.target,
                before=pending.before[0],
                after=pending.after[0],
            )
            self._label(link, "confirm", now, actor)
            self._append(
                now,
                actor,
                "link.confirmed",
                link.newer_key,
                None,
                {
                    "link_id": link_id,
                    "older_seq": pending.target,
                    "origin": LinkOrigin.PERSON.value,
                },
            )
            return
        if reason is None:
            reason = next(
                (
                    str(event.body.get("reason") or "undone")
                    for event in reversed(list(self._store.iter_events(doc_key=pending.doc_key)))
                    if event.type == "rev.unlinked" and event.body.get("link_id") == link_id
                ),
                "undone",
            )
        self._store.update_link(
            link_id,
            state=LinkState.REJECTED,
            decided_at=now,
            decided_by=actor,
            origin=LinkOrigin.PERSON,
            reason=reason,
        )
        self._label(link, "undo", now, actor)
        self._append(
            now,
            actor,
            "link.undone",
            link.newer_key,
            None,
            {
                "link_id": link_id,
                "reason": reason,
                "state_before": link.state.value,
                "origin": LinkOrigin.PERSON.value,
            },
        )
        # The older document is in force again, so the links this one had made pointless count.
        for other in self._store.list_links(state=LinkState.REJECTED, doc_key=link.older_key):
            if (
                other.older_key == link.older_key
                and other.origin == LinkOrigin.MODEL
                and other.reason == _CHAIN
                and other.newer is not None
            ):
                self._store.reopen_link(other.link_id)
                self._append(
                    now,
                    actor,
                    "link.reopened",
                    other.newer_key,
                    None,
                    {
                        "link_id": other.link_id,
                        "reason": "cause-undone",
                        "origin": None,
                        "cause": link_id,
                    },
                )

    def _finish_decision(self, pending: PendingOp, link: Link, now: int) -> None:
        """Inside a write: a decider's link reached every store. No label: nobody reviewed it."""
        record = self._store.get_link_decision(pending.decision_id or "")
        if record is None:  # pragma: no cover - a purge waits for the operation
            raise RevciteError(f"the decision behind link {link.link_id} is missing")
        self._store.update_link(
            link.link_id,
            state=LinkState.AUTO,
            origin=LinkOrigin.MODEL,
            decided_at=now,
            decided_by=record.decision.decider,
            older_seq=pending.target,
            before=pending.before[0],
            after=pending.after[0],
        )
        self._store.mark_decision_applied(record.decision_id)
        self._append(
            now,
            pending.actor,
            "link.auto",
            link.newer_key,
            None,
            {
                "link_id": link.link_id,
                "older_seq": pending.target,
                "origin": LinkOrigin.MODEL.value,
                "decider": record.decision.decider,
                "decision_id": record.decision_id,
            },
        )
        for other in self._store.list_links(state=LinkState.PENDING, doc_key=link.older_key):
            if other.older_key == link.older_key and other.link_id != link.link_id:
                self._close_link(
                    other, now, pending.actor, record, reason=_CHAIN, cause=link.link_id
                )

    def _label(self, link: Link, decision: str, now: int, actor: str | None) -> None:
        """Inside a write: keep a reviewer's decision as a content-free label."""
        evidence = dict(link.evidence or {})
        has_candidate = isinstance(evidence.get("candidate"), Mapping)
        features = link_features(link) if has_candidate else {}
        features["created_state"] = evidence.get("created_state")
        features["state_before"] = link.state.value
        features["signature_version"] = evidence.get("signature_version")
        self._store.insert_link_label(
            LinkLabel(
                link_id=link.link_id,
                namespace=link.namespace,
                decision=decision,
                decided_at=now,
                actor=actor,
                detector=link.detector,
                features=features,
            )
        )

    def pending_operations(self) -> list[PendingOp]:
        """Withdrawals, cancellations and purges not yet applied to every store."""
        with self._store.read():
            return self._store.list_pending_ops()

    def _live_document(self, namespace: str, doc_id: str) -> Document:
        with self._store.read():
            document = self._store.find_document(_clean_namespace(namespace), _clean_doc_id(doc_id))
        if document is None:
            raise ValueError(f"unknown document {namespace}/{doc_id}")
        return document

    def _revision(self, doc_key: str, seq: int) -> Revision:
        with self._store.read():
            revision = self._store.get_revision(doc_key, seq)
        if revision is None:  # pragma: no cover - revisions are never deleted
            raise RevciteError(f"revision {seq} disappeared")
        return revision

    def _revision_number(self, doc_key: str, which: str | int) -> int:
        with self._store.read():
            revisions = self._store.list_revisions(doc_key)
        by_number = isinstance(which, int) and not isinstance(which, bool)
        for rev in revisions:
            if by_number and rev.seq == which:
                return rev.seq
            if not by_number and rev.label == which and rev.state != State.ABORTED:
                return rev.seq
        raise ValueError(f"no revision {which!r} in this document")

    def _claim(self, doc_key: str, now: int, actor: str | None) -> None:
        """Inside a write transaction: make sure nothing else is changing the document."""
        for status in ("planned", "undoing"):
            if any(
                doc_key in (plan.doc_key, plan.pred_doc_key)
                for plan in self._store.list_switches(status)
            ):
                raise ReplaceInProgress("a switch of this document is pending; run recover() first")
        self._take_lease_over(doc_key, now, actor)

    def _stores_holding(self, doc_key: str, seqs: Iterable[int]) -> set[str]:
        """Inside a transaction: the stores that still hold units of these revisions."""
        wanted = set(seqs)
        return {
            row.backend
            for row in self._store.list_backend_units(doc_key)
            if row.seq in wanted and row.removed_at is None and row.unit_count > 0
        }

    def _start_op(
        self,
        document: Document,
        op: str,
        stores: Mapping[str, Adapter],
        actor: str | None,
        plan: Callable[
            [Sequence[Revision], int, int],
            tuple[int, list[tuple[validity.TimeChange, validity.TimeChange]]],
        ],
        *,
        link_id: str | None = None,
        reason: str | None = None,
        decision: LinkDecision | None = None,
    ) -> tuple[PendingOp, str]:
        """Record a withdrawal, cancellation or link change in the registry, effective at T,
        before any store. ``decision`` is stored in the same transaction."""
        owner = secrets.token_hex(8)
        with self._store.write():
            now = self._tick()
            self._claim(document.doc_key, now, actor)
            switch_at = now + self._switch_delay
            target, changes = plan(self._store.list_revisions(document.doc_key), now, switch_at)
            needed = self._stores_holding(document.doc_key, [after.seq for _, after in changes])
            missing = sorted(needed - set(stores))
            if missing:
                raise ValueError(f"pass the stores that hold units of this document: {missing}")
            record = (
                self._keep_decision(decision, self._undecided(decision), now, actor)
                if decision is not None
                else None
            )
            pending = PendingOp(
                doc_key=document.doc_key,
                op=op,
                status="applying",
                target=target,
                sync_at=switch_at,
                adapters=tuple(sorted(needed)),
                before=tuple(before for before, _ in changes),
                after=tuple(after for _, after in changes),
                created_at=now,
                link_id=link_id,
                actor=actor,
                decision_id=None if record is None else record.decision_id,
            )
            for change in pending.after:
                self._store.set_time_fields(document.doc_key, change)
            self._store.put_pending_op(pending)
            self._store.put_lease(
                Lease(document.doc_key, owner, target, switch_at + self._lease_ms)
            )
            self._append(
                now,
                actor,
                _OP_EVENTS[op],
                document.doc_key,
                target,
                {
                    "seq": target,
                    "switch_at": switch_at,
                    "changes": [change.to_dict() for change in pending.after],
                    "link_id": link_id,
                    "reason": reason,
                },
            )
        return pending, owner

    def _run_op(
        self,
        pending: PendingOp,
        stores: Mapping[str, Adapter],
        *,
        owner: str,
        actor: str | None,
        wait: bool,
        reason: str | None = None,
    ) -> None:
        """Write the stores; on failure undo everything, so nothing changes."""
        try:
            self._apply_op(pending, stores)
        except Exception as exc:
            try:
                with self._store.write():
                    self._store.set_pending_op_status(pending.doc_key, "undoing")
                self._apply_op(pending, stores, undo=True)
            except Exception as undo_exc:
                raise SwitchIncomplete(
                    f"the {pending.op} of revision {pending.target} failed ({exc}) and could not "
                    f"be undone ({undo_exc}); run recover()"
                ) from exc
            self._undo_op(pending, actor=actor, reason=f"a store failed: {exc}")
            raise SwitchAborted(
                f"a store failed during the {pending.op} of revision {pending.target}: {exc}; "
                "it was undone and nothing changed"
            ) from exc
        self._hook(f"{pending.op}:applied")
        self._finish_op(pending, owner=owner, actor=actor, reason=reason)
        if wait:
            self._clock.sleep_until(pending.sync_at)

    def _apply_op(
        self, pending: PendingOp, stores: Mapping[str, Adapter], *, undo: bool = False
    ) -> None:
        """Write the operation's values (or, undoing, the previous ones in reverse order)."""
        changes = tuple(reversed(pending.before)) if undo else pending.after
        step = f"undo-{pending.op}" if undo else pending.op
        for change in changes:
            revision = self._revision(pending.doc_key, change.seq)
            start, end = validity.current_window(
                revision.recorded_at,
                change.retired_at,
                revision.valid_from,
                change.valid_to,
                change.valid_to_recorded_at,
                change.valid_to_prev,
            )
            fields: dict[str, str | int] = {
                VAL_TO: change.valid_to,
                VAL_TO_REC: change.valid_to_recorded_at,
                VAL_TO_PREV: change.valid_to_prev,
                REC_TO: change.retired_at,
                CUR_FROM: start,
                CUR_TO: end,
            }
            for name in pending.adapters:
                stores[name].set_fields(filters.revision(pending.doc_key, change.seq), fields)
                self._hook(f"{step}:{change.seq}:{name}")

    def _undo_op(self, pending: PendingOp, *, actor: str | None, reason: str) -> None:
        """Restore the registry after an undone operation."""
        with self._store.write():
            now = self._tick()
            for change in reversed(pending.before):
                self._store.set_time_fields(pending.doc_key, change)
            self._store.delete_pending_op(pending.doc_key)
            lease = self._store.get_lease(pending.doc_key)
            if lease is not None and lease.seq == pending.target:
                self._store.delete_lease(pending.doc_key)
            self._append(
                now,
                actor,
                "op.undone",
                pending.doc_key,
                pending.target,
                {
                    "seq": pending.target,
                    "op": pending.op,
                    "reason": reason,
                    "changes": [change.to_dict() for change in reversed(pending.before)],
                },
            )

    def _finish_op(
        self,
        pending: PendingOp,
        *,
        owner: str | None,
        actor: str | None,
        reason: str | None = None,
    ) -> None:
        """Forget a finished operation; keep the lease until T so nobody writes before it.

        A confirmed or undone link changes state here, once every store holds the new values.
        """
        with self._store.write():
            now = self._tick()
            self._store.delete_pending_op(pending.doc_key)
            if pending.link_id is not None and pending.op in ("link", "unlink"):
                self._decide_link(pending, now, reason)
            if now >= pending.sync_at:
                self._append(
                    now,
                    actor,
                    "op.late",
                    pending.doc_key,
                    pending.target,
                    {
                        "seq": pending.target,
                        "op": pending.op,
                        "sync_at": pending.sync_at,
                        "late_by": now - pending.sync_at,
                    },
                )
            lease = self._store.get_lease(pending.doc_key)
            if lease is not None and lease.seq == pending.target and owner in (None, lease.owner):
                if self._clock.now_ms() >= pending.sync_at:
                    self._store.delete_lease(pending.doc_key)
                else:
                    self._store.put_lease(
                        Lease(pending.doc_key, lease.owner, lease.seq, pending.sync_at)
                    )

    def _sharing_group(self, document: Document) -> list[Document]:
        """The document, then every live document that shares an original file with it."""
        group: dict[str, Document] = {document.doc_key: document}
        queue = [document.doc_key]
        with self._store.read():
            while queue:
                doc_key = queue.pop()
                for rev in self._store.list_revisions(doc_key):
                    if rev.rev_id is None:
                        continue
                    for other, _ in self._store.blob_references(rev.rev_id):
                        if other in group:
                            continue
                        found = self._store.get_document(other)
                        if found is not None and found.purged_at is None:
                            group[other] = found
                            queue.append(other)
        others = sorted(
            (doc for key, doc in group.items() if key != document.doc_key),
            key=lambda doc: (doc.namespace, doc.doc_id or ""),
        )
        return [document, *others]

    def _shared_files(
        self, group: Sequence[Document], *, only: str | None = None
    ) -> tuple[str, ...]:
        """Content ids held by more than one document of the group (or by ``only`` and another)."""
        holders: dict[str, set[str]] = {}
        with self._store.read():
            for doc in group:
                for rev in self._store.list_revisions(doc.doc_key):
                    if rev.rev_id is not None and rev.state != State.ABORTED:
                        holders.setdefault(rev.rev_id, set()).add(doc.doc_key)
        return tuple(
            sorted(
                rev_id
                for rev_id, keys in holders.items()
                if len(keys) > 1 and (only is None or only in keys)
            )
        )

    def _purge_one(
        self, document: Document, stores: Mapping[str, Adapter], code: str, actor: str | None
    ) -> PurgeReport:
        doc_key = document.doc_key
        with self._store.write():
            now = self._tick()
            self._claim(doc_key, now, actor)
            revisions = self._store.list_revisions(doc_key)
            writing = [rev.seq for rev in revisions if rev.state == State.WRITING]
            if writing:
                raise ReplaceInProgress(
                    f"revision {writing[0]} is being written; abort it or run recover() first"
                )
            needed = self._stores_holding(doc_key, [rev.seq for rev in revisions])
            missing = sorted(needed - set(stores))
            if missing:
                raise ValueError(f"pass the stores that hold units of this document: {missing}")
            unit_ids: dict[str, list[str]] = {}
            for rev in revisions:
                for _, _, backend, unit_id, _, _ in self._store.list_units(doc_key, rev.seq):
                    unit_ids.setdefault(backend, []).append(unit_id)
            touched = self._store.list_links(doc_key=doc_key)
            still: list[tuple[str, str]] = []
            for link in touched:
                if link.state == LinkState.PENDING:
                    self._refuse_while_deciding(link)
                    self._store.update_link(
                        link.link_id,
                        state=LinkState.REJECTED,
                        origin=None,
                        decided_at=now,
                        reason="purged",
                    )
                    self._append(
                        now,
                        actor,
                        "link.rejected",
                        doc_key,
                        None,
                        {
                            "link_id": link.link_id,
                            "reason": "purged",
                            "state_before": "pending",
                            "origin": None,
                        },
                    )
                elif link.state in _ACTIVE_LINKS and link.newer_key == doc_key:
                    older = self._store.get_document(link.older_key)
                    if older is not None and older.purged_at is None and older.doc_id:
                        still.append((older.namespace, older.doc_id))
            pending = PendingOp(
                doc_key,
                "purge",
                "applying",
                0,
                now,
                tuple(sorted(needed)),
                (),
                (),
                now,
                actor=actor,
            )
            self._store.put_pending_op(pending)
            self._store.put_lease(Lease(doc_key, secrets.token_hex(8), 0, now + self._lease_ms))
            self._append(now, actor, "doc.purge_started", doc_key, None, {"reason": code})
        units = self._purge_stores(pending, stores)
        blobs = self._purge_blobs(doc_key)
        self._finish_purge(pending, code, actor, units=units, blobs=blobs, revisions=len(revisions))
        return PurgeReport(
            namespace=document.namespace,
            doc_id=document.doc_id or "",
            doc_key=doc_key,
            revisions=len(revisions),
            units=units,
            unit_ids={name: tuple(sorted(ids)) for name, ids in sorted(unit_ids.items())},
            blobs_deleted=blobs,
            links=tuple(link.link_id for link in touched),
            still_superseded=tuple(still),
        )

    def _purge_stores(self, pending: PendingOp, stores: Mapping[str, Adapter]) -> dict[str, int]:
        """Delete every unit of the document, in every store given, and check none is left."""
        where = filters.document(pending.doc_key)
        counts: dict[str, int] = {}
        for name in sorted(set(pending.adapters) | set(stores)):
            adapter = stores[name]
            counts[name] = adapter.count(where)
            adapter.delete(where)
            left = adapter.count(where)
            if left:
                raise RevciteError(f"store {name!r} still holds {left} units of the document")
            self._hook(f"purge:{name}")
        return counts

    def _purge_blobs(self, doc_key: str) -> int:
        """Delete the document's original files that no other live document refers to."""
        with self._store.read():
            rev_ids = {
                rev.rev_id
                for rev in self._store.list_revisions(doc_key)
                if rev.rev_id is not None and rev.blob_present
            }
            shared = {
                rev_id
                for rev_id in rev_ids
                if any(other != doc_key for other, _ in self._store.blob_references(rev_id))
            }
        return sum(self._blobs.delete(rev_id) for rev_id in sorted(rev_ids - shared))

    def _finish_purge(
        self,
        pending: PendingOp,
        code: str,
        actor: str | None,
        *,
        units: Mapping[str, int],
        blobs: int,
        revisions: int,
        recovered: bool = False,
    ) -> None:
        with self._store.write():
            now = self._tick()
            self._store.purge_document(pending.doc_key, now)
            self._store.delete_pending_op(pending.doc_key)
            self._append(
                now,
                actor,
                "doc.purged",
                pending.doc_key,
                None,
                {
                    "reason": code,
                    "revisions": revisions,
                    "units": dict(units),
                    "blobs": blobs,
                    "retired_at": now,
                    "recovered": recovered,
                },
            )

    def _delete_orphans(self, stores: Mapping[str, Adapter]) -> list[tuple[str, str, int]]:
        """Delete invisible units that belong to no revision being written."""
        orphans: list[tuple[str, str, int]] = []
        for adapter in stores.values():
            seen = {
                (str(point[DOC]), int(str(point[SEQ])))
                for point in adapter.scan(Eq(STATE, "writing"), [DOC, SEQ])
                if point.get(DOC) is not None and point.get(SEQ) is not None
            }
            for doc_key, seq in sorted(seen):
                with self._store.read():
                    owner = self._store.get_revision(doc_key, seq)
                if owner is not None and owner.state == State.WRITING:
                    continue
                adapter.delete(filters.writing(doc_key, seq))
                orphans.append((adapter.name, doc_key, seq))
        return orphans

    def _recover_operations(
        self, stores: Mapping[str, Adapter], actor: str | None, skipped: list[str]
    ) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        """Finish pending withdrawals, cancellations and purges, or finish their undo."""
        operations: list[tuple[str, str]] = []
        undone: list[tuple[str, str]] = []
        for pending in self.pending_operations():
            missing = sorted(set(pending.adapters) - set(stores))
            if missing:
                skipped.append(f"{pending.op} of {pending.doc_key} needs {missing}")
                continue
            try:
                if pending.status == "undoing":
                    self._apply_op(pending, stores, undo=True)
                    self._undo_op(pending, actor=actor, reason="undo finished by recover()")
                    undone.append((pending.doc_key, pending.op))
                    continue
                if pending.op == "purge":
                    self._recover_purge(pending, stores, actor)
                else:
                    self._apply_op(pending, stores)
                    self._finish_op(pending, owner=None, actor=actor)
            except Exception as exc:  # reported, and retried by the next run
                skipped.append(f"{pending.op} of {pending.doc_key} failed: {exc}")
                continue
            operations.append((pending.doc_key, pending.op))
        return operations, undone

    def _recover_purge(
        self, pending: PendingOp, stores: Mapping[str, Adapter], actor: str | None
    ) -> None:
        with self._store.read():
            revisions = len(self._store.list_revisions(pending.doc_key))
            started = [
                event
                for event in self._store.iter_events()
                if event.doc_key == pending.doc_key and event.type == "doc.purge_started"
            ]
        code = str(started[-1].body.get("reason", "unknown")) if started else "unknown"
        units = self._purge_stores(pending, stores)
        blobs = self._purge_blobs(pending.doc_key)
        self._finish_purge(
            pending, code, actor, units=units, blobs=blobs, revisions=revisions, recovered=True
        )

    def _gc_items(
        self,
        stores: Mapping[str, Adapter],
        keep_last: int | None,
        keep_days: float | None,
        now: int,
    ) -> tuple[list[GcItem], list[str]]:
        """The units that retention removes now, and the stores that were not passed in."""
        keep_all = keep_last is None and keep_days is None
        items: list[GcItem] = []
        skipped: set[str] = set()
        with self._store.read():
            documents = [doc for doc in self._store.all_documents() if doc.purged_at is None]
            busy = {
                plan.doc_key
                for status in ("planned", "undoing")
                for plan in self._store.list_switches(status)
            }
            busy |= {op.doc_key for op in self._store.list_pending_ops()}
            rows = self._store.list_backend_units()
            revisions = {doc.doc_key: self._store.list_revisions(doc.doc_key) for doc in documents}
            leases = {doc.doc_key: self._store.get_lease(doc.doc_key) for doc in documents}
        by_revision: dict[tuple[str, int], list[BackendUnits]] = {}
        for row in rows:
            if row.removed_at is None and row.unit_count > 0:
                by_revision.setdefault((row.doc_key, row.seq), []).append(row)
        for doc in sorted(documents, key=lambda item: (item.namespace, item.doc_id or "")):
            lease = leases[doc.doc_key]
            if doc.doc_key in busy or (lease is not None and lease.expires_at > now):
                continue
            revs = revisions[doc.doc_key]
            took_effect = sorted(
                (
                    rev
                    for rev in revs
                    if rev.released and rev.recorded_at <= now and rev.valid_from <= now
                ),
                key=lambda rev: rev.valid_from,
                reverse=True,
            )
            latest = {rev.seq for rev in took_effect[: keep_last or 0]}
            for rev in revs:
                status = rev.status(now)
                if status not in (Status.SUPERSEDED, Status.WITHDRAWN, Status.CANCELLED):
                    continue
                ended = (
                    rev.retired_at
                    if status == Status.CANCELLED
                    else validity.end_as_known(rev, now)
                )
                kept = (
                    keep_all
                    or rev.seq in latest
                    or (keep_days is not None and ended > now - int(keep_days * _DAY_MS))
                )
                for row in sorted(
                    by_revision.get((doc.doc_key, rev.seq), []), key=lambda r: r.backend
                ):
                    by_store = row.retention == "delete_on_supersede"
                    if kept and not by_store:
                        continue
                    if row.backend not in stores:
                        skipped.add(row.backend)
                        continue
                    items.append(
                        GcItem(
                            namespace=doc.namespace,
                            doc_id=doc.doc_id,
                            doc_key=doc.doc_key,
                            seq=rev.seq,
                            label=rev.label,
                            store=row.backend,
                            units=row.unit_count,
                            reason="store-retention" if by_store else "policy",
                        )
                    )
        return items, sorted(skipped)

    def _orphan_blobs(self, now: int, min_age: timedelta) -> list[str]:
        """Original files that no revision refers to, once nothing is being written."""
        with self._store.read():
            if self._store.any_live_lease(now):
                return []
            referenced = self._store.referenced_blobs()
        limit = min_age.total_seconds()
        return [
            rev_id
            for rev_id in self._blobs.ids()
            if rev_id not in referenced and self._blobs.age_seconds(rev_id) >= limit
        ]

    # -- the change layer (M4) --------------------------------------------------------------

    def diff(
        self,
        namespace: str,
        doc_id: str,
        old: str | int,
        new: str | int,
        *,
        store: str | None = None,
        text: TextSource | None = None,
        summarize: Callable[[Diff], str | None] | None = None,
    ) -> Diff:
        """What changed between two revisions of a document, unit by unit and page by page.

        ``old`` and ``new`` are labels or revision numbers. Units are matched by their content
        hashes (give ``unit_hash`` to ``unit_payload()``), so renumbered chunks are recognised.
        ``store`` picks the store's units when the revisions were indexed in several.
        ``text(seq, locator)`` may return a unit's text: changed units then carry a word-level
        diff. ``summarize(diff)`` may return a summary, for example from the host's language
        model; revcite keeps nothing of it.
        """
        document = self._live_document(namespace, doc_id)
        old_seq = self._revision_number(document.doc_key, old)
        new_seq = self._revision_number(document.doc_key, new)
        with self._store.read():
            old_rows = self._store.list_units(document.doc_key, old_seq)
            new_rows = self._store.list_units(document.doc_key, new_seq)
        old_rev = self._revision(document.doc_key, old_seq)
        new_rev = self._revision(document.doc_key, new_seq)
        if store is None:
            common = sorted({row[2] for row in old_rows} & {row[2] for row in new_rows})
            if not common:
                raise ValueError(
                    "the two revisions have no unit records in a common store (registry-only "
                    "or adopted revisions cannot be compared unit by unit)"
                )
            if len(common) > 1:
                raise ValueError(
                    f"the revisions were indexed in several stores; pass store= one of {common}"
                )
            store = common[0]

        def refs(rows: Sequence[tuple[str, int, str, str, str, str | None]]) -> list[UnitRef]:
            return [
                UnitRef(row[3], Locator.from_dict(json.loads(row[4])), row[5])
                for row in rows
                if row[2] == store
            ]

        units, pages = diff_units(
            refs(old_rows), refs(new_rows), old_seq=old_seq, new_seq=new_seq, text=text
        )
        result = Diff(
            namespace=document.namespace,
            doc_id=document.doc_id or doc_id,
            old_seq=old_seq,
            new_seq=new_seq,
            old_label=old_rev.label,
            new_label=new_rev.label,
            store=store,
            units=units,
            pages=pages,
        )
        return with_summary(result, summarize)

    # -- the document register (M4) ---------------------------------------------------------

    def register_export(
        self, fmt: Literal["csv", "json", "prov-json"] = "csv", *, namespace: str | None = None
    ) -> str:
        """The document register as CSV, JSON or W3C PROV-JSON.

        One row (or entity) per revision of every live document, in one namespace or all:
        identity, label, status now, dates, content id, approval and index state. Purged
        documents, revisions being written and aborted revisions are left out. The JSON form
        also carries the registry id and the head of the log, so an export can be tied to a
        verified log.
        """
        if fmt not in ("csv", "json", "prov-json"):
            raise ValueError(f"unknown format {fmt!r}: use csv, json or prov-json")
        wanted = _clean_namespace(namespace) if namespace is not None else None
        now = self.now()
        with self._store.read():
            documents = sorted(
                (
                    doc
                    for doc in self._store.all_documents()
                    if doc.purged_at is None and wanted in (None, doc.namespace)
                ),
                key=lambda doc: (doc.namespace, doc.doc_id or ""),
            )
            entries = [(doc, self._store.list_revisions(doc.doc_key)) for doc in documents]
            head = self._store.last_event()
        if fmt == "prov-json":
            return to_prov_json(self.registry_id, entries, now)
        rows = register_rows(entries, now)
        if fmt == "csv":
            return to_csv(rows)
        meta = {
            "registry_id": self.registry_id,
            "exported_at": iso(now),
            "log_head": head.hash if head is not None else None,
            "namespace": wanted,
        }
        return to_json(meta, rows)

    # -- retrieval and citations (M3) ---------------------------------------------------------

    def filter(
        self,
        *,
        as_of: datetime | None = None,
        time: Literal["valid", "recorded"] = "valid",
        revision: tuple[str, str, str | int] | None = None,
        namespace: str | None = None,
        documents: Sequence[tuple[str, str]] | None = None,
        fast: bool = False,
    ) -> RevisionFilter:
        """A filter for retrieval (ADR 0003). AND it with your own conditions.

        - ``filter()``: what is in force now.
        - ``filter(as_of=t)``: what was (or will be) in force at ``t``, as revcite knows it now.
        - ``filter(as_of=t, time="recorded")``: what revcite would have answered for "current" at
          ``t``; use it to reproduce or audit a past answer.
        - ``filter(revision=(namespace, doc_id, label_or_seq))``: one revision, whatever its status,
          as long as its units are still in the store.

        ``namespace`` and ``documents`` (pairs of namespace and doc_id) narrow the result; unknown
        documents match nothing. The current time is fixed when the filter is made.

        ``fast=True`` (current mode only) uses the two-field filter of ADR 0008 (proposed): the
        same units for "in force now", with two conditions instead of seven. Units written before M6
        lack its fields.
        """
        if time not in ("valid", "recorded"):
            raise ValueError(f"unknown time axis: {time!r}")
        recorded: int | None = None
        valid: int | None = None
        base: Expr
        mode: Literal["current", "valid", "recorded", "revision"]
        if revision is not None:
            if as_of is not None:
                raise ValueError("revision and as_of cannot be combined")
            doc_key, seq = self._find_revision(*revision)
            base = filters.all_of(Eq(DOC, doc_key), Eq(SEQ, seq), Eq(STATE, "ready"))
            mode = "revision"
        else:
            now = self.now()
            if fast and as_of is not None:
                raise ValueError(
                    "fast=True answers 'in force now' only; as_of needs the full filter"
                )
            if as_of is None:
                recorded = valid = now
                mode = "current"
            elif time == "valid":
                recorded, valid, mode = now, to_ms(as_of), "valid"
            else:
                recorded = valid = to_ms(as_of)
                mode = "recorded"
            base = (
                filters.in_force_now(now)
                if fast and mode == "current"
                else filters.visible(recorded, valid)
            )
        if fast and revision is not None:
            raise ValueError("fast=True answers 'in force now' only")
        parts: list[Expr] = [base]
        if namespace is not None:
            parts.append(filters.namespace(_clean_namespace(namespace)))
        if documents is not None:
            keys: list[str] = []
            with self._store.read():
                for ns, doc_id in documents:
                    found = self._store.find_document(_clean_namespace(ns), _clean_doc_id(doc_id))
                    if found is not None:
                        keys.append(found.doc_key)
            parts.append(filters.documents(keys))
        expr = parts[0] if len(parts) == 1 else filters.all_of(*parts)
        return RevisionFilter(expr=expr, mode=mode, recorded_time=recorded, valid_time=valid)

    def pin(
        self,
        hit: Mapping[str, object],
        *,
        point_id: str | None = None,
        locator: Locator | None = None,
    ) -> Citation:
        """Pin a search hit as a citation: exactly which revision, and where (ADR 0001).

        ``hit`` is the point's payload, which carries revcite's fields. With ``point_id`` revcite
        finds the unit's locator itself; or pass ``locator`` (for example for adopted documents,
        whose units revcite never saw). Raises ``ValueError`` if the hit's revision is unknown,
        was never released, or its content id does not match the registry.
        """
        doc_key, seq = hit.get(DOC), hit.get(SEQ)
        if not isinstance(doc_key, str) or not isinstance(seq, int) or isinstance(seq, bool):
            raise ValueError("the hit carries no revcite revision (rc_doc and rc_seq)")
        now = self.now()
        with self._store.read():
            document = self._store.get_document(doc_key)
            revision = self._store.get_revision(doc_key, seq)
            row = self._store.find_unit(doc_key, seq, point_id) if point_id else None
        if document is None or document.doc_id is None or revision is None:
            raise ValueError("the hit's revision is not in this registry")
        if revision.state != State.READY:
            raise ValueError("the hit's revision was never released")
        hit_rev = hit.get(REV)
        if isinstance(hit_rev, str) and revision.rev_id is not None and hit_rev != revision.rev_id:
            raise ValueError("the hit's content id does not match the registry's revision")
        if locator is None and row is not None:
            locator = Locator.from_dict(json.loads(row[4]))
        hit_unit = hit.get(UNIT)
        unit_hash = hit_unit if isinstance(hit_unit, str) else (row[5] if row else None)
        return Citation(
            namespace=document.namespace,
            doc_id=document.doc_id,
            seq=seq,
            rev_id=revision.rev_id,
            label=revision.label,
            locator=locator,
            unit_hash=unit_hash,
            recorded_at=now,
            doc_key=doc_key,
        )

    def check(self, citation: Citation) -> CitationCheck:
        """Check a stored citation now: fresh, superseded (by what), withdrawn, ... (ADR 0003)."""
        now = self.now()
        unknown = CitationStatus.UNKNOWN
        try:
            ns, doc_id = _clean_namespace(citation.namespace), _clean_doc_id(citation.doc_id)
        except ValueError as exc:
            return CitationCheck(citation, unknown, now, reason=str(exc))
        with self._store.read():
            document = self._store.find_document(ns, doc_id)
            gone = (
                self._store.get_document(citation.doc_key)
                if document is None and citation.doc_key
                else None
            )
            revisions = self._store.list_revisions(document.doc_key) if document else []
            cited = next((rev for rev in revisions if rev.seq == citation.seq), None)
            current = next((rev for rev in revisions if rev.visible(now, now)), None)
            holder = document
            if document is not None and current is None:
                head = self._family_head(document, now)
                if head.doc_key != document.doc_key:
                    holder = head
                    current = next(
                        (
                            rev
                            for rev in self._store.list_revisions(head.doc_key)
                            if rev.visible(now, now)
                        ),
                        None,
                    )
            present = (
                self._store.unit_hash_present(holder.doc_key, current.seq, citation.unit_hash)
                if holder is not None and current is not None and citation.unit_hash
                else None
            )
        if gone is not None and gone.purged_at is not None and gone.namespace == ns:
            return CitationCheck(
                citation, CitationStatus.PURGED, now, reason="the document was purged"
            )
        if document is None:
            return CitationCheck(citation, unknown, now, reason="no such document")
        if cited is None:
            return CitationCheck(citation, unknown, now, reason="no such revision")
        if citation.rev_id is not None and cited.rev_id not in (None, citation.rev_id):
            return CitationCheck(
                citation, unknown, now, reason="the content id differs from the registry's"
            )
        status = _CITATION_STATUS.get(cited.status(now))
        if status is None:
            return CitationCheck(citation, unknown, now, reason="the revision was never released")
        if status is CitationStatus.SUPERSEDED and current is None:
            # Nothing is in force: if the document was withdrawn, say so (ADR 0003).
            ended = [rev for rev in revisions if rev.status(now) in _TOOK_EFFECT]
            if ended and ended[-1].valid_to_reason == "withdrawn":
                status = CitationStatus.WITHDRAWN
        return CitationCheck(
            citation=citation,
            status=status,
            checked_at=now,
            current_seq=current.seq if current else None,
            current_label=current.label if current else None,
            text_still_present=present,
            was_current_when_cited=cited.visible(citation.recorded_at, citation.recorded_at),
            current_doc_id=(
                holder.doc_id
                if holder is not None
                and document is not None
                and holder.doc_key != document.doc_key
                else None
            ),
        )

    def check_all(self, citations: Iterable[Citation]) -> list[CitationCheck]:
        """:meth:`check` for several citations."""
        return [self.check(citation) for citation in citations]

    def _find_revision(self, namespace: str, doc_id: str, which: str | int) -> tuple[str, int]:
        """The document key and number of a ready revision, by label or number."""
        with self._store.read():
            document = self._store.find_document(_clean_namespace(namespace), _clean_doc_id(doc_id))
            revisions = self._store.list_revisions(document.doc_key) if document else []
        if document is None:
            raise ValueError(f"unknown document {namespace}/{doc_id}")
        by_number = isinstance(which, int) and not isinstance(which, bool)
        for rev in revisions:
            if rev.state == State.READY and (rev.seq == which if by_number else rev.label == which):
                return document.doc_key, rev.seq
        raise ValueError(f"no ready revision {which!r} of {namespace}/{doc_id}")

    # -- queries ------------------------------------------------------------------------------

    def document(self, namespace: str, doc_id: str) -> Document | None:
        """The live document with this id, if any."""
        with self._store.read():
            return self._store.find_document(_clean_namespace(namespace), _clean_doc_id(doc_id))

    def revisions(self, namespace: str, doc_id: str) -> list[Revision]:
        """A document's revisions, by revision number. Empty if the document is unknown."""
        with self._store.read():
            document = self._store.find_document(_clean_namespace(namespace), _clean_doc_id(doc_id))
            return [] if document is None else self._store.list_revisions(document.doc_key)

    def resolve(
        self,
        namespace: str,
        doc_id: str,
        *,
        at: datetime | None = None,
        time: TimeMode = "current",
    ) -> Revision | None:
        """The revision that the retrieval filters would show for this document (ADR 0003).

        ``time="current"``: in force now. ``time="valid"``: in force at ``at``, as known now.
        ``time="recorded"``: what revcite would have answered for "current" at ``at``.
        """
        now = self.now()
        if time == "current":
            if at is not None:
                raise ValueError("'at' is not used with time='current'")
            r = v = now
        elif time in ("valid", "recorded"):
            if at is None:
                raise ValueError(f"time={time!r} needs 'at'")
            v = to_ms(at)
            r = now if time == "valid" else v
        else:
            raise ValueError(f"unknown time mode: {time!r}")
        found = [rev for rev in self.revisions(namespace, doc_id) if rev.visible(r, v)]
        if len(found) > 1:  # pragma: no cover - invariant I2; tests check it never happens
            raise RevciteError("invariant broken: more than one visible revision")
        return found[0] if found else None

    def status(self, revision: Revision) -> Status:
        """The revision's status now (see :meth:`now`)."""
        now = self.now()
        with self._store.read():
            document = self._store.get_document(revision.doc_key)
        purged = document is not None and document.purged_at is not None
        return revision.status(now, purged=purged)

    def now(self) -> int:
        """The registry's current time: the clock, but never earlier than the last event.

        Recorded times are strictly increasing, so a write that arrives within the same
        millisecond as the previous event is dated one millisecond later. Reads use this method
        so that a revision released a moment ago is already visible (read-your-writes).
        """
        clock_now = self._clock.now_ms()
        with self._store.read():
            last = self._store.last_event()
        return clock_now if last is None else max(clock_now, last.at)

    # -- audit log ----------------------------------------------------------------------------

    def log(
        self,
        *,
        after: int = 0,
        limit: int | None = None,
        namespace: str | None = None,
        doc_id: str | None = None,
    ) -> list[Event]:
        """Events in order, optionally after an event number or for one document."""
        if (namespace is None) != (doc_id is None):
            raise ValueError("pass both namespace and doc_id, or neither")
        with self._store.read():
            doc_key: str | None = None
            if namespace is not None and doc_id is not None:
                document = self._store.find_document(
                    _clean_namespace(namespace), _clean_doc_id(doc_id)
                )
                if document is None:
                    return []
                doc_key = document.doc_key
            return list(self._store.iter_events(after=after, limit=limit, doc_key=doc_key))

    def head(self) -> str | None:
        """Hash of the newest event. Keep a copy elsewhere: it is what makes edits detectable."""
        with self._store.read():
            last = self._store.last_event()
        return None if last is None else last.hash

    def verify_log(self, *, expected_head: str | None = None, deep: bool = True) -> VerifyReport:
        """Check the hash chain; with ``deep``, also check the documents, revisions and links
        against the events.

        ``expected_head`` is a head hash kept elsewhere; without it, removing the newest events
        cannot be detected.
        """
        with self._store.read():
            events = list(self._store.iter_events())
            report = verify_chain(events, self._genesis, expected_head)
            if not report.ok or not deep:
                return report
            problems = self._replay(events)
        if problems:
            return VerifyReport(
                ok=False, events=report.events, head=report.head, problems=tuple(problems)
            )
        return report

    def _replay(self, events: Sequence[Event]) -> list[str]:
        """Rebuild the expected tables from the events and compare them with the stored ones."""
        links = LinkReplay()
        expected_docs, expected_revs, problems = _expected_state(events, links)
        salts = self._check_documents(expected_docs, problems)
        self._check_revisions(expected_revs, salts, problems)
        stored = [
            (link, *self._store.link_changes(link.link_id)) for link in self._store.list_links()
        ]
        namespaces = {doc_key: body.get("namespace") for doc_key, body in expected_docs.items()}
        problems += link_problems(links.links, stored, namespaces)
        problems += decision_problems(links.decisions, self._store.list_link_decisions())
        return problems

    def _check_documents(
        self, expected_docs: Mapping[str, Mapping[str, object]], problems: list[str]
    ) -> dict[str, bytes | None]:
        """Compare the documents table with the log. Return each document's salt."""
        documents = {doc.doc_key: doc for doc in self._store.all_documents()}
        salts: dict[str, bytes | None] = {}
        for doc_key, document in documents.items():
            live = document.purged_at is None
            salt = self._store.get_salt(doc_key) if live else None
            salts[doc_key] = salt
            expected = expected_docs.get(doc_key)
            if expected is None:
                problems.append(f"document {doc_key}: no creation event in the log")
            elif live and salt is None:
                problems.append(f"document {doc_key}: salt is missing")
            elif live and salt is not None:
                if expected.get("namespace") != document.namespace:
                    problems.append(f"document {doc_key}: namespace does not match the log")
                problems.extend(
                    f"document {doc_key}: {name} does not match the log"
                    for name, value in (
                        ("doc_id", document.doc_id),
                        ("title", document.title),
                        ("doc_number", document.doc_number),
                    )
                    if expected.get(name) != _digest(salt, value)
                )
        problems.extend(
            f"document {doc_key}: in the log but missing from the table"
            for doc_key in sorted(expected_docs.keys() - documents.keys())
        )
        return salts

    def _check_revisions(
        self,
        expected_revs: Mapping[tuple[str, int], Mapping[str, object]],
        salts: Mapping[str, bytes | None],
        problems: list[str],
    ) -> None:
        """Compare the revisions table with the log."""
        revisions = {(rev.doc_key, rev.seq): rev for rev in self._store.all_revisions()}
        for key, revision in sorted(revisions.items()):
            where = f"document {key[0]} revision {key[1]}"
            expected = expected_revs.get(key)
            if expected is None:
                problems.append(f"{where}: no registration event in the log")
                continue
            if revision.state.value != expected.get("state", "ready"):
                problems.append(f"{where}: state does not match the log")
            plain: dict[str, object] = {
                "size": revision.size,
                "mime": revision.mime,
                "valid_from": revision.valid_from,
                "valid_to": revision.valid_to,
                "valid_to_recorded_at": revision.valid_to_recorded_at,
                "valid_to_prev": revision.valid_to_prev,
                "valid_to_reason": revision.valid_to_reason,
                "recorded_at": revision.recorded_at,
                "retired_at": revision.retired_at,
                "supersedes": revision.supersedes,
                "created_by": revision.created_by,
                "approved_by": revision.approved_by,
                "approved_at": revision.approved_at,
            }
            problems.extend(
                f"{where}: {name} does not match the log"
                for name, value in plain.items()
                if expected.get(name) != value
            )
            salt = salts.get(revision.doc_key)
            if salt is not None:
                problems.extend(
                    f"{where}: {name} does not match the log"
                    for name, text in (
                        ("rev_id", revision.rev_id),
                        ("label", revision.label),
                        ("source_uri", revision.source_uri),
                        ("change_note", revision.change_note),
                    )
                    if expected.get(name) != _digest(salt, text)
                )
        problems.extend(
            f"document {key[0]} revision {key[1]}: in the log but missing from the table"
            for key in sorted(expected_revs.keys() - revisions.keys())
        )

    # -- internals ----------------------------------------------------------------------------

    def _tick(self) -> int:
        """Recorded time for a write: strictly after the last event, refusing big clock lags."""
        now = self._clock.now_ms()
        last = self._store.last_event()
        if last is None:
            return now
        if now < last.at - CLOCK_TOLERANCE_MS:
            raise ClockError(
                f"the clock is {last.at - now} ms behind the last recorded event; fix the clock"
            )
        return max(now, last.at + 1)

    def _salt(self, doc_key: str) -> bytes:
        salt = self._store.get_salt(doc_key)
        if salt is None:  # pragma: no cover - only purged documents lack a salt (M4)
            raise RevciteError(f"document {doc_key} has no salt")
        return salt

    def _append(
        self,
        at: int,
        actor: str | None,
        type_: str,
        doc_key: str | None,
        rev_seq: int | None,
        body: Mapping[str, object],
    ) -> Event:
        return _append_event(self._store, self._genesis, at, actor, type_, doc_key, rev_seq, body)


def _initialise(store: RegistryStore, clock: Clock, actor: str | None) -> str:
    """Create the registry's identity and genesis event, or check an existing registry."""
    with store.write():
        registry_id = store.get_meta("registry_id")
        if registry_id is not None:
            if store.get_meta("minhash") != neardup.VERSION:
                raise SchemaError("the registry uses a different near-duplicate algorithm")
            return registry_id
        registry_id = secrets.token_hex(16)
        now = clock.now_ms()
        settings = {
            "registry_id": registry_id,
            "created_at": str(now),
            "hash": "sha256",
            "minhash": neardup.VERSION,
        }
        for key, value in settings.items():
            store.set_meta(key, value)
        _append_event(
            store,
            genesis_hash(registry_id),
            now,
            actor,
            "registry.created",
            None,
            None,
            {
                "registry_id": registry_id,
                "schema": SCHEMA_VERSION,
                "hash": "sha256",
                "minhash": neardup.VERSION,
            },
        )
    return registry_id


def _append_event(
    store: RegistryStore,
    genesis: str,
    at: int,
    actor: str | None,
    type_: str,
    doc_key: str | None,
    rev_seq: int | None,
    body: Mapping[str, object],
) -> Event:
    last = store.last_event()
    seq = 1 if last is None else last.seq + 1
    prev_hash = genesis if last is None else last.hash
    digest = event_hash(
        prev_hash,
        seq=seq,
        at=at,
        actor=actor,
        type_=type_,
        doc_key=doc_key,
        rev_seq=rev_seq,
        body=body,
    )
    event = Event(
        seq=seq,
        at=at,
        actor=actor,
        type=type_,
        doc_key=doc_key,
        rev_seq=rev_seq,
        body=dict(body),
        prev_hash=prev_hash,
        hash=digest,
    )
    store.insert_event(event)
    return event


def _expected_state(
    events: Sequence[Event], links: LinkReplay
) -> tuple[dict[str, Mapping[str, object]], dict[tuple[str, int], dict[str, object]], list[str]]:
    """Fold the events into the documents, revisions and links they imply."""
    problems: list[str] = []
    docs: dict[str, Mapping[str, object]] = {}
    revs: dict[tuple[str, int], dict[str, object]] = {}
    for event in events:
        if event.doc_key is None:
            continue
        links.feed(event, revs)
        if event.type == "doc.created":
            docs[event.doc_key] = event.body
            continue
        if event.type == "doc.purged":
            _replay_purge(event, revs)
            continue
        seq = event.body.get("seq")
        if event.type not in _REVISION_EVENTS:
            continue
        if not isinstance(seq, int):
            problems.append(f"event {event.seq}: no revision number")
            continue
        key = (event.doc_key, seq)
        if event.type in ("rev.registered", "rev.begin"):
            entry: dict[str, object] = {name: event.body.get(name) for name in _REVISION_FIELDS}
            entry["valid_to_prev"] = END
            entry["retired_at"] = END
            entry["state"] = "ready"
            if event.type == "rev.begin":
                entry.update(_WRITING_FIELDS)
            revs[key] = entry
        else:
            target = revs.get(key)
            if target is None:
                problems.append(f"event {event.seq}: refers to an unknown revision")
                continue
            if event.type == "rev.switch_planned":
                target["approved_by"] = event.body.get("approved_by")
                target["approved_at"] = event.body.get("approved_at")
            elif event.type == "rev.released":
                for name in _RELEASE_FIELDS:
                    target[name] = event.body.get(name)
                target["valid_to_prev"] = END
                target["state"] = "ready"
            elif event.type == "rev.aborted":
                target["state"] = "aborted"
        _replay_ended(event, revs, problems)
        _replay_changes(event, revs, problems)
    return docs, revs, problems


def _replay_ended(
    event: Event, revs: Mapping[tuple[str, int], dict[str, object]], problems: list[str]
) -> None:
    """A release ends its predecessor, which an automatic link puts in another document."""
    ended = event.body.get("ended")
    if not isinstance(ended, Mapping):
        return
    ended_seq = ended.get("seq")
    ended_doc = ended.get("doc_key") or event.doc_key
    ended_rev = revs.get((str(ended_doc), ended_seq)) if isinstance(ended_seq, int) else None
    if ended_rev is None:
        problems.append(f"event {event.seq}: ends an unknown revision")
        return
    for name in ("valid_to", "valid_to_recorded_at", "valid_to_prev", "valid_to_reason"):
        ended_rev[name] = ended.get(name)


def _replay_purge(event: Event, revs: Mapping[tuple[str, int], dict[str, object]]) -> None:
    """A purge retires every revision of the document that was not retired yet."""
    retired = event.body.get("retired_at")
    for (doc_key, _), rev_entry in revs.items():
        stored = rev_entry.get("retired_at")
        if (
            doc_key == event.doc_key
            and isinstance(retired, int)
            and isinstance(stored, int)
            and stored > retired
        ):
            rev_entry["retired_at"] = retired


def _replay_changes(
    event: Event, revs: Mapping[tuple[str, int], dict[str, object]], problems: list[str]
) -> None:
    """Withdrawals, cancellations and undone operations carry the new field values."""
    changes = event.body.get("changes")
    if not isinstance(changes, list) or event.doc_key is None:
        return
    for change in changes:
        changed_seq = change.get("seq") if isinstance(change, Mapping) else None
        changed = revs.get((event.doc_key, changed_seq)) if isinstance(changed_seq, int) else None
        if changed is None or not isinstance(change, Mapping):
            problems.append(f"event {event.seq}: changes an unknown revision")
            continue
        for name in _CHANGE_FIELDS:
            changed[name] = change.get(name)


def _optional_stores(adapters: Sequence[Adapter]) -> dict[str, Adapter]:
    """Index stores by name; an empty list is fine (registry-only documents)."""
    return _check_adapters(adapters) if adapters else {}


def _reason_code(reason: str) -> str:
    """A purge reason must be a short code, never free text (it is kept in the log)."""
    if not _REASON_CODE.fullmatch(reason):
        raise ValueError(
            "reason must be a short code such as 'erasure-request' (lowercase letters, digits "
            "and hyphens, at most 40 characters), not free text"
        )
    return reason


def _no_hook(step: str) -> None:
    """Default hook: do nothing."""


def _check_adapters(adapters: Sequence[Adapter]) -> dict[str, Adapter]:
    """Index stores by name; names must be non-empty and unique."""
    if not adapters:
        raise ValueError("at least one store (adapter) is needed")
    stores: dict[str, Adapter] = {}
    for adapter in adapters:
        if not adapter.name or adapter.name in stores:
            raise ValueError(f"store names must be non-empty and unique: {adapter.name!r}")
        stores[adapter.name] = adapter
    return stores


def _check_fresh(plan: Plan, document: Document | None, reference: Revision | None) -> None:
    """Refuse a plan made before the document changed."""
    if (
        (document.doc_key if document else None) != plan.doc_key
        or (reference.seq if reference else None) != plan.current_seq
        or (document.next_seq if document else 1) != plan.next_seq
    ):
        raise StalePlan("the document changed after the plan was made; plan again")


def _reference(revisions: Sequence[Revision], now: int) -> Revision | None:
    """The revision a new file is compared with: the current one, else the latest released."""
    released = [rev for rev in revisions if rev.released]
    for rev in released:
        if rev.visible(now, now):
            return rev
    if not released:
        return None
    return max(released, key=lambda rev: (rev.recorded_at, rev.seq))


def _warnings(
    decision: Decision,
    similarity: float | None,
    reference: Revision | None,
    links: Sequence[LinkProposal] = (),
    conflicts: Sequence[str] = (),
    verdict: Verdict | None = None,
) -> tuple[str, ...]:
    out: list[str] = []
    if decision == Decision.DUPLICATE_OF:
        out.append(
            "the same bytes or the same text are already registered; pass confirm=True to "
            "register them again"
        )
    auto = next((link for link in links if link.state == LinkState.AUTO), None)
    if auto is not None:
        out.append(
            f"continues {auto.target.namespace}/{auto.target.doc_id} (automatic link, rule "
            f"{auto.rule}); its revision {auto.target.seq} ends where this one begins. "
            "undo_link() reverses it"
        )
    elif decision == Decision.UNSURE:
        names = ", ".join(f"{link.target.namespace}/{link.target.doc_id}" for link in links)
        reasons = ", ".join(verdict.reasons) if verdict is not None else ""
        out.append(
            f"probably related to {names} ({reasons}): registered as its own document with a "
            "pending link; both stay in force until a reviewer confirms or rejects the link"
        )
    if (
        decision == Decision.NEW_REVISION
        and auto is None
        and similarity is not None
        and reference is not None
        and similarity < SIMILARITY_WARNING
    ):
        out.append(
            f"the text is very different from revision {reference.seq} (similarity "
            f"{similarity}); check that the document id is right"
        )
    out.extend(conflicts)
    return tuple(out)


def _plan_evidence(
    cfg: DetectorConfig,
    print_: neardup.Fingerprint | None,
    layers: tuple[str, ...],
    verdict: Verdict | None,
    vectors: Sequence[Sequence[float]] | None,
    probe: OverlapProbe | None,
    idents: Mapping[str, str],
    source_id: str | None,
    auto_link: bool,
) -> Evidence:
    return Evidence(
        detector=cfg.version,
        signature_version=print_.version if print_ is not None else None,
        layers=layers,
        rule=verdict.rule if verdict is not None else None,
        reasons=verdict.reasons if verdict is not None else (),
        candidates=verdict.evidence if verdict is not None else (),
        thresholds=cfg.thresholds(),
        incoming={
            "shingles": print_.shingles if print_ is not None else None,
            "chunks": len(vectors) if vectors is not None else None,
            "sampled": min(len(vectors), cfg.sample) if vectors is not None else None,
            "probe_model": probe.model if probe is not None else None,
            "identifiers": dict(idents),
            "source_id": source_id is not None,
            "auto_link": auto_link,
        },
    )


def _read(source: BlobSource, text: str | None) -> tuple[str, int, neardup.Fingerprint | None]:
    """Content id and size of a file, and the fingerprint of its text."""
    rev_id, size = _hash_source(source)
    return rev_id, size, neardup.fingerprint(text) if text else None


def _label_hint(doc_id: str, source: BlobSource) -> LabelInfo | None:
    """What the document id, or else the file name, says about the revision."""
    hint = parse_label(doc_id)
    if not hint.found and isinstance(source, str | os.PathLike):
        hint = parse_label(Path(source).name)
    return hint if hint.found else None


def _log_evidence(plan: Plan) -> dict[str, object] | None:
    """The plan's evidence in the content-free form kept in the audit log (ADR 0005)."""
    if plan.evidence is None:
        return None
    return {"outcome": plan.outcome.value, **plan.evidence.to_dict(content=False)}


def _proposals(verdict: Verdict) -> tuple[LinkProposal, ...]:
    def match(candidate: Candidate) -> Match:
        score = (
            candidate.vector_score if candidate.vector_score is not None else candidate.text_score
        )
        return Match(
            candidate.namespace,
            candidate.doc_id,
            candidate.seq,
            candidate.label,
            None if score is None else round(score, 4),
        )

    if verdict.decision == "new_revision" and verdict.best is not None:
        best = verdict.best
        return (LinkProposal(LinkState.AUTO, match(best), verdict.rule, best.doc_key),)
    if verdict.decision == "unsure":
        return tuple(
            LinkProposal(LinkState.PENDING, match(candidate), None, candidate.doc_key)
            for candidate in verdict.pending
        )
    return ()


def _identity_conflicts(
    mine: Mapping[str, str], source_id: str | None, theirs: Mapping[str, str]
) -> list[str]:
    """Warnings when a new revision of a known id carries other identities than the current one."""
    out: list[str] = []
    if source_id is not None and theirs.get("source_id") not in (None, source_id):
        out.append("the source id differs from the current revision's; check the document id")
    number = mine.get("doc_number")
    if number is not None and theirs.get("doc_number") not in (None, number):
        out.append("the document number differs from the current revision's")
    if compare_revisions(mine.get("rev"), theirs.get("rev")) == -1:
        out.append("the revision code is older than the current revision's")
    return out


def _revision_relation(new: str | None, old: str | None) -> str:
    if new is None or old is None:
        return "absent"
    order = compare_revisions(new, old)
    if order is None:
        return "incomparable"
    return {1: "newer", 0: "same", -1: "older"}[order]


def _sample(vectors: Sequence[Sequence[float]], size: int) -> list[Sequence[float]]:
    """At most ``size`` vectors, spread evenly over the document (first and last included)."""
    count = len(vectors)
    if count <= size:
        return list(vectors)
    if size == 1:
        return [vectors[0]]
    indexes = sorted({round(i * (count - 1) / (size - 1)) for i in range(size)})
    return [vectors[i] for i in indexes]


def _coverage(
    found: Sequence[Sequence[Neighbour]], cutoff: float
) -> dict[str, tuple[set[int], set[str]]]:
    """Per document: which sampled vectors had a neighbour at or above ``cutoff``, and which of
    the document's units were matched."""
    out: dict[str, tuple[set[int], set[str]]] = {}
    for index, neighbours in enumerate(found):
        for doc_key, point_id, score in neighbours:
            if score < cutoff:
                continue
            matched, units = out.setdefault(doc_key, (set(), set()))
            matched.add(index)
            units.add(point_id)
    return out


@dataclasses.dataclass(frozen=True, slots=True)
class _Prepared:
    """What plan_batch computes once per file."""

    rev_id: str
    size: int
    print_: neardup.Fingerprint | None
    doc_id: str
    number: str | None
    rev: str | None
    source_id: str | None
    time: int | None


@dataclasses.dataclass(frozen=True, slots=True)
class _Step:
    position: int
    group: int
    basis: str
    unordered: tuple[int, ...]


def _prepare(file: BatchFile) -> _Prepared:
    if not isinstance(file.source, bytes | str | os.PathLike):
        raise ValueError("plan_batch needs bytes or a path for every file (it reads them twice)")
    rev_id, size = _hash_source(file.source)
    idents = normalise_identifiers(file.identifiers)
    return _Prepared(
        rev_id=rev_id,
        size=size,
        print_=neardup.fingerprint(file.text) if file.text else None,
        doc_id=_clean_doc_id(file.doc_id),
        number=idents.get("doc_number"),
        rev=idents.get("rev"),
        source_id=file.source_id,
        time=to_ms(file.modified_at) if file.modified_at is not None else None,
    )


def _batch_order(prepared: Sequence[_Prepared], cfg: DetectorConfig) -> list[_Step]:
    """Group related files, order groups and files inside them, independently of input order."""
    parent = list(range(len(prepared)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        a, b = find(i), find(j)
        if a != b:
            parent[max(a, b)] = min(a, b)

    by_key: dict[tuple[str, str], list[int]] = {}
    for index, item in enumerate(prepared):
        keys = [("rev", item.rev_id), ("id", item.doc_id)]
        if item.print_ is not None:
            keys.append(("text", item.print_.text_hash))
            if item.print_.version == neardup.VERSION:
                keys += [
                    ("band", f"{band}:{bucket}")
                    for band, bucket in neardup.buckets(item.print_.signature)
                ]
        if item.number is not None:
            keys.append(("number", item.number))
        if item.source_id is not None:
            keys.append(("source", item.source_id))
        for key in keys:
            by_key.setdefault(key, []).append(index)
    for key, members in by_key.items():
        if key[0] != "band":
            for other in members[1:]:
                union(members[0], other)
            continue
        for position, first in enumerate(members):
            for other in members[position + 1 :]:
                if find(first) != find(other) and _close_text(
                    prepared[first], prepared[other], cfg
                ):
                    union(first, other)
    groups: dict[int, list[int]] = {}
    for index in range(len(prepared)):
        groups.setdefault(find(index), []).append(index)

    def content_key(i: int) -> tuple[str, str]:
        return (prepared[i].rev_id, prepared[i].doc_id)

    ordered_groups: list[tuple[list[int], str]] = []
    for members in groups.values():
        ordered_groups.append(_order_group(members, prepared, content_key))
    ordered_groups.sort(
        key=lambda item: (
            min([t for i in item[0] if (t := prepared[i].time) is not None], default=END),
            min(content_key(i) for i in item[0]),
        )
    )
    steps: list[_Step] = []
    for group, (members, basis) in enumerate(ordered_groups):
        for rank, index in enumerate(members):
            unordered = (
                tuple(
                    other
                    for other in members[:rank]
                    if prepared[other].rev_id != prepared[index].rev_id
                )
                if basis == "unknown"
                else ()
            )
            steps.append(_Step(index, group, basis, unordered))
    return steps


def _close_text(first: _Prepared, second: _Prepared, cfg: DetectorConfig) -> bool:
    """Whether two batch files' texts are close enough to belong to one group."""
    a, b = first.print_, second.print_
    if a is None or b is None or a.version != b.version:
        return False
    jaccard = neardup.similarity(a.signature, b.signature)
    left, right = neardup.containment(jaccard, a.shingles, b.shingles)
    return min(left, right) >= cfg.text_low


def _order_group(
    members: list[int],
    prepared: Sequence[_Prepared],
    content_key: Callable[[int], tuple[str, str]],
) -> tuple[list[int], str]:
    """Order one group's files: by revision codes, else by time hints, else unknown."""
    if len(members) == 1:
        return members, "single"
    distinct: dict[str, int] = {}
    for index in sorted(members, key=content_key):
        distinct.setdefault(prepared[index].rev_id, index)
    reps = list(distinct.values())
    numbers = {prepared[i].number for i in reps}
    revs = [prepared[i].rev for i in reps]
    keys = [revision_key(rev) for rev in revs]
    shapes_ok = all(rev is not None for rev in revs) and all(
        compare_revisions(revs[0], rev) is not None for rev in revs
    )
    if len(numbers) == 1 and None not in numbers and shapes_ok and len(set(keys)) == len(keys):

        def by_code(i: int) -> tuple[object, ...]:
            return (revision_key(prepared[i].rev) or (), content_key(i))

        return sorted(members, key=by_code), "identifiers"
    times = [prepared[i].time for i in reps]
    if all(t is not None for t in times) and len(set(times)) == len(times):
        return sorted(members, key=lambda i: (prepared[i].time or 0, content_key(i))), "time"
    return (
        sorted(
            members,
            key=lambda i: (
                prepared[i].time if prepared[i].time is not None else END,
                prepared[i].size,
                content_key(i),
            ),
        ),
        "unknown",
    )


def _digest(salt: bytes, value: str | None) -> str | None:
    return None if value is None else salted_digest(salt, value)


def _create_file(path: Path, mode: int) -> None:
    """Create an empty file with exactly ``mode``, unless another process created it first."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return
    try:
        os.fchmod(fd, mode)
    finally:
        os.close(fd)


def _hash_source(source: BlobSource) -> tuple[str, int]:
    if isinstance(source, bytes):
        return content_id(source), len(source)
    if isinstance(source, str | os.PathLike):
        with Path(source).open("rb") as stream:
            return content_id_stream(stream)
    return content_id_stream(source)


def _guess_mime(source: BlobSource) -> str | None:
    if isinstance(source, str | os.PathLike):
        return mimetypes.guess_type(os.fspath(source))[0]
    return None


def _clean_namespace(value: str) -> str:
    text = unicodedata.normalize("NFC", value)
    if not text or len(text) > MAX_NAMESPACE_CHARS or "\x00" in text:
        raise ValueError(f"namespace must be 1 to {MAX_NAMESPACE_CHARS} characters, without NUL")
    return text


def _clean_doc_id(value: str) -> str:
    text = unicodedata.normalize("NFC", value)
    if not text or "\x00" in text or len(text.encode("utf-8")) > MAX_DOC_ID_BYTES:
        raise ValueError(f"doc_id must be 1 to {MAX_DOC_ID_BYTES} UTF-8 bytes, without NUL")
    return text


def _clean_field(name: str, value: str | None, limit: int = MAX_FIELD_CHARS) -> str | None:
    if value is None:
        return None
    text = unicodedata.normalize("NFC", value).strip()
    if not text:
        return None
    if len(text) > limit or "\x00" in text:
        raise ValueError(f"{name} must be at most {limit} characters, without NUL")
    return text
