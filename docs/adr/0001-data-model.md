# ADR 0001: Data model

- Status: Accepted (2 December 2026). The project owner accepted DECISION 1 (D6), DECISION 3 (D7)
  and DECISION 2 (gaps in `seq`, accepted after M1).
- Implemented in M1 for registry-only revisions; units and payloads arrive in M2.

## Context

The brief lists the entities: Document, Revision, Unit, Change, Event, Blob, Citation. This ADR fixes
their keys, fields and invariants so that M1 can implement them. Three constraints shape it:

1. **revcite never owns the vectors.** Whatever the vector store must know at query time has to sit in
   each unit's payload.
2. **Filters must be correct at query time without background jobs.** A revision with a future
   effective date must become current on that date by itself (ADR 0003).
3. **Erasure must coexist with a tamper-evident log.** `purge()` has to remove content while the
   hash-chained event log stays verifiable (ADR 0005).

## Decision

### Time

- Every time value is UTC, stored as integer milliseconds since the Unix epoch (int64), in the registry
  and in payloads.
- `END` means "open-ended": `253402300799999` (9999-12-31T23:59:59.999Z), the usual end-of-time value in
  temporal databases.
- Intervals are half-open: `[from, to)`.
- The Python API accepts only timezone-aware datetimes. Naive datetimes are rejected.
- **Recorded time** comes from the registry's clock (implemented in M1):
  - It strictly increases from one write to the next; all events of one write share that write's
    time.
  - If the clock lags behind the last event by up to 5 minutes, the write is dated 1 ms after that
    event. A larger lag raises `ClockError`.
  - Reads use `Registry.now()`, the later of the clock and the last event's time, so a revision
    released a moment ago is already visible (read-your-writes).

### Keys and identifiers

| Name | Definition |
|---|---|
| `namespace` | Free string; one per knowledge base. It separates documents; it is **not** a security boundary (ADR 0005). |
| `doc_id` | Chosen by the caller, stable, Unicode NFC, at most 512 UTF-8 bytes. Unique within a namespace. |
| `doc_key` | Internal surrogate key: 128 random bits as hex, assigned when a document is first seen. Events and payloads carry `doc_key`, never `doc_id`, so that purge can erase `doc_id` without breaking the hash chain. |
| `rev_id` | `sha256:<hex>` of the original file bytes, as the brief asks. It identifies **content**, not a revision: the same bytes can appear in two documents, or twice in one document (a revert). |
| revision key | `(doc_key, seq)`. revcite assigns `seq` = 1, 2, 3… per document, strictly increasing and **never reused**. It is allocated by `begin()`; an aborted attempt keeps its number, so committed revisions can have gaps (1, 2, 4). People see the label, not `seq`. |
| `unit_id` | A UUIDv8 (RFC 9562) built from the first 122 bits of `SHA-256("revcite/unit/v1" ‖ doc_key ‖ seq ‖ canonical_locator)`. Deterministic, so a retried write lands on the same point. |

**DECISION 1 — `unit_id` deviates from the brief.** The brief has `unit_id = hash(rev_id, locator)`.
With `rev_id` alone, a duplicate file in two documents, or a revert to earlier bytes, would give two
revisions the same point ids. A status change on one would then change the other. Including `doc_key`
and `seq` avoids that. `rev_id` stays in the payload and in citations as a content check.

**DECISION 2 — gaps in `seq`.** Allocating `seq` at `commit()` would make it gap-free, but point ids
would then have to depend on an attempt id. We prefer stable, predictable ids. Labels carry the
customer-facing numbering.

### Document

| Field | Notes |
|---|---|
| `doc_key` | Primary key. |
| `namespace`, `doc_id` | Unique together; erased by purge. |
| `title`, `doc_number` | Optional; erased by purge. |
| `created_at` | |
| `salt` | 32 random bytes used for the salted digests in events. Destroyed by purge (ADR 0005). |
| `purged_at` | `NULL` unless purged. |

### Revision

| Field | Notes |
|---|---|
| `doc_key`, `seq` | Primary key. |
| `rev_id`, `size`, `mime` | From the original bytes. |
| `label` | The customer's revision text ("Rev.1", "Issue C"). Optional. When present it must be unique among the document's non-aborted revisions; a duplicate is an error, never a silent pick. |
| `state` | Ingestion state: `writing`, `ready` or `aborted`. |
| `valid_from`, `valid_to` | Valid time (when the revision is in force in the real world). `valid_from` defaults to the switch time T (ADR 0002); the host may give an effective date. |
| `valid_to_recorded_at` | The recorded time at which `valid_to` last changed. Needed for exact "as of recorded time" queries (ADR 0003). |
| `valid_to_prev` | The value of `valid_to` before its last change (`END` if it never changed). Keeps the filters exact during a switch window (ADR 0003). |
| `valid_to_reason` | `superseded`, `withdrawn` or `NULL`. |
| `recorded_at` | Recorded time at which revcite released the revision (the switch time T). `END` until released. |
| `retired_at` | Recorded time at which revcite stopped asserting the revision: it was cancelled before it took effect, or it was purged. **Not** set when a revision is superseded (ADR 0003 explains why). |
| `supersedes` | `seq` of the revision it ended, if any. |
| `approved_by`, `approved_at` | Optional; required when the namespace policy asks for approval. |
| `source_uri`, `created_by`, `created_at`, `change_note` | Descriptive. `change_note`, `source_uri` and `created_by` are erased by purge. |
| `unit_count`, `units_root` | Number of units and a Merkle root over their sorted `unit_hash` values. This is evidence of exactly what was indexed. |
| `index_state`, `blob_present` | `index_state` is `none` (a registry-only revision, never indexed), `indexed`, or `removed` (retention deleted its units, so the revision is archived). A boolean `indexed` could not tell "never indexed" from "removed". `blob_present` becomes false when retention removes the original file. |

### Status is derived, not stored

`status` is computed from the fields above and the current time. It is never stored as a column or as a
payload value, so a time-driven change (a future effective date coming into force) needs no write.

| Status | Rule (at time `now`) |
|---|---|
| `writing` | `state = writing` |
| `aborted` | `state = aborted` (its units are deleted) |
| `draft` | `state = ready` and never released (`recorded_at = END`) |
| `pending` | released, not retired, and not yet in force: `recorded_at > now` (switch scheduled) or `valid_from > now` (future effective date) |
| `current` | in force now as revcite knows it now: the predicate `visible(now, now)` of ADR 0003 |
| `superseded` | released, `valid_to` has passed as known now, `valid_to_reason = superseded` |
| `withdrawn` | released, `valid_to` has passed as known now, `valid_to_reason = withdrawn` |
| `cancelled` | retired before it came into force (`retired_at ≠ END`) |
| `archived` | superseded, withdrawn or cancelled, and its units were removed by retention (`index_state = removed`) |
| `purged` | the document was purged; only a content-free tombstone remains |

The brief's six statuses keep their document-control meaning. `writing`, `aborted`, `cancelled` and
`purged` are needed for correctness and auditing.

Approval in the MVP is one step: `release(approved_by=...)`. A namespace may require it. Separate
"submit for review" and two-person approval can come later.

**DECISION 3 — derived status** (and, as a consequence, payload indexes on time fields instead of on a
`status` field; see "Unit payload").

### Unit

| Field | Notes |
|---|---|
| `unit_id` | See above. |
| `doc_key`, `seq` | The revision it belongs to. |
| `locator` | Canonical JSON with sorted keys, no whitespace, nulls omitted. Fields: `page` (1-based), `page_end`, `chunk` (0-based index within the revision), `crop` `[x0, y0, x1, y1]` normalised to 0–1 and rounded to 4 decimals, `sheet`, `rows` `[first, last]`. |
| `unit_hash` | `sha256:<hex>` of the unit content the host supplies: normalised text bytes or image bytes. Used by the change layer and by the citation check ("is the cited text still in the current revision?"). |
| `kind` | `text`, `page_image`, `crop`, `table` or `other`. |
| `backend_ids` | Map from backend name to point ids. Normally `[unit_id]`. Differs for documents adopted from an existing index, which keep their old point ids. |

### Unit payload (what the vector store sees)

Keys are flat (some stores have no nested metadata) and prefixed with `rc_`, so they never clash with the
host's own payload.

| Key | Type | Meaning | Index |
|---|---|---|---|
| `rc_ns` | keyword | namespace | keyword |
| `rc_doc` | keyword | `doc_key` | keyword |
| `rc_seq` | integer | revision number | integer |
| `rc_rev` | keyword | `rev_id` (content check) | none |
| `rc_state` | keyword | `writing` or `ready` | keyword |
| `rc_rec_from` | integer | `recorded_at` | integer (range) |
| `rc_rec_to` | integer | `retired_at` | integer (range) |
| `rc_val_from` | integer | `valid_from` | integer (range) |
| `rc_val_to` | integer | `valid_to` | integer (range) |
| `rc_val_to_rec` | integer | `valid_to_recorded_at` | integer (range) |
| `rc_val_to_prev` | integer | `valid_to_prev` | integer (range) |
| `rc_unit` | keyword | `unit_hash` | none |
| `rc_label` | keyword | label, for display in hits | none |

The brief asks for payload indexes on `doc_id`, `rev_id` and `status`. Under this design the indexed
fields are `rc_ns`, `rc_doc`, `rc_seq`, `rc_state` and the six time fields (DECISION 3).

### Ingest planning (`plan()`, M1)

`plan()` is pure: it writes nothing. It returns one decision, with the evidence behind it:

| Decision | When |
|---|---|
| `identical` | Same `(namespace, doc_id)` and the same `rev_id` as the latest released revision. Nothing to do. |
| `duplicate_of` | The `rev_id` already exists in another document, or in an older revision of this document (a revert). The host decides. |
| `new_revision` | `doc_id` known, bytes differ. Includes a text similarity score to the current revision when the host supplies text; a low score triggers a warning. |
| `new_document` | `doc_id` unknown and no near-duplicate found. |
| `possible_revision_of` | `doc_id` unknown, but the extracted text is a near-duplicate of a current revision of another document (for example a renamed file). A suggestion only; revcite never links documents by itself. |

Near-duplicate detection uses MinHash over word 5-shingles (128 permutations, LSH banding) on text the
host supplies. The defaults (Jaccard 0.8) are starting points, to be calibrated by tests in M1.

### Change (M4)

`(doc_key, from_seq, to_seq)`:

- units added, removed, modified and unchanged (matched by `unit_hash` first, then by locator);
- changed pages;
- a mechanical summary ("pages 4, 7 and 12 changed; 12 chunks modified, 2 added, 1 removed");
- optional text from a host-supplied summariser callback;
- `computed_at`.

A change record can be indexed as a unit of kind `change` that shares the lifecycle of the `to_seq`
revision.

### Event

| Field | Notes |
|---|---|
| `seq` | Gap-free integer. |
| `at` | Recorded time. It must not be earlier than the previous event's time; revcite refuses to record otherwise. |
| `actor` | Opaque string from the host. Use a user id, not an email address. |
| `type` | For example `doc.created`, `rev.begin`, `rev.switch_planned`, `rev.released`, `rev.aborted`, `rev.withdrawn`, `rev.cancelled`, `units.archived`, `doc.purged`, `gc.run`. |
| `doc_key`, `rev_seq` | References. |
| `body` | Canonical JSON. Content-bearing strings (title, label, `doc_id`, change note, source URI) never appear in clear, only as salted digests (ADR 0005). |
| `prev_hash`, `hash` | `hash = SHA-256(prev_hash ‖ canonical_json(event without hash))`. The genesis `prev_hash` is `SHA-256("revcite/genesis/v1" ‖ registry_id)`. |

`revcite log --verify` recomputes the chain and prints the head hash. The chain is tamper-evident only
against a copy of a recent head hash kept somewhere else (ADR 0005).

### Blob store

- Path: `blobs/<hex[:2]>/<hex>`.
- Written to a temporary file in the same folder, flushed (`fsync`), then renamed atomically and set
  read-only (`0444`). Never overwritten.
- Blobs are referenced through `rev_id`. A blob is deleted only by `gc` or `purge`, and only when no
  revision references it any more.

### Citation

- Fields: `(namespace, doc_id, seq, rev_id, label, locator, unit_hash, recorded_at)`. Here `recorded_at`
  is the time the citation was pinned.
- `check()` returns one of: `fresh`, `superseded` (with the successor's `seq` and label), `withdrawn`,
  `pending`, `draft`, `cancelled`, `archived`, `purged`, `unknown`. It also returns:
  - `text_still_present`: whether the cited `unit_hash` exists in the current revision;
  - `was_current_when_cited`: catches citations made from a stale index.
- Serialised as a dict, or as a compact URI with percent-encoding, for example
  `revcite:kb1/ECSS-Q-ST-70-60C@3#p=12&c=4`.

### Safe-replace tables (schema version 2, M2)

| Table | Holds |
|---|---|
| `leases` | One row per document being changed: owner, revision, expiry |
| `switches` | One row per switch plan: status (`planned`, `undoing`, `done`, `aborted`), switch time T, new validity, the predecessor's previous end (for an exact undo), stores, unit counts and retention |
| `units` | One row per unit: store, `unit_id`, canonical locator, `unit_hash` |
| `backend_units` | Per revision and store: unit count, retention, and when retention removed them |

A version-1 registry is migrated in place when it is opened.

### Storage

- One SQLite file (`registry.sqlite`) in WAL mode, with foreign keys on and `synchronous=FULL` by
  default, plus the `blobs/` folder.
- All access goes through a `RegistryStore` protocol, so that a Postgres implementation can follow.

## Implementation notes (M4)

- **Schema version 3** adds `pending_ops`: one row per document while a withdrawal, cancellation or
  purge has been recorded but not yet applied to every store (ADR 0002). Registries of versions 1 and
  2 are migrated in place.
- **New events:** `rev.withdrawn` and `rev.cancelled` (with the new field values), `op.undone` (the
  previous values, after a failure), `op.late`, `doc.purge_started`, `doc.purged` (the tombstone) and
  `gc.run`. The deep log replay applies the field values of these events and now also compares
  `retired_at`.
- **Purged documents** keep a content-free row: the opaque key, the namespace, revision numbers,
  times, sizes and counts. Content ids, labels, notes, source URIs, unit records and near-duplicate
  signatures are erased (ADR 0005).
- **Citations** also carry the opaque document key, so `check()` can report `purged` after the
  document's id was erased.

## Invariants (to be property-tested in M1–M3)

- I1. `seq` is strictly increasing per document and never reused.
- I2. For any (recorded time, valid time) pair the filters support (ADR 0003), at most one revision of a
  document is visible.
- I3. `rev_id = sha256(blob bytes)`; a blob never changes after it is written.
- I4. The event chain verifies from genesis to head.
- I5. `unit_id` is a pure function of `(doc_key, seq, locator)`.
- I6. Labels are unique per document among non-aborted revisions.
- I7. Status is a pure function of the stored fields and `now`.

## Alternatives considered

- **`rev_id` as the revision key** (as in the brief). Rejected because of duplicates and reverts; kept as
  content identity.
- **A stored status column or payload field.** Rejected: future effective dates would need a scheduler,
  and flipping it would be one more separate write per revision change.
- **`seq` allocated at commit.** Rejected for the MVP (see DECISION 2); revisit if gaps confuse users.
- **`doc_id` in events and payloads.** Rejected because it blocks erasure (ADR 0005). Hosts can keep
  their own `doc_id` field in their payload if they need it.

## Consequences

- Hosts build filters with revcite's filter builder, not by hand, because the time fields interact.
- Point ids change from one revision to the next, by design. Host code that computes its own point ids
  must switch to `unit_id`, or keep its ids through `backend_ids` when adopting an existing index.
- The default current-revision filter needs only the clock, not the registry. The registry is needed
  for label lookups, `pin()` and `check()`.

## Open questions

- DECISIONS 1, 2 and 3 above.
- Label uniqueness: is an error the right default, or should duplicates be allowed?
- For very large corpora (10M+ units), should the registry keep one row per unit, or only `unit_count`
  and `units_root`, and compute diffs from the backend? Decide in M4 with measurements.
