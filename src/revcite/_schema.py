# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""SQLite schema of the registry: version 1 (:data:`DDL`) and one script per later version."""

from __future__ import annotations

SCHEMA_VERSION = 5

V2 = """
CREATE TABLE leases (
    doc_key    TEXT PRIMARY KEY REFERENCES documents (doc_key),
    owner      TEXT NOT NULL,
    seq        INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);

CREATE TABLE switches (
    doc_key                   TEXT NOT NULL,
    seq                       INTEGER NOT NULL,
    status                    TEXT NOT NULL
                              CHECK (status IN ('planned', 'undoing', 'done', 'aborted')),
    switch_at                 INTEGER NOT NULL,
    valid_from                INTEGER NOT NULL,
    valid_to                  INTEGER NOT NULL,
    predecessor               INTEGER,
    pred_valid_to             INTEGER,
    pred_valid_to_recorded_at INTEGER,
    pred_valid_to_prev        INTEGER,
    pred_valid_to_reason      TEXT,
    adapters                  TEXT NOT NULL,
    planned_at                INTEGER NOT NULL,
    finished_at               INTEGER,
    PRIMARY KEY (doc_key, seq),
    FOREIGN KEY (doc_key, seq) REFERENCES revisions (doc_key, seq)
);
CREATE INDEX switches_status ON switches (status);

CREATE TABLE units (
    doc_key   TEXT NOT NULL,
    seq       INTEGER NOT NULL,
    backend   TEXT NOT NULL,
    unit_id   TEXT NOT NULL,
    locator   TEXT NOT NULL,
    unit_hash TEXT,
    PRIMARY KEY (doc_key, seq, backend, unit_id)
);
CREATE INDEX units_hash ON units (unit_hash);

CREATE TABLE backend_units (
    doc_key    TEXT NOT NULL,
    seq        INTEGER NOT NULL,
    backend    TEXT NOT NULL,
    unit_count INTEGER NOT NULL,
    retention  TEXT NOT NULL CHECK (retention IN ('keep', 'delete_on_supersede')),
    removed_at INTEGER,
    PRIMARY KEY (doc_key, seq, backend)
);
"""
"""Tables added in version 2 (M2): leases, switch plans, units and per-store unit counts."""

V3 = """
CREATE TABLE pending_ops (
    doc_key    TEXT PRIMARY KEY REFERENCES documents (doc_key),
    op         TEXT NOT NULL CHECK (op IN ('withdraw', 'cancel', 'purge')),
    status     TEXT NOT NULL CHECK (status IN ('applying', 'undoing')),
    target     INTEGER NOT NULL,
    sync_at    INTEGER NOT NULL,
    adapters   TEXT NOT NULL,
    before     TEXT NOT NULL,
    after      TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
"""
"""Table added in version 3 (M4): withdrawals, cancellations and purges not yet applied to every
store, so that ``recover()`` can finish or undo them."""

V4 = """
ALTER TABLE documents ADD COLUMN name_base TEXT;
CREATE INDEX documents_name_base ON documents (namespace, name_base) WHERE name_base IS NOT NULL;

ALTER TABLE signatures ADD COLUMN version TEXT;
ALTER TABLE signatures ADD COLUMN shingles INTEGER;
ALTER TABLE signatures ADD COLUMN text_hash TEXT;
CREATE INDEX signatures_text ON signatures (namespace, text_hash) WHERE text_hash IS NOT NULL;

CREATE TABLE identities (
    doc_key   TEXT NOT NULL,
    seq       INTEGER NOT NULL,
    namespace TEXT NOT NULL,
    kind      TEXT NOT NULL,
    value     TEXT NOT NULL,
    PRIMARY KEY (doc_key, seq, kind),
    FOREIGN KEY (doc_key, seq) REFERENCES revisions (doc_key, seq)
);
CREATE INDEX identities_lookup ON identities (namespace, kind, value);

CREATE TABLE links (
    link_id    TEXT PRIMARY KEY,
    namespace  TEXT NOT NULL,
    newer_key  TEXT NOT NULL REFERENCES documents (doc_key),
    older_key  TEXT NOT NULL REFERENCES documents (doc_key),
    state      TEXT NOT NULL CHECK (state IN ('auto', 'confirmed', 'pending', 'rejected')),
    created_at INTEGER NOT NULL,
    decided_at INTEGER,
    decided_by TEXT,
    reason     TEXT,
    detector   TEXT NOT NULL,
    evidence   TEXT,
    older_seq  INTEGER,
    before     TEXT,
    after      TEXT
);
CREATE INDEX links_newer ON links (newer_key);
CREATE INDEX links_older ON links (older_key);
CREATE INDEX links_state ON links (state, created_at);

CREATE TABLE link_labels (
    link_id    TEXT NOT NULL REFERENCES links (link_id),
    namespace  TEXT NOT NULL,
    decision   TEXT NOT NULL CHECK (decision IN ('confirm', 'reject', 'undo')),
    decided_at INTEGER NOT NULL,
    actor      TEXT,
    detector   TEXT NOT NULL,
    features   TEXT NOT NULL,
    PRIMARY KEY (link_id, decided_at)
);

CREATE TABLE pending_ops_v4 (
    doc_key    TEXT PRIMARY KEY REFERENCES documents (doc_key),
    op         TEXT NOT NULL CHECK (op IN ('withdraw', 'cancel', 'purge', 'link', 'unlink')),
    status     TEXT NOT NULL CHECK (status IN ('applying', 'undoing')),
    target     INTEGER NOT NULL,
    sync_at    INTEGER NOT NULL,
    adapters   TEXT NOT NULL,
    before     TEXT NOT NULL,
    after      TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    link_id    TEXT
);
INSERT INTO pending_ops_v4 (doc_key, op, status, target, sync_at, adapters, before, after,
    created_at) SELECT doc_key, op, status, target, sync_at, adapters, before, after, created_at
    FROM pending_ops;
DROP TABLE pending_ops;
ALTER TABLE pending_ops_v4 RENAME TO pending_ops;
"""
"""Version 4 (M6): revision detection. Identities (source ids, document numbers, revision codes),
links between documents and reviewers' labels; fingerprint columns; link operations."""

V5 = """
ALTER TABLE links ADD COLUMN origin TEXT CHECK (origin IN ('rule', 'model', 'person'));
UPDATE links SET origin = CASE
    WHEN state = 'auto' THEN 'rule'
    WHEN state = 'confirmed' THEN 'person'
    WHEN state = 'rejected' AND older_seq IS NOT NULL THEN 'person'
    WHEN state = 'rejected' AND reason NOT IN ('aborted', 'purged') THEN 'person'
END;

CREATE TABLE link_decisions (
    decision_id TEXT PRIMARY KEY,
    link_id     TEXT NOT NULL REFERENCES links (link_id),
    decided_at  INTEGER NOT NULL,
    verdict     TEXT NOT NULL CHECK (verdict IN ('revision', 'different', 'unsure')),
    decider     TEXT NOT NULL,
    actor       TEXT,
    confidence  REAL,
    reason      TEXT NOT NULL,
    egress      INTEGER NOT NULL CHECK (egress IN (0, 1)),
    newer_seq   INTEGER NOT NULL,
    older_seq   INTEGER NOT NULL,
    applied     INTEGER NOT NULL CHECK (applied IN (0, 1))
);
CREATE INDEX link_decisions_link ON link_decisions (link_id, decided_at);

ALTER TABLE pending_ops ADD COLUMN actor TEXT;
ALTER TABLE pending_ops ADD COLUMN decision_id TEXT;
UPDATE pending_ops SET actor = (
    SELECT e.actor FROM events e
    WHERE e.doc_key = pending_ops.doc_key AND e.at = pending_ops.created_at AND e.type IN
        ('rev.withdrawn', 'rev.cancelled', 'rev.linked', 'rev.unlinked', 'doc.purge_started')
);

CREATE TABLE link_labels_v5 (
    link_id    TEXT NOT NULL REFERENCES links (link_id),
    namespace  TEXT NOT NULL,
    decision   TEXT NOT NULL CHECK (decision IN ('confirm', 'reject', 'undo', 'reopen')),
    decided_at INTEGER NOT NULL,
    actor      TEXT,
    detector   TEXT NOT NULL,
    features   TEXT NOT NULL,
    PRIMARY KEY (link_id, decided_at)
);
INSERT INTO link_labels_v5 (link_id, namespace, decision, decided_at, actor, detector, features)
    SELECT link_id, namespace, decision, decided_at, actor, detector, features FROM link_labels;
DROP TABLE link_labels;
ALTER TABLE link_labels_v5 RENAME TO link_labels;
"""
"""Version 5 (M8, ADR 0010): decisions about links. Who decided a link (``origin``), one
content-free row per decision of a decider, who started a pending operation, and the label of a
reopened link. An old pending operation gets its actor from the event logged with it."""

DDL = """
CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE documents (
    doc_key    TEXT PRIMARY KEY,
    namespace  TEXT NOT NULL,
    doc_id     TEXT,
    title      TEXT,
    doc_number TEXT,
    created_at INTEGER NOT NULL,
    salt       BLOB,
    next_seq   INTEGER NOT NULL DEFAULT 1 CHECK (next_seq >= 1),
    purged_at  INTEGER
);
CREATE UNIQUE INDEX documents_namespace_doc_id
    ON documents (namespace, doc_id) WHERE doc_id IS NOT NULL;

CREATE TABLE revisions (
    doc_key              TEXT NOT NULL REFERENCES documents (doc_key),
    seq                  INTEGER NOT NULL CHECK (seq >= 1),
    rev_id               TEXT,
    size                 INTEGER,
    mime                 TEXT,
    label                TEXT,
    state                TEXT NOT NULL CHECK (state IN ('writing', 'ready', 'aborted')),
    valid_from           INTEGER NOT NULL,
    valid_to             INTEGER NOT NULL,
    valid_to_recorded_at INTEGER NOT NULL,
    valid_to_prev        INTEGER NOT NULL,
    valid_to_reason      TEXT CHECK (valid_to_reason IN ('superseded', 'withdrawn')),
    recorded_at          INTEGER NOT NULL,
    retired_at           INTEGER NOT NULL,
    supersedes           INTEGER,
    approved_by          TEXT,
    approved_at          INTEGER,
    source_uri           TEXT,
    created_by           TEXT,
    created_at           INTEGER NOT NULL,
    change_note          TEXT,
    unit_count           INTEGER,
    units_root           TEXT,
    index_state          TEXT NOT NULL CHECK (index_state IN ('none', 'indexed', 'removed')),
    blob_present         INTEGER NOT NULL CHECK (blob_present IN (0, 1)),
    PRIMARY KEY (doc_key, seq),
    -- A released revision always has a non-empty validity period (END = 253402300799999).
    CHECK (recorded_at = 253402300799999 OR valid_from < valid_to)
);
CREATE UNIQUE INDEX revisions_label
    ON revisions (doc_key, label) WHERE label IS NOT NULL AND state <> 'aborted';
CREATE INDEX revisions_rev_id ON revisions (rev_id);

CREATE TABLE events (
    seq       INTEGER PRIMARY KEY,
    at        INTEGER NOT NULL,
    actor     TEXT,
    type      TEXT NOT NULL,
    doc_key   TEXT,
    rev_seq   INTEGER,
    body      TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    hash      TEXT NOT NULL
);
CREATE INDEX events_doc ON events (doc_key, seq);

-- The library never changes or deletes events. These triggers stop accidents; they do not stop
-- someone with write access to the file (the hash chain makes such edits detectable).
CREATE TRIGGER events_no_update BEFORE UPDATE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;
CREATE TRIGGER events_no_delete BEFORE DELETE ON events
BEGIN
    SELECT RAISE(ABORT, 'events are append-only');
END;

CREATE TABLE signatures (
    doc_key   TEXT NOT NULL,
    seq       INTEGER NOT NULL,
    namespace TEXT NOT NULL,
    signature BLOB NOT NULL,
    PRIMARY KEY (doc_key, seq),
    FOREIGN KEY (doc_key, seq) REFERENCES revisions (doc_key, seq)
);

CREATE TABLE signature_buckets (
    namespace TEXT NOT NULL,
    band      INTEGER NOT NULL,
    bucket    INTEGER NOT NULL,
    doc_key   TEXT NOT NULL,
    seq       INTEGER NOT NULL
);
CREATE INDEX signature_buckets_lookup ON signature_buckets (namespace, band, bucket);
CREATE INDEX signature_buckets_any ON signature_buckets (band, bucket);
"""

STEPS = (DDL, V2, V3, V4, V5)
"""``STEPS[n]`` takes a database from version ``n`` to ``n + 1``."""
