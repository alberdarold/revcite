# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Registry storage: the :class:`RegistryStore` protocol and its SQLite implementation.

The registry talks to storage only through :class:`RegistryStore`, so a Postgres implementation
can follow (ADR 0001). The SQLite store uses WAL mode, foreign keys and ``synchronous=FULL``.
It is meant for one host: several processes may use the same file, but the file must be on a
local disk, not a network share.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Protocol

from revcite import neardup
from revcite._schema import SCHEMA_VERSION, STEPS
from revcite.deciding import Answer, LinkBasis, LinkDecision, LinkDecisionRecord
from revcite.errors import SchemaError
from revcite.labels import parse_label
from revcite.model import (
    BackendUnits,
    Document,
    Event,
    IndexState,
    Lease,
    Link,
    LinkLabel,
    LinkOrigin,
    LinkState,
    PendingOp,
    Revision,
    State,
    SwitchPlan,
)
from revcite.validity import TimeChange

__all__ = ["RegistryStore", "SQLiteStore"]

_FIRST_FINGERPRINT = "minhash-v1"
"""The text fingerprint of registries made before schema version 4."""


class RegistryStore(Protocol):
    """Everything the registry needs from storage."""

    def write(self) -> AbstractContextManager[None]:
        """A serialised read-write transaction (committed on success, rolled back on error)."""
        ...

    def read(self) -> AbstractContextManager[None]:
        """A read transaction with a consistent snapshot."""
        ...

    def close(self) -> None: ...
    def get_meta(self, key: str) -> str | None: ...
    def set_meta(self, key: str, value: str) -> None: ...
    def find_document(self, namespace: str, doc_id: str) -> Document | None: ...
    def get_document(self, doc_key: str) -> Document | None: ...
    def all_documents(self) -> list[Document]: ...
    def get_salt(self, doc_key: str) -> bytes | None: ...
    def insert_document(self, document: Document, salt: bytes) -> None: ...
    def allocate_seq(self, doc_key: str) -> int: ...
    def get_revision(self, doc_key: str, seq: int) -> Revision | None: ...
    def list_revisions(self, doc_key: str) -> list[Revision]: ...
    def all_revisions(self) -> list[Revision]: ...
    def revisions_with_content(
        self, rev_id: str, namespace: str | None
    ) -> list[tuple[Document, Revision]]: ...
    def insert_revision(self, revision: Revision) -> None: ...
    def set_validity_end(
        self,
        doc_key: str,
        seq: int,
        *,
        valid_to: int,
        recorded_at: int,
        previous: int,
        reason: str | None,
    ) -> None: ...
    def put_pending_op(self, op: PendingOp) -> None: ...
    def get_pending_op(self, doc_key: str) -> PendingOp | None: ...
    def list_pending_ops(self) -> list[PendingOp]: ...
    def set_pending_op_status(self, doc_key: str, status: str) -> None: ...
    def delete_pending_op(self, doc_key: str) -> None: ...
    def set_time_fields(self, doc_key: str, change: TimeChange) -> None: ...
    def purge_document(self, doc_key: str, purged_at: int) -> None: ...
    def blob_references(self, rev_id: str) -> list[tuple[str, int]]: ...
    def referenced_blobs(self) -> set[str]: ...
    def any_live_lease(self, now: int) -> bool: ...
    def insert_signature(
        self,
        doc_key: str,
        seq: int,
        namespace: str,
        signature: neardup.Signature,
        *,
        version: str = neardup.VERSION,
        shingles: int | None = None,
        text_hash: str | None = None,
    ) -> None: ...
    def get_signature(self, doc_key: str, seq: int) -> neardup.Signature | None: ...
    def get_fingerprint(self, doc_key: str, seq: int) -> neardup.Fingerprint | None: ...
    def revisions_with_text(
        self, text_hash: str, namespace: str | None
    ) -> list[tuple[Document, Revision]]: ...
    def documents_named(self, namespace: str | None, base: str) -> list[str]: ...
    def insert_identities(
        self, doc_key: str, seq: int, namespace: str, values: Mapping[str, str]
    ) -> None: ...
    def get_identities(self, doc_key: str, seq: int) -> dict[str, str]: ...
    def revisions_with_identity(
        self, namespace: str, kind: str, value: str
    ) -> list[tuple[str, int]]: ...
    def insert_link(
        self,
        link: Link,
        *,
        before: TimeChange | None = None,
        after: TimeChange | None = None,
    ) -> None: ...
    def get_link(self, link_id: str) -> Link | None: ...
    def list_links(
        self,
        *,
        state: LinkState | None = None,
        namespace: str | None = None,
        doc_key: str | None = None,
    ) -> list[Link]: ...
    def update_link(
        self,
        link_id: str,
        *,
        state: LinkState,
        origin: LinkOrigin | None,
        decided_at: int | None = None,
        decided_by: str | None = None,
        reason: str | None = None,
        older_seq: int | None = None,
        before: TimeChange | None = None,
        after: TimeChange | None = None,
    ) -> None: ...
    def link_changes(self, link_id: str) -> tuple[TimeChange | None, TimeChange | None]: ...
    def reopen_link(self, link_id: str) -> None: ...
    def insert_link_label(self, label: LinkLabel) -> None: ...
    def insert_link_decision(self, record: LinkDecisionRecord) -> None: ...
    def mark_decision_applied(self, decision_id: str) -> None: ...
    def get_link_decision(self, decision_id: str) -> LinkDecisionRecord | None: ...
    def list_link_decisions(
        self, *, link_id: str | None = None, namespace: str | None = None
    ) -> list[LinkDecisionRecord]: ...
    def list_link_labels(self, namespace: str | None = None) -> list[LinkLabel]: ...
    def candidate_revisions(
        self, namespace: str | None, buckets: Sequence[tuple[int, int]]
    ) -> list[tuple[str, int]]: ...
    def last_event(self) -> Event | None: ...
    def insert_event(self, event: Event) -> None: ...
    def iter_events(
        self, *, after: int = 0, limit: int | None = None, doc_key: str | None = None
    ) -> Iterator[Event]: ...
    def get_lease(self, doc_key: str) -> Lease | None: ...
    def put_lease(self, lease: Lease) -> None: ...
    def delete_lease(self, doc_key: str) -> None: ...
    def writing_revisions(self) -> list[Revision]: ...
    def set_revision_state(self, doc_key: str, seq: int, state: State) -> None: ...
    def set_approval(
        self, doc_key: str, seq: int, approved_by: str | None, approved_at: int | None
    ) -> None: ...
    def release_revision(
        self,
        doc_key: str,
        seq: int,
        *,
        valid_from: int,
        valid_to: int,
        valid_to_recorded_at: int,
        valid_to_reason: str | None,
        recorded_at: int,
        supersedes: int | None,
        unit_count: int,
        units_root: str | None,
        index_state: IndexState,
    ) -> None: ...
    def set_index_state(self, doc_key: str, seq: int, index_state: IndexState) -> None: ...
    def insert_switch(self, plan: SwitchPlan) -> None: ...
    def get_switch(self, doc_key: str, seq: int) -> SwitchPlan | None: ...
    def list_switches(self, status: str | None = None) -> list[SwitchPlan]: ...
    def set_switch_status(self, doc_key: str, seq: int, status: str, finished_at: int) -> None: ...
    def insert_units(self, rows: Sequence[tuple[str, int, str, str, str, str | None]]) -> None: ...
    def list_units(
        self, doc_key: str, seq: int
    ) -> list[tuple[str, int, str, str, str, str | None]]: ...
    def insert_backend_units(self, row: BackendUnits) -> None: ...
    def find_unit(
        self, doc_key: str, seq: int, unit_id: str
    ) -> tuple[str, int, str, str, str, str | None] | None: ...
    def unit_hash_present(self, doc_key: str, seq: int, unit_hash: str) -> bool | None: ...
    def list_backend_units(
        self, doc_key: str | None = None, seq: int | None = None
    ) -> list[BackendUnits]: ...
    def mark_backend_removed(self, doc_key: str, seq: int, backend: str, at: int) -> None: ...


BUSY_SECONDS = 5
"""How long to wait for another process that is writing."""


class SQLiteStore:
    """:class:`RegistryStore` on a local SQLite file. Not thread-safe: one per thread."""

    def __init__(self, path: Path) -> None:
        """Open (and create or check the schema of) the database at ``path``."""
        self._conn = sqlite3.connect(path, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._in_transaction = False
        try:
            self._conn.execute(f"PRAGMA busy_timeout = {BUSY_SECONDS * 1000}")
            self._use_wal()
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA synchronous = FULL")
            self._ensure_schema()
        except BaseException:
            self._conn.close()
            raise

    def _use_wal(self) -> None:
        """Switch to the write-ahead log, waiting while another process writes.

        SQLite does not apply ``busy_timeout`` to this switch: it can answer "locked" at once.
        """
        deadline = time.monotonic() + BUSY_SECONDS
        while True:
            try:
                self._conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY or time.monotonic() > deadline:
                    raise
                time.sleep(0.02)
            else:
                return

    def _ensure_schema(self) -> None:
        """Create the tables, or migrate an older registry, in one transaction."""
        if self._schema_version() == SCHEMA_VERSION:
            return
        with self._transaction("BEGIN IMMEDIATE"):
            # Read again under the lock: another process may have migrated the file meanwhile.
            version = self._schema_version()
            if version == SCHEMA_VERSION:
                return
            for script in STEPS[version:]:
                for statement in _statements(script):
                    self._conn.execute(statement)
            if version:
                _backfill(self._conn, version)
            self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _schema_version(self) -> int:
        version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        if not 0 <= version <= SCHEMA_VERSION:
            raise SchemaError(
                f"registry schema version {version} is not supported "
                f"(this revcite supports version {SCHEMA_VERSION})"
            )
        return version

    # -- transactions -------------------------------------------------------------------------

    @contextmanager
    def _transaction(self, begin: str) -> Iterator[None]:
        if self._in_transaction:
            raise RuntimeError("nested transactions are not supported")
        self._conn.execute(begin)
        self._in_transaction = True
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")
        finally:
            self._in_transaction = False

    def write(self) -> AbstractContextManager[None]:
        """``BEGIN IMMEDIATE``: one writer at a time across processes."""
        return self._transaction("BEGIN IMMEDIATE")

    def read(self) -> AbstractContextManager[None]:
        """``BEGIN``: a consistent snapshot for several reads (WAL mode)."""
        return self._transaction("BEGIN")

    def close(self) -> None:
        """Close the connection."""
        self._conn.close()

    # -- meta ---------------------------------------------------------------------------------

    def get_meta(self, key: str) -> str | None:
        """Read a registry setting."""
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: str) -> None:
        """Write a registry setting."""
        self._conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    # -- documents ----------------------------------------------------------------------------

    def find_document(self, namespace: str, doc_id: str) -> Document | None:
        """The live (not purged) document with this ``doc_id`` in ``namespace``."""
        row = self._conn.execute(
            "SELECT * FROM documents WHERE namespace = ? AND doc_id = ?", (namespace, doc_id)
        ).fetchone()
        return None if row is None else _document(row)

    def get_document(self, doc_key: str) -> Document | None:
        """The document with this internal key."""
        row = self._conn.execute("SELECT * FROM documents WHERE doc_key = ?", (doc_key,)).fetchone()
        return None if row is None else _document(row)

    def all_documents(self) -> list[Document]:
        """Every document, purged ones included."""
        rows = self._conn.execute("SELECT * FROM documents ORDER BY created_at, doc_key")
        return [_document(row) for row in rows]

    def get_salt(self, doc_key: str) -> bytes | None:
        """The document's salt for event digests (``None`` after purge)."""
        row = self._conn.execute(
            "SELECT salt FROM documents WHERE doc_key = ?", (doc_key,)
        ).fetchone()
        return None if row is None or row["salt"] is None else bytes(row["salt"])

    def insert_document(self, document: Document, salt: bytes) -> None:
        """Add a document."""
        self._conn.execute(
            "INSERT INTO documents (doc_key, namespace, doc_id, title, doc_number, created_at, "
            "salt, next_seq, purged_at, name_base) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                document.doc_key,
                document.namespace,
                document.doc_id,
                document.title,
                document.doc_number,
                document.created_at,
                salt,
                document.next_seq,
                document.purged_at,
                (parse_label(document.doc_id).base or None) if document.doc_id else None,
            ),
        )

    def allocate_seq(self, doc_key: str) -> int:
        """Reserve the next revision number of a document. Numbers are never reused.

        Call inside :meth:`write`; the immediate transaction serialises concurrent writers.
        (No ``RETURNING`` clause, so SQLite older than 3.35 also works.)
        """
        row = self._conn.execute(
            "SELECT next_seq FROM documents WHERE doc_key = ?", (doc_key,)
        ).fetchone()
        if row is None:
            raise KeyError(doc_key)
        seq = int(row["next_seq"])
        self._conn.execute(
            "UPDATE documents SET next_seq = ? WHERE doc_key = ?", (seq + 1, doc_key)
        )
        return seq

    # -- revisions ----------------------------------------------------------------------------

    def get_revision(self, doc_key: str, seq: int) -> Revision | None:
        """One revision."""
        row = self._conn.execute(
            "SELECT * FROM revisions WHERE doc_key = ? AND seq = ?", (doc_key, seq)
        ).fetchone()
        return None if row is None else _revision(row)

    def list_revisions(self, doc_key: str) -> list[Revision]:
        """A document's revisions, oldest number first."""
        rows = self._conn.execute(
            "SELECT * FROM revisions WHERE doc_key = ? ORDER BY seq", (doc_key,)
        )
        return [_revision(row) for row in rows]

    def all_revisions(self) -> list[Revision]:
        """Every revision."""
        rows = self._conn.execute("SELECT * FROM revisions ORDER BY doc_key, seq")
        return [_revision(row) for row in rows]

    def revisions_with_content(
        self, rev_id: str, namespace: str | None
    ) -> list[tuple[Document, Revision]]:
        """Revisions whose original file has this content identifier."""
        sql = (
            "SELECT r.doc_key AS doc_key, r.seq AS seq FROM revisions r "
            "JOIN documents d ON d.doc_key = r.doc_key "
            "WHERE r.rev_id = ? AND d.purged_at IS NULL"
        )
        params: tuple[str, ...] = (rev_id,)
        if namespace is not None:
            sql += " AND d.namespace = ?"
            params = (rev_id, namespace)
        keys = self._conn.execute(sql + " ORDER BY d.namespace, d.doc_id, r.seq", params).fetchall()
        result: list[tuple[Document, Revision]] = []
        for key in keys:
            document = self.get_document(str(key["doc_key"]))
            revision = self.get_revision(str(key["doc_key"]), int(key["seq"]))
            if document is not None and revision is not None:
                result.append((document, revision))
        return result

    def insert_revision(self, revision: Revision) -> None:
        """Add a revision."""
        self._conn.execute(
            "INSERT INTO revisions (doc_key, seq, rev_id, size, mime, label, state, valid_from, "
            "valid_to, valid_to_recorded_at, valid_to_prev, valid_to_reason, recorded_at, "
            "retired_at, supersedes, approved_by, approved_at, source_uri, created_by, "
            "created_at, change_note, unit_count, units_root, index_state, blob_present) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                revision.doc_key,
                revision.seq,
                revision.rev_id,
                revision.size,
                revision.mime,
                revision.label,
                revision.state.value,
                revision.valid_from,
                revision.valid_to,
                revision.valid_to_recorded_at,
                revision.valid_to_prev,
                revision.valid_to_reason,
                revision.recorded_at,
                revision.retired_at,
                revision.supersedes,
                revision.approved_by,
                revision.approved_at,
                revision.source_uri,
                revision.created_by,
                revision.created_at,
                revision.change_note,
                revision.unit_count,
                revision.units_root,
                revision.index_state.value,
                int(revision.blob_present),
            ),
        )

    def set_validity_end(
        self,
        doc_key: str,
        seq: int,
        *,
        valid_to: int,
        recorded_at: int,
        previous: int,
        reason: str | None,
    ) -> None:
        """End a revision's validity (keeping the previous end for exact as-of queries)."""
        cursor = self._conn.execute(
            "UPDATE revisions SET valid_to = ?, valid_to_recorded_at = ?, valid_to_prev = ?, "
            "valid_to_reason = ? WHERE doc_key = ? AND seq = ?",
            (valid_to, recorded_at, previous, reason, doc_key, seq),
        )
        if cursor.rowcount != 1:
            raise KeyError((doc_key, seq))

    # -- withdrawals, cancellations and purges (M4) ------------------------------------------

    def put_pending_op(self, op: PendingOp) -> None:
        """Record an operation that still has to reach every store."""
        self._conn.execute(
            "INSERT INTO pending_ops (doc_key, op, status, target, sync_at, adapters, before, "
            "after, created_at, link_id, actor, decision_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                op.doc_key,
                op.op,
                op.status,
                op.target,
                op.sync_at,
                json.dumps(list(op.adapters)),
                json.dumps([change.to_dict() for change in op.before]),
                json.dumps([change.to_dict() for change in op.after]),
                op.created_at,
                op.link_id,
                op.actor,
                op.decision_id,
            ),
        )

    def get_pending_op(self, doc_key: str) -> PendingOp | None:
        """The pending operation on a document, if any."""
        row = self._conn.execute(
            "SELECT * FROM pending_ops WHERE doc_key = ?", (doc_key,)
        ).fetchone()
        return None if row is None else _pending_op(row)

    def list_pending_ops(self) -> list[PendingOp]:
        """Every pending operation, oldest first."""
        rows = self._conn.execute(
            "SELECT * FROM pending_ops ORDER BY created_at, doc_key"
        ).fetchall()
        return [_pending_op(row) for row in rows]

    def set_pending_op_status(self, doc_key: str, status: str) -> None:
        """Mark a pending operation as being undone."""
        self._update_one("UPDATE pending_ops SET status = ? WHERE doc_key = ?", (status, doc_key))

    def delete_pending_op(self, doc_key: str) -> None:
        """Forget a finished operation."""
        self._conn.execute("DELETE FROM pending_ops WHERE doc_key = ?", (doc_key,))

    def set_time_fields(self, doc_key: str, change: TimeChange) -> None:
        """Set the end of validity and the retirement time of one revision."""
        self._update_one(
            "UPDATE revisions SET valid_to = ?, valid_to_recorded_at = ?, valid_to_prev = ?, "
            "valid_to_reason = ?, retired_at = ? WHERE doc_key = ? AND seq = ?",
            (
                change.valid_to,
                change.valid_to_recorded_at,
                change.valid_to_prev,
                change.valid_to_reason,
                change.retired_at,
                doc_key,
                change.seq,
            ),
        )

    def purge_document(self, doc_key: str, purged_at: int) -> None:
        """Erase a document's content-bearing metadata and unit records (ADR 0005).

        What stays is content-free: the opaque key, the namespace, revision numbers, times,
        sizes and counts, so that the hash-chained log still verifies and citations can be told
        that the document was purged.
        """
        conn = self._conn
        self._update_one(
            "UPDATE documents SET doc_id = NULL, title = NULL, doc_number = NULL, salt = NULL, "
            "name_base = NULL, purged_at = ? WHERE doc_key = ?",
            (purged_at, doc_key),
        )
        conn.execute(
            "UPDATE revisions SET rev_id = NULL, label = NULL, source_uri = NULL, "
            "change_note = NULL, units_root = NULL, blob_present = 0, "
            "retired_at = CASE WHEN retired_at > ? THEN ? ELSE retired_at END, "
            "index_state = CASE WHEN index_state = 'indexed' THEN 'removed' ELSE index_state END "
            "WHERE doc_key = ?",
            (purged_at, purged_at, doc_key),
        )
        conn.execute(
            "UPDATE backend_units SET removed_at = ? WHERE doc_key = ? AND removed_at IS NULL",
            (purged_at, doc_key),
        )
        for table in ("units", "signature_buckets", "signatures", "leases", "identities"):
            conn.execute(f"DELETE FROM {table} WHERE doc_key = ?", (doc_key,))  # noqa: S608
        touching = "SELECT link_id FROM links WHERE newer_key = ? OR older_key = ?"
        for table in ("link_labels", "link_decisions"):
            conn.execute(
                f"DELETE FROM {table} WHERE link_id IN ({touching})",  # noqa: S608
                (doc_key, doc_key),
            )
        conn.execute(
            "UPDATE links SET evidence = NULL WHERE newer_key = ? OR older_key = ?",
            (doc_key, doc_key),
        )

    def blob_references(self, rev_id: str) -> list[tuple[str, int]]:
        """Revisions of live documents that refer to an original file (aborted ones excluded)."""
        rows = self._conn.execute(
            "SELECT r.doc_key, r.seq FROM revisions r JOIN documents d ON d.doc_key = r.doc_key "
            "WHERE r.rev_id = ? AND r.state <> 'aborted' AND d.purged_at IS NULL "
            "ORDER BY r.doc_key, r.seq",
            (rev_id,),
        ).fetchall()
        return [(str(row[0]), int(row[1])) for row in rows]

    def referenced_blobs(self) -> set[str]:
        """Every original file that a revision which is not aborted refers to."""
        rows = self._conn.execute(
            "SELECT DISTINCT rev_id FROM revisions WHERE rev_id IS NOT NULL AND state <> 'aborted'"
        ).fetchall()
        return {str(row[0]) for row in rows}

    def any_live_lease(self, now: int) -> bool:
        """Whether some document is being written or changed right now."""
        row = self._conn.execute(
            "SELECT EXISTS (SELECT 1 FROM leases WHERE expires_at > ?)", (now,)
        ).fetchone()
        return bool(row[0])

    # -- near-duplicate signatures ------------------------------------------------------------

    def insert_signature(
        self,
        doc_key: str,
        seq: int,
        namespace: str,
        signature: neardup.Signature,
        *,
        version: str = neardup.VERSION,
        shingles: int | None = None,
        text_hash: str | None = None,
    ) -> None:
        """Store a text fingerprint and its lookup buckets."""
        self._conn.execute(
            "INSERT INTO signatures (doc_key, seq, namespace, signature, version, shingles, "
            "text_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (doc_key, seq, namespace, neardup.pack(signature), version, shingles, text_hash),
        )
        if version != neardup.VERSION or len(signature) != neardup.BINS:
            return
        self._conn.executemany(
            "INSERT INTO signature_buckets (namespace, band, bucket, doc_key, seq) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (namespace, band, bucket, doc_key, seq)
                for band, bucket in neardup.buckets(signature)
            ],
        )

    def get_signature(self, doc_key: str, seq: int) -> neardup.Signature | None:
        """A stored signature, if text was supplied when the revision was registered."""
        row = self._conn.execute(
            "SELECT signature FROM signatures WHERE doc_key = ? AND seq = ?", (doc_key, seq)
        ).fetchone()
        return None if row is None else neardup.unpack(bytes(row["signature"]))

    def get_fingerprint(self, doc_key: str, seq: int) -> neardup.Fingerprint | None:
        """A stored fingerprint of the current version (older signatures cannot be compared)."""
        row = self._conn.execute(
            "SELECT signature, version, shingles, text_hash FROM signatures "
            "WHERE doc_key = ? AND seq = ?",
            (doc_key, seq),
        ).fetchone()
        if row is None or row["version"] is None or row["shingles"] is None:
            return None
        return neardup.Fingerprint(
            neardup.unpack(bytes(row["signature"])),
            int(row["shingles"]),
            str(row["text_hash"] or ""),
            str(row["version"]),
        )

    def revisions_with_text(
        self, text_hash: str, namespace: str | None
    ) -> list[tuple[Document, Revision]]:
        """Revisions whose text has this hash (same words), in a namespace or anywhere."""
        sql = "SELECT doc_key, seq FROM signatures WHERE text_hash = ?"
        if namespace is not None:
            sql += " AND namespace = ?"
        sql += " ORDER BY doc_key, seq"
        params: tuple[object, ...] = (text_hash,) if namespace is None else (text_hash, namespace)
        found: list[tuple[Document, Revision]] = []
        for row in self._conn.execute(sql, params).fetchall():
            document = self.get_document(str(row["doc_key"]))
            revision = self.get_revision(str(row["doc_key"]), int(row["seq"]))
            if document is not None and revision is not None and document.purged_at is None:
                found.append((document, revision))
        return found

    def candidate_revisions(
        self, namespace: str | None, buckets: Sequence[tuple[int, int]]
    ) -> list[tuple[str, int]]:
        """Revisions that share at least one bucket (in ``namespace``, or anywhere if ``None``)."""
        if not buckets:
            return []
        values = ", ".join("(?, ?)" for _ in buckets)
        params: list[object] = [value for pair in buckets for value in pair]
        sql = "SELECT DISTINCT doc_key, seq FROM signature_buckets WHERE (band, bucket) IN "
        sql += f"(VALUES {values})"  # placeholders only
        if namespace is not None:
            sql += " AND namespace = ?"
            params.append(namespace)
        rows = self._conn.execute(sql, params).fetchall()
        return sorted((str(row["doc_key"]), int(row["seq"])) for row in rows)

    def documents_named(self, namespace: str | None, base: str) -> list[str]:
        """Live documents whose id has this normalised file-name base (``labels.parse_label``),
        in a namespace or anywhere."""
        sql = "SELECT doc_key FROM documents WHERE name_base = ? AND purged_at IS NULL"
        params: tuple[object, ...] = (base,)
        if namespace is not None:
            sql += " AND namespace = ?"
            params = (base, namespace)
        rows = self._conn.execute(sql + " ORDER BY doc_key", params).fetchall()
        return [str(row["doc_key"]) for row in rows]

    # -- identities and links (M6) ------------------------------------------------------------

    def insert_identities(
        self, doc_key: str, seq: int, namespace: str, values: Mapping[str, str]
    ) -> None:
        """Store a revision's source id and identifiers (normalised)."""
        self._conn.executemany(
            "INSERT INTO identities (doc_key, seq, namespace, kind, value) VALUES (?, ?, ?, ?, ?)",
            [(doc_key, seq, namespace, kind, value) for kind, value in sorted(values.items())],
        )

    def get_identities(self, doc_key: str, seq: int) -> dict[str, str]:
        """A revision's stored source id and identifiers."""
        rows = self._conn.execute(
            "SELECT kind, value FROM identities WHERE doc_key = ? AND seq = ?", (doc_key, seq)
        ).fetchall()
        return {str(row["kind"]): str(row["value"]) for row in rows}

    def revisions_with_identity(
        self, namespace: str, kind: str, value: str
    ) -> list[tuple[str, int]]:
        """Revisions in ``namespace`` that carry this identity."""
        rows = self._conn.execute(
            "SELECT doc_key, seq FROM identities WHERE namespace = ? AND kind = ? AND value = ? "
            "ORDER BY doc_key, seq",
            (namespace, kind, value),
        ).fetchall()
        return [(str(row["doc_key"]), int(row["seq"])) for row in rows]

    def insert_link(
        self,
        link: Link,
        *,
        before: TimeChange | None = None,
        after: TimeChange | None = None,
    ) -> None:
        """Store a new link."""
        self._conn.execute(
            "INSERT INTO links (link_id, namespace, newer_key, older_key, state, created_at, "
            "decided_at, decided_by, reason, detector, evidence, older_seq, before, after, "
            "origin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                link.link_id,
                link.namespace,
                link.newer_key,
                link.older_key,
                link.state.value,
                link.created_at,
                link.decided_at,
                link.decided_by,
                link.reason,
                link.detector,
                None if link.evidence is None else json.dumps(link.evidence, sort_keys=True),
                link.older_seq,
                None if before is None else json.dumps(before.to_dict()),
                None if after is None else json.dumps(after.to_dict()),
                None if link.origin is None else link.origin.value,
            ),
        )

    _LINK_SELECT = (
        "SELECT l.*, n.doc_id AS newer_id, o.doc_id AS older_id FROM links l "
        "JOIN documents n ON n.doc_key = l.newer_key JOIN documents o ON o.doc_key = l.older_key"
    )

    def get_link(self, link_id: str) -> Link | None:
        """A link by id."""
        row = self._conn.execute(
            f"{self._LINK_SELECT} WHERE l.link_id = ?",
            (link_id,),
        ).fetchone()
        return None if row is None else _link(row)

    def list_links(
        self,
        *,
        state: LinkState | None = None,
        namespace: str | None = None,
        doc_key: str | None = None,
    ) -> list[Link]:
        """Links, oldest first, optionally by state, namespace or document (either end)."""
        where: list[str] = []
        params: list[object] = []
        if state is not None:
            where.append("l.state = ?")
            params.append(state.value)
        if namespace is not None:
            where.append("l.namespace = ?")
            params.append(namespace)
        if doc_key is not None:
            where.append("(l.newer_key = ? OR l.older_key = ?)")
            params += [doc_key, doc_key]
        sql = self._LINK_SELECT + (" WHERE " + " AND ".join(where) if where else "")
        rows = self._conn.execute(sql + " ORDER BY l.created_at, l.link_id", params).fetchall()
        return [_link(row) for row in rows]

    def update_link(
        self,
        link_id: str,
        *,
        state: LinkState,
        origin: LinkOrigin | None,
        decided_at: int | None = None,
        decided_by: str | None = None,
        reason: str | None = None,
        older_seq: int | None = None,
        before: TimeChange | None = None,
        after: TimeChange | None = None,
    ) -> None:
        """Change a link's state and origin; the other fields are set only when given.

        ``decided_by`` goes with ``decided_at``: a new decision by nobody in particular clears
        the name of whoever decided before.
        """
        sets = ["state = ?", "origin = ?"]
        params: list[object] = [state.value, None if origin is None else origin.value]
        if decided_at is not None:
            sets += ["decided_at = ?", "decided_by = ?"]
            params += [decided_at, decided_by]
        for column, value in (
            ("reason", reason),
            ("older_seq", older_seq),
            ("before", None if before is None else json.dumps(before.to_dict())),
            ("after", None if after is None else json.dumps(after.to_dict())),
        ):
            if value is not None:
                sets.append(f"{column} = ?")
                params.append(value)
        params.append(link_id)
        self._update_one(
            f"UPDATE links SET {', '.join(sets)} WHERE link_id = ?",  # noqa: S608
            tuple(params),
        )

    def reopen_link(self, link_id: str) -> None:
        """Put a closed link back to pending, as if nobody had decided it."""
        self._update_one(
            "UPDATE links SET state = 'pending', origin = NULL, decided_at = NULL, "
            "decided_by = NULL, reason = NULL WHERE link_id = ?",
            (link_id,),
        )

    def link_changes(self, link_id: str) -> tuple[TimeChange | None, TimeChange | None]:
        """The older revision's values before and after the link took effect."""
        row = self._conn.execute(
            "SELECT before, after FROM links WHERE link_id = ?", (link_id,)
        ).fetchone()
        if row is None:
            return None, None
        before = TimeChange.from_dict(json.loads(row["before"])) if row["before"] else None
        after = TimeChange.from_dict(json.loads(row["after"])) if row["after"] else None
        return before, after

    def insert_link_label(self, label: LinkLabel) -> None:
        """Store a reviewer's decision as a label."""
        self._conn.execute(
            "INSERT INTO link_labels (link_id, namespace, decision, decided_at, actor, detector, "
            "features) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                label.link_id,
                label.namespace,
                label.decision,
                label.decided_at,
                label.actor,
                label.detector,
                json.dumps(label.features, sort_keys=True),
            ),
        )

    def list_link_labels(self, namespace: str | None = None) -> list[LinkLabel]:
        """Reviewers' labels, oldest first."""
        sql = "SELECT * FROM link_labels"
        params: tuple[object, ...] = ()
        if namespace is not None:
            sql += " WHERE namespace = ?"
            params = (namespace,)
        rows = self._conn.execute(sql + " ORDER BY decided_at, link_id", params).fetchall()
        return [
            LinkLabel(
                link_id=str(row["link_id"]),
                namespace=str(row["namespace"]),
                decision=str(row["decision"]),
                decided_at=int(row["decided_at"]),
                actor=row["actor"],
                detector=str(row["detector"]),
                features=json.loads(row["features"]),
            )
            for row in rows
        ]

    # -- decisions about links (M8) -----------------------------------------------------------

    def insert_link_decision(self, record: LinkDecisionRecord) -> None:
        """Store a decider's decision."""
        decision = record.decision
        self._conn.execute(
            "INSERT INTO link_decisions (decision_id, link_id, decided_at, verdict, decider, "
            "actor, confidence, reason, egress, newer_seq, older_seq, applied) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.decision_id,
                decision.link_id,
                record.decided_at,
                decision.verdict.value,
                decision.decider,
                record.actor,
                decision.confidence,
                decision.reason,
                int(decision.egress),
                decision.basis.newer_seq,
                decision.basis.older_seq,
                int(record.applied),
            ),
        )

    def mark_decision_applied(self, decision_id: str) -> None:
        """Record that a decision took effect."""
        self._update_one(
            "UPDATE link_decisions SET applied = 1 WHERE decision_id = ?", (decision_id,)
        )

    def get_link_decision(self, decision_id: str) -> LinkDecisionRecord | None:
        """One stored decision."""
        row = self._conn.execute(
            "SELECT * FROM link_decisions WHERE decision_id = ?", (decision_id,)
        ).fetchone()
        return None if row is None else _link_decision(row)

    def list_link_decisions(
        self, *, link_id: str | None = None, namespace: str | None = None
    ) -> list[LinkDecisionRecord]:
        """Stored decisions, oldest first, optionally about one link or in one namespace."""
        rows = self._conn.execute(
            "SELECT d.* FROM link_decisions d JOIN links l ON l.link_id = d.link_id "
            "WHERE (? IS NULL OR d.link_id = ?) AND (? IS NULL OR l.namespace = ?) "
            "ORDER BY d.decided_at, d.decision_id",
            (link_id, link_id, namespace, namespace),
        ).fetchall()
        return [_link_decision(row) for row in rows]

    # -- events -------------------------------------------------------------------------------

    def last_event(self) -> Event | None:
        """The newest event."""
        row = self._conn.execute("SELECT * FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        return None if row is None else _event(row)

    def insert_event(self, event: Event) -> None:
        """Append an event (the caller computed its hash)."""
        self._conn.execute(
            "INSERT INTO events (seq, at, actor, type, doc_key, rev_seq, body, prev_hash, hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.seq,
                event.at,
                event.actor,
                event.type,
                event.doc_key,
                event.rev_seq,
                json.dumps(dict(event.body), sort_keys=True, separators=(",", ":")),
                event.prev_hash,
                event.hash,
            ),
        )

    def iter_events(
        self, *, after: int = 0, limit: int | None = None, doc_key: str | None = None
    ) -> Iterator[Event]:
        """Events in order, optionally after a sequence number or for one document."""
        sql = "SELECT * FROM events WHERE seq > ?"
        params: list[object] = [after]
        if doc_key is not None:
            sql += " AND doc_key = ?"
            params.append(doc_key)
        sql += " ORDER BY seq"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        for row in self._conn.execute(sql, params).fetchall():
            yield _event(row)

    # -- leases (M2) --------------------------------------------------------------------------

    def get_lease(self, doc_key: str) -> Lease | None:
        """The lease on a document, expired or not."""
        row = self._conn.execute("SELECT * FROM leases WHERE doc_key = ?", (doc_key,)).fetchone()
        if row is None:
            return None
        return Lease(row["doc_key"], row["owner"], row["seq"], row["expires_at"])

    def put_lease(self, lease: Lease) -> None:
        """Create or replace the lease on a document."""
        self._conn.execute(
            "INSERT INTO leases (doc_key, owner, seq, expires_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (doc_key) DO UPDATE SET owner = excluded.owner, seq = excluded.seq, "
            "expires_at = excluded.expires_at",
            (lease.doc_key, lease.owner, lease.seq, lease.expires_at),
        )

    def delete_lease(self, doc_key: str) -> None:
        """Remove the lease on a document."""
        self._conn.execute("DELETE FROM leases WHERE doc_key = ?", (doc_key,))

    # -- revision lifecycle (M2) --------------------------------------------------------------

    def writing_revisions(self) -> list[Revision]:
        """Revisions still being written."""
        rows = self._conn.execute(
            "SELECT * FROM revisions WHERE state = 'writing' ORDER BY doc_key, seq"
        )
        return [_revision(row) for row in rows]

    def set_revision_state(self, doc_key: str, seq: int, state: State) -> None:
        """Change a revision's ingestion state."""
        self._update_one(
            "UPDATE revisions SET state = ? WHERE doc_key = ? AND seq = ?",
            (state.value, doc_key, seq),
        )

    def set_approval(
        self, doc_key: str, seq: int, approved_by: str | None, approved_at: int | None
    ) -> None:
        """Record who approved a revision, and when."""
        self._update_one(
            "UPDATE revisions SET approved_by = ?, approved_at = ? WHERE doc_key = ? AND seq = ?",
            (approved_by, approved_at, doc_key, seq),
        )

    def release_revision(
        self,
        doc_key: str,
        seq: int,
        *,
        valid_from: int,
        valid_to: int,
        valid_to_recorded_at: int,
        valid_to_reason: str | None,
        recorded_at: int,
        supersedes: int | None,
        unit_count: int,
        units_root: str | None,
        index_state: IndexState,
    ) -> None:
        """Mark a revision ready and released with its validity period."""
        self._update_one(
            "UPDATE revisions SET state = 'ready', valid_from = ?, valid_to = ?, "
            "valid_to_recorded_at = ?, valid_to_prev = ?, valid_to_reason = ?, recorded_at = ?, "
            "supersedes = ?, unit_count = ?, units_root = ?, index_state = ? "
            "WHERE doc_key = ? AND seq = ?",
            (
                valid_from,
                valid_to,
                valid_to_recorded_at,
                253_402_300_799_999,
                valid_to_reason,
                recorded_at,
                supersedes,
                unit_count,
                units_root,
                index_state.value,
                doc_key,
                seq,
            ),
        )

    def set_index_state(self, doc_key: str, seq: int, index_state: IndexState) -> None:
        """Record whether a revision's units are still in the stores."""
        self._update_one(
            "UPDATE revisions SET index_state = ? WHERE doc_key = ? AND seq = ?",
            (index_state.value, doc_key, seq),
        )

    def _update_one(self, sql: str, params: tuple[object, ...]) -> None:
        if self._conn.execute(sql, params).rowcount != 1:
            raise KeyError(params[-2:])

    # -- switch plans, units (M2) -------------------------------------------------------------

    def insert_switch(self, plan: SwitchPlan) -> None:
        """Store a switch plan."""
        self._conn.execute(
            "INSERT INTO switches (doc_key, seq, status, switch_at, valid_from, valid_to, "
            "predecessor, pred_valid_to, pred_valid_to_recorded_at, pred_valid_to_prev, "
            "pred_valid_to_reason, adapters, planned_at, finished_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan.doc_key,
                plan.seq,
                plan.status,
                plan.switch_at,
                plan.valid_from,
                plan.valid_to,
                plan.predecessor,
                plan.pred_valid_to,
                plan.pred_valid_to_recorded_at,
                plan.pred_valid_to_prev,
                plan.pred_valid_to_reason,
                json.dumps(
                    {
                        "adapters": list(plan.adapters),
                        "units": dict(plan.units),
                        "retention": dict(plan.retention),
                        "pred_doc_key": plan.pred_doc_key,
                    },
                    sort_keys=True,
                ),
                plan.planned_at,
                plan.finished_at,
            ),
        )

    def get_switch(self, doc_key: str, seq: int) -> SwitchPlan | None:
        """The switch plan of a revision, if any."""
        row = self._conn.execute(
            "SELECT * FROM switches WHERE doc_key = ? AND seq = ?", (doc_key, seq)
        ).fetchone()
        return None if row is None else _switch(row)

    def list_switches(self, status: str | None = None) -> list[SwitchPlan]:
        """Switch plans, optionally with one status, oldest first."""
        if status is None:
            rows = self._conn.execute("SELECT * FROM switches ORDER BY planned_at, doc_key")
        else:
            rows = self._conn.execute(
                "SELECT * FROM switches WHERE status = ? ORDER BY planned_at, doc_key", (status,)
            )
        return [_switch(row) for row in rows]

    def set_switch_status(self, doc_key: str, seq: int, status: str, finished_at: int) -> None:
        """Mark a switch plan done or aborted."""
        self._update_one(
            "UPDATE switches SET status = ?, finished_at = ? WHERE doc_key = ? AND seq = ?",
            (status, finished_at, doc_key, seq),
        )

    def insert_units(self, rows: Sequence[tuple[str, int, str, str, str, str | None]]) -> None:
        """Record units: ``(doc_key, seq, backend, unit_id, locator_json, unit_hash)``."""
        self._conn.executemany(
            "INSERT OR REPLACE INTO units (doc_key, seq, backend, unit_id, locator, unit_hash) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )

    def list_units(
        self, doc_key: str, seq: int
    ) -> list[tuple[str, int, str, str, str, str | None]]:
        """Units of one revision: ``(doc_key, seq, backend, unit_id, locator_json, unit_hash)``."""
        rows = self._conn.execute(
            "SELECT doc_key, seq, backend, unit_id, locator, unit_hash FROM units "
            "WHERE doc_key = ? AND seq = ? ORDER BY backend, unit_id",
            (doc_key, seq),
        )
        return [
            (
                str(row["doc_key"]),
                int(row["seq"]),
                str(row["backend"]),
                str(row["unit_id"]),
                str(row["locator"]),
                None if row["unit_hash"] is None else str(row["unit_hash"]),
            )
            for row in rows
        ]

    def find_unit(
        self, doc_key: str, seq: int, unit_id: str
    ) -> tuple[str, int, str, str, str, str | None] | None:
        """One unit of a revision by its point id, in whichever store it lives."""
        row = self._conn.execute(
            "SELECT doc_key, seq, backend, unit_id, locator, unit_hash FROM units "
            "WHERE doc_key = ? AND seq = ? AND unit_id = ? ORDER BY backend LIMIT 1",
            (doc_key, seq, unit_id),
        ).fetchone()
        if row is None:
            return None
        return (
            str(row["doc_key"]),
            int(row["seq"]),
            str(row["backend"]),
            str(row["unit_id"]),
            str(row["locator"]),
            None if row["unit_hash"] is None else str(row["unit_hash"]),
        )

    def unit_hash_present(self, doc_key: str, seq: int, unit_hash: str) -> bool | None:
        """Whether a revision holds a unit with this content hash; ``None`` if it has no records."""
        found = self._conn.execute(
            "SELECT EXISTS (SELECT 1 FROM units WHERE doc_key = ? AND seq = ? AND unit_hash = ?), "
            "EXISTS (SELECT 1 FROM units WHERE doc_key = ? AND seq = ?)",
            (doc_key, seq, unit_hash, doc_key, seq),
        ).fetchone()
        if not found[1]:
            return None
        return bool(found[0])

    def insert_backend_units(self, row: BackendUnits) -> None:
        """Record how many units of a revision one store holds."""
        self._conn.execute(
            "INSERT OR REPLACE INTO backend_units (doc_key, seq, backend, unit_count, retention, "
            "removed_at) VALUES (?, ?, ?, ?, ?, ?)",
            (row.doc_key, row.seq, row.backend, row.unit_count, row.retention, row.removed_at),
        )

    def list_backend_units(
        self, doc_key: str | None = None, seq: int | None = None
    ) -> list[BackendUnits]:
        """Per-store unit counts: for one revision, one document, or all."""
        if doc_key is None:
            rows = self._conn.execute("SELECT * FROM backend_units ORDER BY doc_key, seq, backend")
        elif seq is None:
            rows = self._conn.execute(
                "SELECT * FROM backend_units WHERE doc_key = ? ORDER BY seq, backend", (doc_key,)
            )
        else:
            rows = self._conn.execute(
                "SELECT * FROM backend_units WHERE doc_key = ? AND seq = ? ORDER BY backend",
                (doc_key, seq),
            )
        return [
            BackendUnits(
                row["doc_key"],
                row["seq"],
                row["backend"],
                row["unit_count"],
                row["retention"],
                row["removed_at"],
            )
            for row in rows
        ]

    def mark_backend_removed(self, doc_key: str, seq: int, backend: str, at: int) -> None:
        """Record that retention removed a revision's units from one store."""
        self._conn.execute(
            "UPDATE backend_units SET removed_at = ? WHERE doc_key = ? AND seq = ? AND backend = ?",
            (at, doc_key, seq, backend),
        )


def _statements(script: str) -> Iterator[str]:
    """The statements of a script. ``executescript`` would commit the open transaction."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            yield statement
            statement = ""


def _backfill(conn: sqlite3.Connection, version: int) -> None:
    """Inside the migration: what SQL alone cannot compute for a registry of ``version``."""
    if version < 4:
        rows = conn.execute(
            "SELECT doc_key, doc_id FROM documents WHERE doc_id IS NOT NULL"
        ).fetchall()
        conn.executemany(
            "UPDATE documents SET name_base = ? WHERE doc_key = ?",
            [(parse_label(str(row["doc_id"])).base or None, row["doc_key"]) for row in rows],
        )
    # Before version 4 the registry used another text fingerprint. Those signatures carry no
    # version, so they are never compared; new revisions get the current fingerprint.
    replaced = conn.execute(
        "UPDATE meta SET value = ? WHERE key = 'minhash' AND value = ?",
        (neardup.VERSION, _FIRST_FINGERPRINT),
    ).rowcount
    if replaced:
        conn.execute(
            "DELETE FROM signature_buckets WHERE EXISTS (SELECT 1 FROM signatures s "
            "WHERE s.doc_key = signature_buckets.doc_key AND s.seq = signature_buckets.seq "
            "AND s.version IS NULL)"
        )


def _document(row: sqlite3.Row) -> Document:
    return Document(
        doc_key=row["doc_key"],
        namespace=row["namespace"],
        doc_id=row["doc_id"],
        title=row["title"],
        doc_number=row["doc_number"],
        created_at=row["created_at"],
        next_seq=row["next_seq"],
        purged_at=row["purged_at"],
    )


def _revision(row: sqlite3.Row) -> Revision:
    return Revision(
        doc_key=row["doc_key"],
        seq=row["seq"],
        rev_id=row["rev_id"],
        size=row["size"],
        mime=row["mime"],
        label=row["label"],
        state=State(row["state"]),
        valid_from=row["valid_from"],
        valid_to=row["valid_to"],
        valid_to_recorded_at=row["valid_to_recorded_at"],
        valid_to_prev=row["valid_to_prev"],
        valid_to_reason=row["valid_to_reason"],
        recorded_at=row["recorded_at"],
        retired_at=row["retired_at"],
        supersedes=row["supersedes"],
        approved_by=row["approved_by"],
        approved_at=row["approved_at"],
        source_uri=row["source_uri"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        change_note=row["change_note"],
        unit_count=row["unit_count"],
        units_root=row["units_root"],
        index_state=IndexState(row["index_state"]),
        blob_present=bool(row["blob_present"]),
    )


def _event(row: sqlite3.Row) -> Event:
    body = json.loads(row["body"])
    return Event(
        seq=row["seq"],
        at=row["at"],
        actor=row["actor"],
        type=row["type"],
        doc_key=row["doc_key"],
        rev_seq=row["rev_seq"],
        body=body if isinstance(body, dict) else {"_invalid_body": body},
        prev_hash=row["prev_hash"],
        hash=row["hash"],
    )


def _switch(row: sqlite3.Row) -> SwitchPlan:
    extra = json.loads(row["adapters"])
    return SwitchPlan(
        doc_key=row["doc_key"],
        seq=row["seq"],
        status=row["status"],
        switch_at=row["switch_at"],
        valid_from=row["valid_from"],
        valid_to=row["valid_to"],
        predecessor=row["predecessor"],
        pred_valid_to=row["pred_valid_to"],
        pred_valid_to_recorded_at=row["pred_valid_to_recorded_at"],
        pred_valid_to_prev=row["pred_valid_to_prev"],
        pred_valid_to_reason=row["pred_valid_to_reason"],
        adapters=tuple(extra["adapters"]),
        units={str(k): int(v) for k, v in extra["units"].items()},
        retention={str(k): str(v) for k, v in extra["retention"].items()},
        planned_at=row["planned_at"],
        finished_at=row["finished_at"],
        pred_doc_key=extra.get("pred_doc_key"),
    )


def _link(row: sqlite3.Row) -> Link:
    return Link(
        link_id=str(row["link_id"]),
        namespace=str(row["namespace"]),
        newer=row["newer_id"],
        older=row["older_id"],
        state=LinkState(row["state"]),
        created_at=int(row["created_at"]),
        decided_at=row["decided_at"],
        decided_by=row["decided_by"],
        reason=row["reason"],
        detector=str(row["detector"]),
        evidence=None if row["evidence"] is None else json.loads(row["evidence"]),
        older_seq=row["older_seq"],
        origin=None if row["origin"] is None else LinkOrigin(row["origin"]),
        newer_key=str(row["newer_key"]),
        older_key=str(row["older_key"]),
    )


def _link_decision(row: sqlite3.Row) -> LinkDecisionRecord:
    return LinkDecisionRecord(
        decision_id=str(row["decision_id"]),
        decision=LinkDecision(
            link_id=str(row["link_id"]),
            verdict=Answer(row["verdict"]),
            decider=str(row["decider"]),
            basis=LinkBasis(int(row["newer_seq"]), int(row["older_seq"])),
            confidence=row["confidence"],
            reason=str(row["reason"]),
            egress=bool(row["egress"]),
        ),
        decided_at=int(row["decided_at"]),
        actor=row["actor"],
        applied=bool(row["applied"]),
    )


def _pending_op(row: sqlite3.Row) -> PendingOp:
    return PendingOp(
        doc_key=row["doc_key"],
        op=row["op"],
        status=row["status"],
        target=row["target"],
        sync_at=row["sync_at"],
        adapters=tuple(json.loads(row["adapters"])),
        before=tuple(TimeChange.from_dict(item) for item in json.loads(row["before"])),
        after=tuple(TimeChange.from_dict(item) for item in json.loads(row["after"])),
        created_at=row["created_at"],
        link_id=row["link_id"],
        actor=row["actor"],
        decision_id=row["decision_id"],
    )
