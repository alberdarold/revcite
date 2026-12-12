# Security policy

## Supported versions

revcite is alpha. Security fixes go into the latest release; older releases are not maintained.

## Reporting a vulnerability

Please report suspected vulnerabilities privately, never in a public issue or discussion.

- Preferred: GitHub's private vulnerability reporting
  ([Report a vulnerability](https://github.com/alberdarold/revcite/security/advisories/new)).
- Or by e-mail: **roldino97@gmail.com**.
- Include what you found, how to reproduce it, and what an attacker could do with it.
- We will confirm that we received the report, keep you informed, and agree on a disclosure date with
  you.

## What revcite protects, and what it does not

The threat model is [ADR 0005](docs/adr/0005-security.md). In short:

- **Integrity, not secrecy.** The audit log is append-only and hash-chained, and `verify_log()` checks
  the tables against it. This detects edits; it does not prevent someone with write access to the
  files from making them. Keep a copy of the head hash elsewhere (`verify_log(expected_head=...)`).
- **No built-in encryption.** Use full-disk encryption. Keep the registry folder at mode `0700`,
  readable only by the service account.
- **Access control belongs to the host.** revcite's filters are combined with the host's filters
  (logical AND) and never widen them.
- **Purge.** `purge()` removes a document's units, original files and metadata, and keeps a
  content-free tombstone. Copies can still linger:
  - in Qdrant's write-ahead log and segments that are not yet compacted;
  - in the registry's SQLite write-ahead log and free list, until a checkpoint and `VACUUM`;
  - in backups and snapshots;
  - in what the host derived from the document (page images, caches, prompt logs). The list of
    deleted point ids in the purge report is the hook for that clean-up.
- **Personal data in the log.** Actor, creator and approver fields are kept after a purge. Use opaque
  user ids there, never names or email addresses. Purge reasons are short codes, never free text.
- **Logging.** The library logs ids and counts, never document text or metadata values.

## Dependencies

The library itself uses the Python standard library only. The Qdrant adapter needs `qdrant-client`
(the `qdrant` extra). Development and benchmark tools have their own dependencies, pinned in `uv.lock`.
