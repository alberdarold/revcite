# ADR 0007: Revision detection, the unsure state and the review queue

- Status: Proposed (M6, 3 December 2026).
- Implemented in M6: `Registry.plan()`, `plan_batch()`, links and the review queue, `disclose()`.
  Measured by the pre-registered M6 benchmark (`bench/PREREGISTRATION-M6.md`,
  `bench/REPORT-M6.md`).
- Changed after the owner's review (4 December 2026): **automatic links are off by default**
  (`auto_link=False`), as rule 1 of the pre-registration requires after its kill. The rules below
  still decide which candidate a pending link points to, and they link automatically only for a
  host that passes `auto_link=True`.

## Context

The owner ingests documents in a night batch, with no person in the loop. Some revisions arrive
under a new file name or title. Before M6, a renamed revision became a new document and the old
revision stayed in force, so answers could be stale or mix two revisions.

Terms used below:

- **Link:** a record that a newer document continues an older one.
- **Automatic link:** a link revcite makes by itself, without a reviewer.
- **False link:** an automatic link between two different documents. It hides a live document
  behind another one. This is the worst failure.
- **Missed link:** a revision filed as a new document. Both revisions stay in force, so answers
  can be stale or mixed. Less harmful, but common.
- **Unsure:** revcite cannot decide. The file becomes a document of its own, with a *pending* link
  to the candidate. A reviewer may decide later; nothing waits for one.

M5 never tested detection: its harness planned without text and accepted the first file-name
hint. The research note of 3 December 2026 (`stages/01_research/output/`, outside this repository)
found these points:

- Production RAG stacks key on a stable source id and do not group renamed files.
- Record linkage has used two thresholds since Fellegi and Sunter (1969): link, possible link
  reviewed later, non-link.
- One preprint (GVD, arXiv 2609.17696, private corpus) reports text-only methods at F1 0.62 to
  0.70 for "same version family?", and two-way chunk coverage at 0.97.

These are hints, not evidence for our documents. The papers were not re-read for this ADR.

## Decision

### 1. Layers, cheapest and most certain first

`plan(namespace, doc_id, source, *, text, identifiers, source_id, vectors, probe, ...)` stays pure:
it writes nothing. For an unknown `doc_id` it gathers evidence in five layers. The host supplies
the extracted text, the chunk vectors and the probe. revcite never opens a store connection,
never extracts text and never embeds anything.

| Layer | What | Cost |
|---|---|---|
| L0 | Same bytes (SHA-256) or the same words (a hash of the case-folded word sequence): `duplicate` | one index lookup |
| L1 | The host's `source_id` (a Drive file id, a document-management id) equals the id of a document in force | one index lookup |
| L2 | The document number and revision code (`identifiers`, or `extract_identifiers()` on the header text). Optional XMP ids are supporting evidence only | one index lookup |
| L3 | Text fingerprint: one-permutation hashing over word 3-shingles (`neardup`, about 0.2 ms per page). Estimated Jaccard similarity, and containment both ways. The score is two-way containment: the smaller of "share of the new text in the old" and the reverse | banded lookup, then signature comparison |
| L4 | Vector overlap grouped by document. Up to 32 of the new document's chunks, spread over it, go to the host's store in one batched query, filtered to units in force in the namespace. Forward coverage is the share of sampled chunks with a neighbour above a cosine cutoff in a candidate. Reverse coverage is the share of the candidate's chunks matched, estimated as matched units × chunks / (candidate units × sample). The score is the smaller of the two | one store round trip |

- **File names** are a hint only. A document whose id has the same base (labels parser) is a
  candidate, and a name alone makes a file `unsure` at most. A name never makes a link and never
  lowers a threshold.
- **Source ids and `doc_id`.** `doc_id` is the host's name for a document, for example a path.
  `source_id` is the source system's stable id for the same file. A host that uses the source id
  as `doc_id` needs no L1. A file whose `doc_id` is known is a new revision of that document,
  whatever its source id; a different source id only adds a warning.

### 2. Four outcomes

`Plan.outcome` is one of `new_revision`, `duplicate`, `new_document` and `unsure`.
`Plan.decision` keeps the detail:

| `decision` | `outcome` | Meaning |
|---|---|---|
| `identical` | `duplicate` | Same `doc_id`, same bytes as the revision in force. Nothing to do |
| `duplicate_of` | `duplicate` | Same bytes or the same words as another revision. Registering needs `confirm=True` |
| `new_revision` | `new_revision` | Either a known `doc_id`, or an automatic link to another document (`Plan.auto_link`) |
| `new_document` | `new_document` | Nothing close |
| `unsure` | `unsure` | Pending links to the flagged candidates (`Plan.links`) |

M1's `possible_revision_of` is removed; `unsure` replaces it. This is a breaking change, allowed
before the first release.

### 3. When revcite links by itself

A candidate is a document whose revision is in force now. Each candidate meets at most one rule:

- **(a) source id:** L1 agrees.
- **(b) identifier:** same document number; no older or same revision code with different
  content; and the content reaches a low floor (L3 at least `identifier_text_floor`, or calibrated
  L4 at least `identifier_vector_floor`).
- **(c) content:** no document-number pair at all, because the number is absent on at least one
  side. L3 reaches `text_high` and calibrated L4 reaches `vector_high`. Without usable vectors,
  L3 alone must reach `text_only_high`, which can be switched off (2.0).

The file links automatically only when exactly one candidate meets a rule and no other candidate
is close. "Close" depends on the rule:

- **Content rule:** another candidate meets a rule too, or scores within `close_margin` of the
  best without a conflicting number.
- **Identifier rule:** another candidate shares the number.
- **Source-id rule:** another candidate shares the source id.

A candidate is **flagged** when any of these holds: L3 reaches `text_low`; L4 reaches `vector_low`
(even without calibration); the number agrees; the XMP id agrees; or the file name looks alike.
A file with flagged candidates but no automatic link is `unsure`, and its evidence says why:
`middle-band`, `identifier-conflict`, `close-candidates`, `older-revision-code`, `name-only`,
`candidate-busy`, `vectors-uncalibrated`, `batch-order-unknown` or `auto-link-off`.

Two more rules:

- A candidate with a scheduled revision, a scheduled end, or a change in progress
  (`candidate-busy`) never links automatically.
- **Vector thresholds belong to one embedding model.** `DetectorConfig.embedding_model` names the
  model they were calibrated for, and `OverlapProbe.model` names the model of the vectors. When
  they differ, L4 can flag but never supports a link. The shipped defaults are calibrated for the
  benchmark's lexical embedder, so in production L4 only flags until the host recalibrates.

### 4. Evidence

Every plan carries `Plan.evidence`:

- the layers that fired;
- the rule, or the reasons for `unsure`;
- for each flagged candidate: the scores (Jaccard, both containments, both coverages) and the
  identifier relations (`agree`, `conflict`, `absent`; revision `newer`, `same`, `older`);
- the thresholds, the detector version (`detect-v1`) and the fingerprint version.

It goes to two places:

- **The `links` table**, in full, including the candidate's document id. It is erased on purge.
- **The audit log**, content-free, in the `rev.begin` or `rev.registered` event and in
  `link.created`. Candidates appear by opaque key only, and identifier values never appear.

### 5. The data model: a link edge, not a merged document

**Chosen:** the newer file stays a document of its own (its own key, revisions and point ids).
A `links` row holds:

- the newer and older document;
- the state: `auto`, `confirmed`, `pending` or `rejected`;
- times, the deciding actor, a reason code and the detector version;
- the evidence;
- the older revision's validity fields **before and after** the link.

An `auto` or `confirmed` link ends the older document's revision in force where the newer
document's first revision begins.

- **Automatic links** use the M2 switch, with the predecessor in another document
  (`SwitchPlan.pred_doc_key`). B ends the older revision at T, then A starts the new one at T, in
  every store, so a reader never sees both and never sees neither (conformance:
  `test_an_automatic_link_never_shows_two_documents_or_none`). While it writes, the switch holds
  a lease on both documents.
- **A confirmation** (`confirm_link`) uses the M4 operation machinery. A pending operation `link`
  ends the older revision at T with reason `superseded`. A store failure undoes it, and
  `recover()` finishes it.
- **A chain** of continued documents behaves as one: only the newest has a revision in force. A
  file under the id of an older member is filed under the newest (`Plan.requested_doc_id` keeps
  the id asked for), and a citation of an older member reports the revision in force in the
  newest (`CitationCheck.current_doc_id`).

**Undo** (`undo_link`) is a pending operation `unlink`. The older revision gets its end back
(`END` or a scheduled end), recorded at the undo's switch time T2, with `valid_to_prev` set to the
link's boundary T1. The newer document stays as it is.

- **Exact for current and as-of-valid-time queries.** After the undo, both give exactly what a
  registry that never linked would give (`test_undo_restores_the_state_of_a_registry_that_never_linked`).
- **An exception to the frozen-past rule** of ADR 0003. The undo changes a boundary that has
  passed, because the link was wrong.
  - Consequence: an as-of-recorded-time query over the link window [T1, T2) still reproduces
    what revcite showed then (only the newer document), but only until the older revision's end
    changes again. After that, the previous-value field no longer holds T1.
  - The audit log keeps the full history.
  - An undo is refused when the older revision changed after the link (`HistoryConflict`).

**Alternative A, rejected: link as a revision of the existing document.** The file would become
revision n+1 of the older document. Undo would then need all of this:

- splitting the revision into a document of its own;
- giving its units new point ids, or rewriting `rc_doc` and `rc_seq` on every unit (point ids are
  a function of document and revision, ADR 0001);
- moving registry rows and blob references, plus every later revision filed after the link;
- restoring the predecessor, as in B.

A needs everything B needs, and more.

### 6. Unsure files and disclosure

An `unsure` file is registered as its own document, so it is searchable and nothing is lost. It
gets one `pending` link per flagged candidate, with the evidence. A pending link changes nothing
in the stores: both documents stay in force.

- `Registry.disclose(citations)` marks each citation whose document has a pending link, with the
  other document and its revision in force.
- `Disclosure.text()` builds a sentence such as: "This answer may involve two versions of one
  document: A (Rev.B) and B (revision 1). They are not yet confirmed as one document; check which
  one is in force."
- No host or UI code lives in revcite.

### 7. The review queue

- `pending_links(namespace)` lists pending links, oldest first, with their evidence. Links whose
  newer document was never released are left out.
- Decisions: `confirm_link(link_id, stores)`, `reject_link(link_id, reason=code)` and
  `undo_link(link_id, stores, reason=code)`.
- Each decision goes to the log (`link.confirmed`, `link.rejected`, `link.undone`) and becomes a
  label: content-free features, the state before, the actor and the time.
- `export_link_labels("csv"|"json")` writes one row per decision for recalibration.
- There are no notifications and no timers. A pending link that nobody decides stays pending and
  costs nothing.
- An aborted first revision voids its links (`rejected`, reason `aborted`).

### 8. Night batches

`plan_batch(namespace, files)` yields one plan at a time. The host registers each plan before
asking for the next, so revisions A, B and C of one document in one batch become a chain.

- **Groups.** Files that look related form a group: same id, source id, document number, bytes or
  words, or a fingerprint bucket with two-way containment at least `text_low`.
- **Order inside a group:**
  - by revision code, when every file carries a comparable code under one document number;
  - else by the files' `modified_at` hints, when every file has a distinct one;
  - else the order is unknown. A link between two files of the group then stays pending
    (`batch-order-unknown`), and two files under one id get a warning.
- File names never decide the order. Byte-identical files are ordered by content hash, then id.
- The groups, their order and so the plans do not depend on the order of the input list. A
  property test checks this on random permutations.

### 9. Thresholds

- **Two thresholds per layer:** a high one to link and a low one to flag. Both are chosen on
  labelled pairs from a calibration split only, by a procedure fixed before the test run
  (`bench/m6_calibrate.py`):
  - high thresholds: no calibration negative may pass, then a margin of 0.02 is added;
  - low thresholds: 99.5% of positives must be flagged.
- The defaults in `DetectorConfig` are those values, frozen in `bench/PREREGISTRATION-M6.md`.
- Every decision records the detector version and the thresholds. A change of a rule or a default
  needs a new detector version.
- Hosts recalibrate with their reviewers' labels. The vector thresholds in particular hold only
  for the model they were calibrated with (section 3).

### 10. Threat model

Attack: an attacker uploads a crafted file. It copies a target document's text and header, plus
malicious changes, so that rule (b) or (c) links it automatically and it replaces the target in
answers.

- **revcite links nothing automatically by default** (since the M6 review). Every would-be link
  is pending: both documents stay in force, answers disclose the pair, and a reviewer decides.
- **A host that passes `auto_link=True` should do so only for a trusted batch.** The host decides
  what counts as trusted.
- A `source_id` is only as trustworthy as the host's integration with the source system.
- Identifiers and text can be forged; they are evidence, not authority.

### 11. Privacy and erasure

Purge (ADR 0005) also erases these:

- the document's identities (source id, number, revision code, XMP ids);
- its fingerprints;
- the evidence of every link that touches it;
- the labels of those links.

What stays:

- the link rows, content-free: keys, state, times and the older revision's validity fields. So
  `undo_link` still works after the newer document was purged;
- the log events: opaque keys, scores, relations and reason codes.

Pending links of a purged document become `rejected` (reason `purged`). A purge never changes
another document's visibility. `PurgeReport.still_superseded` names the documents a link from the
purged document had ended, so the host can undo those links.

### 12. Performance contract

These absolute limits replace M5's relative rule. They cover revcite's own work, not the host's
text extraction, embedding or store writes:

- **Detection overhead per page:** median at most 10 ms, 95th percentile at most 25 ms, on 20-page
  and 200-page documents, with 1,000 and 10,000 live documents.
- **`plan()` for a 200-page document against 10,000 live documents:** at most 500 ms at the 95th
  percentile.
- **Probe round trips per document:** at most 4. The Qdrant probe makes one.
- **Added latency of the version filter on a 100,000-unit collection:** median at most +3 ms, 95th
  percentile at most +10 ms.

## Result in M6

The pre-registered benchmark (`bench/REPORT-M6.md`) ran on synthetic data with a lexical embedder:

- **Automatic linking: killed by the rule.** There were 2 false links in 212. Both were siblings
  that kept their template's document number, linked by the identifier rule. Since the owner's
  review (4 December), `auto_link=False` is the default.
- **Detection kept almost every renamed revision visible:**
  - silent misses: 0.5%;
  - flagged recall: 98.3% (99.5% without a harness artifact).
  - But it linked only about half of the revisions with small and medium edits automatically, so
    the "worth keeping" rule failed.
- **Answers:** over all answers, D4 was stale in 3.4% and mixed two revisions in 22.0%, against
  6.6% and 43.0% with the document id alone. Only the answers without a disclosure fell to 0.0%
  and 0.5%. The pending pairs are disclosed in about 59% of answers when nobody reviews.
- **Automatic links off** (follow-up run after the review, post-hoc, `bench/REPORT-M6-FOLLOWUP.md`):
  - the queue grows to 54% of the files arriving under a new id;
  - over all answers, 6.1% are stale and 40.1% mixed, close to the document id alone;
  - 76% of answers carry a disclosure, and no stale or mixed answer goes undisclosed.
  - Without a way to work the queue, this setting is safe but mostly adds disclosures.
- **Speed limits held,** with a wide margin.

## Alternatives considered

- **Link as a revision of the existing document** (section 5): rejected, because it is hard to
  undo.
- **Text fingerprint only:** cheap and explainable, but weak on heavily edited revisions (GVD's
  report, and measured as D2 in M6). It is kept as a fast candidate search and a score.
- **One embedding cosine per document:** confuses sibling documents built from one template. Not a
  decider.
- **An LLM judge for unsure pairs, at night, on the host side:** plausible, untested. revcite stays
  model-free; a host-side judge could resolve the queue (question for M7).
- **A trained text-similarity model (RETSim) for L4:** strong in GVD's report, but it needs a
  model download, and its repository is archived. A question for the owner.
- **Fully manual or real-time confirmation:** rejected by the owner (night ingestion).

## Consequences

- By default (since the M6 review), a renamed revision with a readable document number, or with
  very similar content, gets a pending link: both revisions stay in force and answers disclose
  the pair. With `auto_link=True` it continues its document automatically, so answers stop mixing
  the two revisions, at the risk of false links measured in M6.
- Everything uncertain stays visible and disclosed. The review queue grows with the unsure rate,
  which the M6 report measures.
- Sibling documents from one template, without readable numbers, are indistinguishable from small
  revisions by content. They go to the queue, or, if thresholds are set too low, become false
  links. Calibration decides, and a host should recalibrate.
- `possible_revision_of` and `Registry.open(near_dup_threshold=...)` are gone (breaking, before
  release). Schema version 4: identities, links, labels and fingerprint columns.

## Open questions

- Should a confirmation take effect at the switch time (now), or optionally be backdated to the
  newer document's start?
- Should `plan_batch` use partial time hints (some files with hints, some without) instead of
  declaring the order unknown?
- Should identifying terms that recur in a document (product names, part codes) count as
  evidence against siblings? Not attempted in M6.
