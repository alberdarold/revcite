# ADR 0006: Change layer, register export and label hints

- Status: Accepted (3 December 2026, after the owner's review). Implemented in M4.
- Review notes:
  - The "never link automatically" rule holds in the code and the tests.
  - Deduplicating page vectors (keyed by content hash plus embedding model) is post-MVP.
  - Storage per page per revision is measured as an M5 metric.

## Context

The brief's M4 asks for:

- `diff()` at unit and page level, using unit hashes and a Myers diff for text units, with an optional
  summarizer callback;
- `register_export()` in CSV, JSON and PROV-JSON;
- a revision-label parser that suggests a match and displays the label, and never links documents by
  itself.

Two constraints shape all three. revcite stores no text, only locators and content hashes. And it
never decides on the host's behalf.

## Decision

### Change layer: `Registry.diff(namespace, doc_id, old, new, *, store, text, summarize)`

- **Units are aligned by content hash, not by position.** The two revisions' units are ordered by
  locator (page, chunk, sheet, rows) and their hash sequences are aligned with Myers' O(ND) algorithm
  (1986). A paragraph inserted on page 2 shows as one added unit, not as every later unit changed.
  - Common prefixes and suffixes are matched first.
  - Past 4,000 edits the middle is reported as replaced, which bounds the cost on unrelated files.
- **Changed, or removed plus added.** Within a block of removed and added units, a pair counts as
  *changed* when the two texts are at least half the same. Without texts, it counts as changed when
  both units are on the same page. Otherwise the pair is one removal and one addition. This came out
  of the golden-file review: pairing by position alone called an unrelated sentence on a new page a
  "change" of a removed one.
- **Pages.** A page is added, removed, changed (any unit on it changed) or unchanged.
- **Texts come from the host.** The callback `text(seq, locator)` returns a unit's text. Changed units
  then carry a word-level diff that keeps whitespace, so the runs join back into both texts.
- **Summaries come from the host.** The callback `summarize(diff)` may call a language model. revcite
  keeps nothing of it and makes no claim about it.
- Units without a hash never match. Registry-only and adopted revisions have no unit records, so they
  cannot be compared unit by unit (`ValueError`).

### Register export: `Registry.register_export("csv" | "json" | "prov-json", namespace=None)`

- One row per revision of every live document: identity, label, status now, validity, recorded and
  retired times, predecessor, content id, size, type, approval, creator, note, source, unit count and
  index state. Purged documents, revisions being written and aborted revisions are left out.
- **JSON** adds the registry id and the head of the log, so an exported register can be tied to a
  verified log (`verify_log(expected_head=...)`).
- **PROV-JSON** (W3C member submission, 2013) has these elements:
  - **Entities:** documents and revisions. A revision is a `specializationOf` its document and
    `wasDerivedFrom` its predecessor, with `prov:type prov:Revision`.
  - **Activities:** releases (`wasGeneratedBy`), withdrawals and cancellations. A superseded revision
    `wasInvalidatedBy` its successor's release.
  - **Agents:** creators (`wasAttributedTo`) and approvers (`wasAssociatedWith`, role
    `revcite:approver`), keyed by a hash of the name.
  - Identifiers use the opaque document key (`revcite:rev-<key>-<seq>`). Ids and names are attributes,
    so names with any characters stay valid qualified names.
- **Validation.**
  - The tests check the export against the submission's structure rules: declared prefixes,
    qualified names, typed values, and relations that name declared elements.
  - They also parse it with `prov`, the reference Python implementation by one of the submission's
    authors (a development dependency only), round-trip it, and render it as PROV-N.

### Label hints: `parse_label(name)` and `Plan.label_hint`

- **Recognised:** issue (`Issue 2`, `Iss. C`, `Ed. 2`, `Edizione 2`), revision (`Rev.B`, `Rev 1`,
  `REV05`, `Revision 3`, `Revisione 3`), version (`v1.2`), the ECSS issue letter
  (`ECSS-Q-ST-70-60C` is issue C), and dates (`2025-04-30`, `30April2025`, `12 marzo 2024`). Month
  names are recognised in English and Italian.
- **Boundaries.** Underscores count as separators, and only known file extensions are stripped (in
  the title `Pump manual Rev.C`, the `.C` is a label).
- **Document part.** What remains is the document part (`stem`), plus a normalised `base` for
  comparison.
- `plan()` puts the hint on the plan, and for an unknown document id it suggests documents whose id
  has the same `base` (decision `possible_revision_of`, which needs `confirm=True`). The label is
  never applied and documents are never linked automatically: a file name can be wrong.
- **Not attempted:** standards' edition years (`ISO 9001:2015`) and bare dates without separators
  (`20250430`) look too much like document numbers.

## Consequences

- `diff()` is only as good as the host's chunking: if a revision is re-chunked differently, most
  units change. The page view still shows where.
- The CSV columns and the PROV-JSON vocabulary become an interface once people build on them; they
  should be frozen with the public API.
- Name-based suggestions scan the documents of the namespace (or registry) on each `plan()` of an
  unknown id. That is fine for thousands of documents; a stored base column with an index would be
  needed for much larger registers.

## Alternatives considered

- `difflib.SequenceMatcher` (Ratcliff/Obershelp) instead of Myers: not minimal, and the brief names
  Myers.
- Diffing by locator only: every unit after an insertion would show as changed.
- Validating PROV-JSON with a JSON Schema: not pursued (no schema was searched for). Parsing with
  the reference implementation maps the document onto the PROV data model, which checks more than
  the JSON structure.

## Open questions

- Should `diff()` also accept two revisions of different documents (for example a renamed file before
  it is linked)? Not needed by the brief.
- Should the register export include purged documents as tombstone rows (key, namespace, dates)?
  Today they are left out.
