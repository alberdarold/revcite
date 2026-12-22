# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow semantic versioning; before 1.0, a
minor version may break the API.

## [Unreleased]

### Added (options for hosts, ADR 0012)
- `Registry.open(dir_mode=, file_mode=)`: permissions for a registry shared by the users of one group, for
  example `dir_mode=0o2770, file_mode=0o660`. Folders, blobs and the database created from then on get them,
  whatever the umask. Without them a new registry is private, as before.
- `Registry.open(originals="none")`: `register()` and `begin()` hash the file and keep no copy;
  `Revision.blob_present` is false. The default `"keep"` is unchanged. `Registry.originals` tells which.
- `Registry.purge(on_shared="keep_content")`: erases one of several documents that hold the same bytes and
  keeps the shared original; `PurgeReport.kept_files` names it. The default still raises `SharedContent`.

### Changed
- A `doc_id` may be up to 4096 UTF-8 bytes (was 512), for hosts whose ids are folder paths.

## [0.1.0] - 2026-12-12

First public release. The sections below follow the milestones in which it was built.

### Known issues
- A review queue that nobody works leaves both documents in force; answers then say that two versions
  may be involved (`bench/REPORT-M6-FOLLOWUP.md`).
- The decision chain of `revcite-judge` only records. On development data 1 of 703 links it would have made
  was wrong, and one kind of error has no remedy yet (`bench/REPORT-M8-DEV.md`). No cloud model has been
  called for real.
- Windows and macOS are covered by CI only from this release on.

### Fixed (found by the first public CI run, 12 December 2026)
- Windows: `purge()`, `gc()` and `recover()` can delete the original files, which are write-protected. Before,
  they stopped with "Access is denied".
- Opening a registry while another process writes to it waits up to 5 seconds. Before, it could stop at once with
  "database is locked" when the file was not yet in write-ahead mode.

### Added (M8, decisions without a person, 12 December 2026)
- `revcite.deciding` (ADR 0010): `Answer`, `LinkBasis`, `LinkDecision`, `LinkDecisionRecord`,
  `link_basis()`, `blockers()` and `doubts()`. revcite still contains no model and asks none.
- `Registry.record_decision()` keeps a decider's answer and changes nothing.
  `Registry.apply_decision()` links the pair, closes it as different or leaves it alone. It refuses
  an older or equal revision code, an unknown order without a newer code, and a document that is
  not in force (`DecisionRefused`), and a pair that changed since it was judged (`StaleDecision`).
- `Registry.reopen_link()`, the way back from a decider's "different", and
  `Registry.link_decisions()`.
- `Disclosure.automatic` and `Disclosure.automatic_text()`: links made without a person, apart
  from the pending pairs. `flagged` and `text()` are unchanged.
- Link labels may say `reopen`. `revcite-judge` does not train on them.
- `revcite-judge`, the model gate (ADR 0011): `revcite_judge.settings`, `models` and `providers`. One
  local and one cloud slot; OpenVINO, OpenAI-compatible servers, Google, Anthropic, or a function of the
  host. The cloud is off by default. Vendor packages are the extras `[openai]`, `[google]`, `[anthropic]`.
- `revcite-judge`, the decision chain in record mode: `revcite_judge.chain.decide_links()`. It stores
  what it would decide and changes nothing. `mode = "auto"` is refused.
- `revcite-judge`: two documents that state different part numbers of a series are never linked or closed
  without a person (reason `part-numbers-differ`), and no model is asked about them.
- `revcite-judge`: `min_confidence` in `[decide]` and `[decide.cloud]`, off by default. A `revision` below
  it, or without a confidence, is unsure.
- `revcite-judge`: the chain asks with prompt `p2`. Known gap: it may link a reworded copy of a document that is
  filed as a document of its own. A prompt that names summaries (`p3`) did not help and is not used.
- `revcite-judge check` tries the configured models on a made-up pair. `revcite-judge report` lists what
  would have been linked and closed.

### Fixed (M8, 12 December 2026)
- `recover()` no longer takes the credit for a link it finishes after a crash: the link, the label
  and the event keep the name of whoever decided. An undo without an `actor` no longer leaves the
  confirmer's name on the link.
- An unknown batch order is recorded for every pair (`CandidateEvidence.order`, reason
  `batch-order-unknown`), not only when a rule for an automatic link is met.
- `verify_log(deep=True)` also checks the links table: state, who decided, the ended revision and
  the evidence. An edit by hand is reported.
- Registries written before schema version 4 open again. They were migrated and then refused,
  because they name the text fingerprint used at that time. Texts registered then are not compared
  with new ones; new revisions get the current fingerprint.
- A schema migration runs in one transaction, and two processes may open an old registry at once.

### Changed (M8)
- `revcite-judge`: deciders are named `chain/2:...`, with the least confidence if one is set. Answers
  recorded by `chain/1` are asked again. `revcite-judge report` says if it shows answers of an earlier setup.
- Registry schema version 5. Older registries (versions 1 to 4) are migrated when opened; an older
  revcite refuses a version 5 file. `Link.origin` says whether a rule, a model or a person decided.
- `bench/REPORT-M8-DEV.md`: what the decision chain got right and wrong on development data.

### Added (M7, judges for the review queue)
- `revcite.judging`: a small, model-free interface for judges of pending links (ADR 0009).
- `addons/revcite-judge` (separate package, not on PyPI yet): judges that order the review queue and
  suggest a verdict, from simple scores to a local language model. They never link.
- `bench/PREREGISTRATION-M7.md` and `bench/REPORT-M7.md`: the registered test of the local model.

### Fixed (M7)
- `revcite-judge`: the OpenVINO backend now asks for the log-probability of the answer. Before, every
  answer had a confidence of 1.0.

### Added (publication)
- Public README with the problem, audience, comparison and benchmark summary; `docs/guide.md`
  (the user guide, moved out of the README); logo, banner and social preview in `docs/assets/`.
- GitHub automation: CI on Linux, macOS and Windows with Python 3.11 to 3.13, a conformance job
  against a Qdrant v1.20.3 server, a package build and smoke test; a release workflow with PyPI
  Trusted Publishing and attestations; OpenSSF Scorecard; CodeQL; Dependabot; issue and pull
  request templates; `CODEOWNERS`.
- `CITATION.cff`, `.editorconfig`, `.pre-commit-config.yaml`.
- The comparison in the README names the nearest projects: clamp-rag, kbvc and ragversion.
- The source distribution holds everything its tests need. CI also tries Python 3.14 and 3.15, which are
  not supported yet.
- `revcite-judge` ships `py.typed`, so type checkers use its annotations.

### Changed (after the M6 review, 4 December 2026)
- **Breaking:** automatic links are off by default. `Registry.plan()`, `Registry.plan_batch()` and
  `detect.decide()` take `auto_link=False` unless the host passes `auto_link=True`; a file that
  meets a link rule is then `unsure`, with a pending link (reason `auto-link-off`). M6's
  pre-registered benchmark killed automatic linking (2 false links in 212, limit 0.5%), and its
  rule 1 says that everything uncertain then goes to `unsure`.
- CLI: `revcite plan` and `revcite register` take `--auto-link`.
- `bench/`: the M6 systems pass `auto_link=True` explicitly, so the registered runs reproduce.

### Added (after the M6 review)
- `bench/m6_followup.py`, `bench/PLAN-M6-FOLLOWUP.md` and `bench/REPORT-M6-FOLLOWUP.md`: a
  post-hoc run of D4 with automatic links off on the M6 test split. It counts automatic links
  apart from files filed by a known id.

### Added (M6, revision detection)
- Revision detection in `Registry.plan()` (ADR 0007), in layers:
  - L0: same bytes, or the same words in other bytes;
  - L1: `source_id`;
  - L2: `identifiers`, with `extract_identifiers()` for header text;
  - L3: a text fingerprint;
  - L4: two-way vector overlap through an `OverlapProbe`.
  - Outcomes: `Plan.outcome` (`new_revision`, `duplicate`, `new_document`, `unsure`), with
    `Plan.links` and `Plan.evidence`. Switches: `detect=False`, `auto_link` (off by default since
    the M6 review).
- Links between documents: an automatic link ends the older document's revision through the
  scheduled switch. `Registry.links()`, `link()`, `pending_links()`, `confirm_link()`,
  `reject_link()`, `undo_link()`, `link_labels()`, `export_link_labels()`.
- `Registry.disclose()`, with `Disclosure`, `CitationMark`, `PendingPair`, `DocRef`,
  `disclosure_text()`, and `CitationCheck.current_doc_id`.
- `Registry.plan_batch()` with `BatchFile` and `BatchStep`: night batches in an order that does
  not depend on the input order.
- `DetectorConfig`, holding the thresholds calibrated on synthetic data. `MemoryProbe`, and
  `revcite.adapters.qdrant.QdrantProbe` (one batched call per document).
- Payload fields `rc_cur_from` and `rc_cur_to`, `filters.in_force_now()` and
  `Registry.filter(fast=True)` (ADR 0008, proposed).
- `PurgeReport.links` and `PurgeReport.still_superseded`.
- `bench/`: the M6 harness (`m6_data`, `m6_systems`, `m6_eval`, `m6_calibrate`, `m6_run`,
  `m6_speed`, `m6_versionqa`) and `PREREGISTRATION-M6.md`.

### Changed (M6)
- `neardup`: one-permutation hashing over word 5-shingles (`oph-v1-w5-b128-l64x2`), about 0.2 ms
  per page instead of 5.6 ms. It also estimates containment and hashes the words. Signatures of
  `minhash-v1` are no longer compared.
- Schema version 4 (migrated in place): identities, links, link labels, fingerprint columns, a
  file-name base column, link operations.
- **Breaking:** `Decision.POSSIBLE_REVISION_OF` is replaced by `Decision.UNSURE`; an unsure file
  registers without `confirm=True`. `Registry.open(near_dup_threshold=...)` is replaced by
  `detector=DetectorConfig(...)`.

### Added (M5, benchmark and release documents)
- `bench/`: the benchmark harness (synthetic engineering specifications with exact ground truth; six
  systems; scenarios S1-S8; filter latency and update time on a Qdrant server over gRPC), its
  pre-registration, and `bench/REPORT.md` from the registered run, with a dated addendum.
- `bench/explore_current_filter.py`: an exploratory measurement of a two-condition "current" filter.
- `docs/api.md`, generated by `tools/api_doc.py`; a test keeps it current.
- `CONTRIBUTING.md` (DCO), `SECURITY.md`, `GOVERNANCE.md`.
- `SharedContent.documents` and `SharedContent.rev_ids`; `PurgeReport.shared_files`.
- `diff()` reports moved units (`moved`).

### Fixed (M5)
- `diff()` paired a moved unit with an unrelated changed one; moves are now matched first, and
  similarity ignores whitespace.

### Changed (M5)
- mypy also checks `bench/`.

### Added (M4, lifecycle, retention, change layer, register)
- `Registry.withdraw()` (now, backdated or future; `cancel_scheduled=True`) and `Registry.cancel()`,
  recorded in the registry first and switched in every store at T; undone on a store failure;
  finished or undone by `recover()`. `Registry.pending_operations()`.
- `Registry.purge()`: deletes a document's units in every store, its original files and its
  metadata, keeps a content-free tombstone, refuses shared original files unless
  `include_duplicates=True`, and reports the deleted point ids. Error `SharedContent`.
- `Registry.gc()`: keep all (default), `keep_last`, `keep_days`, `delete_on_supersede` stores and
  orphan original files; dry run by default, equal to the real run.
- `Registry.diff()` with `Diff`, `UnitChange`, `PageChange`, `TextEdit`, `UnitRef`: Myers alignment
  by unit hash, page changes, word-level text diffs from host texts, summarizer callback.
- `Registry.register_export()`: CSV, JSON and W3C PROV-JSON. CLI: `revcite export`.
- `parse_label()` and `LabelInfo`; `Plan.label_hint`; name-based `possible_revision_of` suggestions;
  the CLI's `plan` shows them.
- `Citation.doc_key`, so `check()` reports purged documents.
- Schema version 3 (`pending_ops`), migrated in place from versions 1 and 2.
- `bench/visual_storage.py`; ADR 0006.
- Development dependency: `prov` (the reference PROV implementation), for the export tests.

### Changed (M4)
- `RecoveryReport` gains `operations` and `operations_undone`.
- The log replay also checks `retired_at`.

### Added (M3, retrieval filters and citations)
- `Registry.filter()` returning a `RevisionFilter`: current, as of a date in valid or recorded time,
  or one revision by label or number; optional namespace and document scopes.
- `Registry.pin()`, `Registry.check()` and `Registry.check_all()`, with `Citation` (dict and URI
  forms), `CitationCheck` and `CitationStatus`.
- `revcite.adapters.qdrant.combine()`: ANDs revcite's filter with the host's own Qdrant filter.
- In the filter language: `In`, `NOTHING`, `documents()` and `same_revision_as()`.
- `Locator.from_dict()` and `Locator.to_dict()`.
- `examples/versioned_qa.py`, an offline walk-through (Qdrant local mode, stand-in embeddings), and
  its test.
- Conformance scenarios for the filters, on the in-memory store and Qdrant local mode.

### Changed (M3)
- `Locator` rejects negative row numbers.
- mypy also checks `examples/`.

### Added (M2, safe replace and Qdrant adapter)
- `Registry.begin()` and `Transaction` (`unit_payload()`, `commit()`, `abort()`, `renew()`): new
  revisions are written invisible and switched at a scheduled time T (B then A on every store).
  Failures are undone in the opposite order; an interrupted undo is persisted (`undoing`) and
  finished by `recover()`.
- `Registry.recover()`: rolls planned switches forward, aborts abandoned writes, deletes orphan units
  and applies retention. `Registry.pending_switches()`.
- `Registry.adopt()`: makes points a host already indexed into revision 1 without re-embedding.
- Per-document leases (`ReplaceInProgress`, `LeaseLost`); retention per store (`keep`,
  `delete_on_supersede`).
- Units with deterministic UUIDv8 point ids (`Locator`, `unit_id`) and flat `rc_*` payload fields.
- A filter language (`revcite.filters`) expressing the ADR 0003 predicate.
- Adapters: `MemoryAdapter`, and `QdrantAdapter` (extra `revcite[qdrant]`; dense, sparse,
  multi-vector).
- Schema version 2 (leases, switches, units, backend_units) with migration from version 1.
- The shared conformance suite with failure injection (`tests/test_conformance.py`), and
  `bench/switch_latency.py`.

### Added (M1, core registry)
- `Registry.open()`: a registry folder with `registry.sqlite` (WAL mode) and a `blobs/` store.
- `Registry.plan()`: decisions `identical`, `duplicate_of`, `new_document`, `new_revision` and
  `possible_revision_of` (MinHash suggestions from host-supplied text; suggestions only).
- `Registry.register()`: registry-only releases with effective dates, under the bitemporal release
  rules of ADR 0003 (frozen past).
- `Registry.resolve()` (current, as of valid time, as of recorded time), `status()`, `now()`.
- Content-addressed, write-once blob store.
- Append-only, hash-chained event log with `log()`, `head()` and `verify_log()`, including a
  deep replay that checks the tables against the log.
- `RegistryStore` protocol with a SQLite implementation.
- CLI: `revcite plan`, `register`, `revisions`, `log [--verify]`.
- Project tooling: hatchling build, uv lock, ruff, mypy `--strict`, pytest with hypothesis, coverage
  gate 95%. Apache-2.0 `LICENSE`, `NOTICE`, `AUTHORS`.

### Changed
- ADRs 0001–0004 accepted. ADR 0001: `index_state` replaces the boolean `indexed`; recorded time
  and read-your-writes rules added.

### Added (M0, research and specification)
- Prior-art check with overlap scores and name check (`docs/research/prior-art.md`).
- Verified reference list (`docs/research/references.md`).
- ADR 0001 data model, ADR 0002 safe-replace protocol, ADR 0003 filter semantics, ADR 0004 licence,
  ADR 0005 security and privacy.
- Benchmark plan (`docs/bench/plan.md`).
- Research scripts and a raw data snapshot (2 December 2026), not part of the public repository.
