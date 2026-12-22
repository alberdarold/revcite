# ADR 0005: Security and privacy (threat model)

- Status: Proposed (M0, 2 December 2026). Purge implemented in M4; updated after the owner's review
  on 3 December 2026.

## Scope and principles

- **Local first.** The registry is one SQLite file plus a blob folder on the host's disk.
- **No network calls from the library.** Adapters only use the client object the host passes in.
- **No telemetry,** of any kind.
- **Tamper-evident, not tamper-proof.** The event log reveals edits, but only to someone who kept a copy
  of a recent head hash. Somebody with write access who changes the data and rebuilds the chain is
  caught only by comparison with that external copy.
- **Access control stays with the host.** revcite does not know users.

## Assets

- Original files (often confidential).
- Metadata: titles, labels, `doc_id`s and change notes. These may contain personal data, for example a
  file named after a person.
- The integrity of the audit trail.
- Availability of the current revisions.
- The correctness of citations.

## Threats and measures

| # | Threat | Measure |
|---|---|---|
| T1 | Partial writes, crashes, corruption | Safe-replace protocol (ADR 0002); write-once blobs (temporary file, `fsync`, atomic rename, read-only); SQLite in WAL mode with `synchronous=FULL`; `recover()` |
| T2 | An insider edits history (for example backdates a release) | Hash-chained events (ADR 0001). The head hash is printed by `revcite log --verify` and by every register export. Operators should keep it somewhere else (ticket, email, separate repository). Optional trusted timestamping (RFC 3161) after the MVP. |
| T3 | Leakage through exports | Register, JSON and PROV exports contain metadata, never file content. The host protects them like the documents. |
| T4 | Leakage between tenants | A namespace is **not** a security boundary. The host must add its own access filter to every query. revcite's filter only ever narrows a filter (logical AND); tests check that it never replaces or widens the host's filter. |
| T5 | Path traversal, injection | Blob paths are built only from hex digests; `doc_id` is never used as a file path. All SQL uses parameters. Payload values are typed. |
| T6 | Data exfiltration over the network | No network code in the core. The test suite runs with sockets blocked, except for a local Qdrant test instance. |
| T7 | Right to erasure against an immutable log | See "Purge" below. |
| T8 | Weak hash algorithms in the future | Ids carry an algorithm prefix (`sha256:`) and the chain records its algorithm, so a migration stays possible. |
| T9 | Resource exhaustion | Streaming hashing for large files; leases expire; `gc` keeps storage bounded. |
| T10 | Supply chain | Few dependencies. Store clients and frameworks are optional extras. A lockfile (`uv.lock`); pinned CI actions once CI exists; no install-time scripts. |
| T11 | Wrong or manipulated clock | The switch protocol relies on time (ADR 0002). Recorded times always increase: a clock that lags the last event by up to 5 minutes is absorbed (the event is dated 1 ms later), and a larger lag is refused with `ClockError` (implemented in M1). Hosts run NTP. A clock jumping forward cannot be detected by revcite; it would date events in the future. |

## Purge (right to erasure)

`purge(doc)` is the one operation that removes data that was released. Decided on 3 December 2026:
purge is part of M4. It must remove the document's points (vectors and payloads) from every store,
and its blobs, and a conformance test must cover it.

1. Delete the document's units from every backend, by filter.
2. Delete the document's original files. If another live document holds the same bytes, deleting the
   file would break that document, and keeping it would leave the content in place. So the purge is
   refused by default: it names the other document(s) and the shared file, and goes ahead only on an
   explicit "purge both" (`include_duplicates=True`).
3. Erase the metadata rows: `doc_id`, title, number, labels, change notes, source URIs, content ids,
   unit records and near-duplicate signatures. The creator and approver fields stay: hosts store opaque
   user ids there (see `actor` below), and the same values are in the append-only log. Erasing an actor,
   that is one person's user id across documents and the log, is post-MVP.
4. Destroy the per-document salt.
5. Append a content-free tombstone event (`doc.purged`) containing only `doc_key`, counts, a reason code
   and the actor.

The hash chain stays verifiable after a purge because events never contain content-bearing strings:

- They reference documents by `doc_key`, an opaque random key.
- They carry metadata only as salted digests (SHA-256 of the per-document salt plus the value). While
  the salt exists, the digests detect edits of the metadata tables. Once the salt is destroyed, the
  digests can no longer be linked to the erased values.

### As implemented (M4)

- `purge(namespace, doc_id, stores, reason=...)` deletes the document's points from every store given
  (the stores that hold its units must be among them), checks that none is left, deletes its original
  files, erases its rows, and appends the tombstone. The report lists the deleted point ids, so the host
  can delete what it derived from them, for example page images.
- **Shared original files** (step 2). The purge raises `SharedContent`. Its fields `documents` (the
  other documents' namespace and id) and `rev_ids` (the shared, blocked files) give the details, and
  so does its message (added at the start of M5). `include_duplicates=True` purges them in the same
  call, each with its own tombstone; the report then lists the shared files in `shared_files`.
- **Reason codes, not text.** `reason` must be a short code such as `erasure-request`: free text could
  carry personal data into the permanent log.
- **Creators and approvers** stay as opaque user ids (step 3).
- **Crash safety.** A `pending_ops` row is stored before the stores are touched. `recover()` finishes an
  interrupted purge, never undoes it: for an erasure, finishing is the safe direction. The tombstone is
  then marked `recovered`. A test crashes a purge part-way and checks this.
- **Evidence.** A conformance scenario purges a document on every backend and checks that no point of
  it is left and that other documents are untouched. A unit test checks that a dump of the registry
  database no longer contains the document's id or labels, and that the log still verifies.

Residual risk, which must be documented for users:

- **Deleted data can linger in storage files until they are compacted.**
  - Qdrant marks deleted points and keeps them in its write-ahead log and in segments that are not yet
    optimised, until it compacts them.
  - The registry's SQLite file keeps old pages in its write-ahead log and on its free list until a
    checkpoint and a `VACUUM`.
  - revcite does not force either today. Forcing a checkpoint, a `VACUUM` and Qdrant's optimiser after
    a purge is a possible follow-up.
- **Copies outside revcite are not touched:** backups, vector-store snapshots, and what the host
  derived from the document (page images, caches, logs of prompts and answers). The list of deleted
  point ids in the purge report is the hook for the host's own clean-up.
- The `actor` strings in events, and the creator and approver fields, are not erased. Hosts should use
  opaque user ids, not names or email addresses.

## Encryption and permissions

- No built-in encryption in the MVP.
- Recommend full-disk encryption (FileVault, LUKS, BitLocker), a registry folder with mode `0700`, and
  database and blobs readable only by the service account.
- A host whose services share data through a group may open the registry with `dir_mode` and
  `file_mode` instead ([ADR 0012](0012-host-integration-options.md)).
- A pluggable encrypting blob store can come later.

## Logging

The library logs ids and counts, never document text or metadata values.

## Disclosure

`SECURITY.md` (M5) gives a private contact for vulnerability reports and asks reporters not to open
public issues.

## Open questions

- ~~Should purge also offer to purge other documents that share the same bytes, in one call?~~ Closed
  on 3 December 2026: refuse by default, name the other documents and the shared file, and purge both
  only on an explicit request (`include_duplicates=True`).
- Is RFC 3161 timestamping of the head hash worth an optional extra after the MVP?
