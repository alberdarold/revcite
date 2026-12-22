# ADR 0012: Options for hosts that run revcite inside a larger system

- Status: Proposed (22 December 2026). Accepted only after the owner's review.
- Amends [ADR 0005](0005-security.md) (permissions, step 2 of a purge). The first host is Noot8.

## Context

The first host to embed revcite, Noot8, runs on a device where several system users share data
through a group. Four things in 0.1.0 do not fit such a host:

- **Permissions.** Folders are created `0o700`, blobs `0o444`, and the database gets the process
  umask. A second user of the group cannot open the registry, purge a document or remove the folder
  when its owner deletes a collection.
- **Originals.** `register()` and `begin()` always store a copy of the file. A host that deletes its
  originals after indexing, or keeps them elsewhere, gets a new copy of every customer file.
- **Same bytes on purpose.** A host may index the same file under two paths (one file synced from
  two shares). `purge()` raises `SharedContent` and offers only to purge both documents.
- **Long ids.** A host whose document id is a folder path can exceed 512 bytes.

revcite never reads a stored original back: only `put`, `delete`, `ids` and `age_seconds` are used,
by registration, purge and `gc`. The flag `blob_present` already exists, for adopted revisions.

## Decision

1. **`Registry.open(..., dir_mode=None, file_mode=None)`.** With modes given, every folder, blob and
   the database created from then on get exactly those permissions, whatever the umask. Folders
   keep the setgid bit, so a group stays the owner. Blobs keep only the read bits of `file_mode`.
   Existing folders and files are left alone: they may belong to another user. Modes that lock the
   owner out or let "others" write are refused. Without modes, nothing changes.
2. **`Registry.open(..., originals="keep" | "none")`.** `"keep"` is the default and stays as it was.
   `"none"` hashes the file by streaming and stores nothing; the revision has `blob_present`
   false, as an adopted one does. The choice is per open, not stored: a host can stop keeping
   originals, and the files already stored stay until purge or `gc`.
3. **`purge(..., on_shared="raise" | "keep_content")`.** `"raise"` is the default and stays as it
   was. `"keep_content"` erases only the named document; an original file is deleted only when no
   other live document refers to it, and `PurgeReport.kept_files` names the ones kept. It cannot be
   combined with `include_duplicates`.
4. **`doc_id` up to 4096 UTF-8 bytes** (was 512). The id is never a file path (ADR 0005, T5).

## Consequences

- No schema change, no new dependency, and the defaults behave as in 0.1.0.
- ADR 0005's advice of a `0700` folder becomes the default rather than the only choice. A shared
  registry is only as private as its group.
- With `"none"`, revcite cannot give the original back. Nothing in revcite needs it; a host that
  does must keep originals itself.
- With `"keep_content"`, content of a purged document can stay in the registry when another
  document holds the same bytes. The host chose that: the other document is still in its index.
- Not verified: the two-user test runs only as root (on the Noot8 rig), so CI skips it.
