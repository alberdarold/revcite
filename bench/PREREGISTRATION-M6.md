# Pre-registration of the M6 benchmark run: is a new file a revision?

- Written and committed on 3 December 2026 in its own commit, before any run on the test split.
  The commit hash goes into the report.
- It fixes: the data, the splits, the systems, the metrics, the thresholds and how they were
  chosen, the limits and the decision rules.
- Nothing here changes after the run. Any later change gets its own dated addendum, and the
  registered verdict stands.
- Design: [ADR 0007](../docs/adr/0007-revision-detection.md) (detection, links, review queue) and
  [ADR 0008](../docs/adr/0008-in-force-now-filter.md) (the two-field filter).

## 1. The registered runs

Three commands, run in this order with the code as committed with this file, in the project's
virtual environment (`.venv`, not re-synced, so the development-only parquet reader stays):

| Command | What it measures | Writes |
|---|---|---|
| `.venv/bin/python bench/m6_speed.py --qdrant-url http://127.0.0.1:6333` | Speed on a Qdrant server | `bench/results/m6-speed.json` |
| `.venv/bin/python bench/m6_run.py` | Detection and answers on the test split, then the report with all verdicts | `bench/REPORT-M6.md`, `bench/results/m6-run.json` |
| `.venv/bin/python bench/m6_versionqa.py` | Secondary check on real text (section 9), not part of any verdict | `bench/results/m6-versionqa.json` |

- Test split: seed **20261204**, full size (`m6_data.Sizes()`).
- Calibration split: seed **20261205**, same size, generated separately: different documents and
  numbers.
- Qdrant: v1.20.3 (image `sha256:688a2aad…`), my own container `revcite-m6-qdrant`, started with
  `--pull=never` and stopped afterwards. One gRPC client for the whole run.

## 2. The data (`bench/m6_data.py`)

Synthetic engineering specifications. The generator's docstring holds every parameter; in short:

- **Documents:**
  - topics from six overlapping lexicons;
  - a header with a document number and revision code in one of five styles, one of them
    (`embedded`) unreadable for `extract_identifiers()`;
  - numbered sections, paragraphs, tables rendered as text;
  - requirement sentences carrying facts (a value with a unit);
  - a running header and a page footer on every page;
  - 5 to 200 pages at about 450 words per page: 60% have 5 to 12 pages, 25% 13 to 40, 12% 41 to
    100, 3% 101 to 200.
- **Chunks** (the units) hold about 150 words of one page.
- **Revisions** per family: 1 to 4.
- **Edit size**, measured as (words removed + words added) / (2 × old words): tiny under 2%,
  small 2 to 10%, medium 10 to 30%, large 30 to 60% and more. Intended mix: 25/30/30/15%. The
  bucket is the measured one.
- **Format noise** on 30% of revisions: hyphenation, ligatures, footer style, spacing, and OCR-style
  character errors at a rate drawn from 0.5 to 3%.
- **Renames:** 30% of revisions get a new file name and a new title. Of those, 30% print no
  identifier and 15% print a changed number. 5% of the other revisions change their number under
  the same name.
- **Labels in names:** 20% of families put the revision label in the file name, so every revision
  arrives under a new id.
- **Hard negatives:**

  | Kind | Groups | What |
  |---|---|---|
  | Siblings | 130 | 2 to 4 documents from one template, sharing 70 to 95% of the text; 5% keep the template's number by mistake |
  | Series | 40 | Part 1, 2 (and 3) sharing front matter |
  | Close numbers | 40 pairs | Numbers that differ only in the last digits, unrelated content |
  | Paraphrases | 40 pairs | Synonyms and reordered sentences, another number |
  | Same title | 40 pairs | Unrelated documents with the same title |

  In each group, the first document to arrive is a plain first upload; the first upload of every
  later member is a hard negative. Plus 80 solo families.
- **Duplicates:** byte-identical copies under new names (4% of files), text-identical re-exports
  with other bytes (3%), and re-uploads of the same file under the same name the next night (3%).
  A copy always arrives in a later night than its original.
- **Night batches** of 5 to 40 files in random order. A same-day chain of one family is kept in
  one night, so a night can exceed 40.
- **Time hints:** 85% of files carry a time hint (their release time); 15% carry none.
- **No source ids** in the corpus: the case of a host that ingests uploaded folders. L1 is covered by unit and
  conformance tests.
- **Embeddings:** `bench/embedder.py`, hashed words and character trigrams, 384 dimensions. It is
  not a trained model. Being lexical, it probably overstates agreement with the text fingerprint
  and understates robustness to paraphrase.

Corpus properties known before this registration: the test seed has 447 hard negatives (seen
while writing the generator; the generator was not changed afterwards to alter it); the
calibration seed has 446.

## 3. Calibration (on the calibration split only)

Procedure (`bench/m6_calibrate.py`, as committed):

1. Replay the calibration split through the oracle (true links), storing fingerprints and
   identifiers as every system does.
2. Before each detection case is registered, plan it with every threshold at zero and a cosine
   cutoff of zero, to collect every candidate the layers find. Keep the probe's raw neighbours.
3. A (file, candidate) pair is positive when the candidate is the file's own family.
4. Choose, in this order:
   - **Shingle size** from {3, 4, 5}: the one that lets the most content-rule positives pass a
     text-only threshold at which no negative passes.
   - **Lookup bands** from {64×2, 32×4, 16×8}: the fewest bands that find at least 99.5% of the
     positives above the text flag.
   - **Cosine cutoff** from {0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 0.97, 0.99}, together with the
     content rule's text and vector thresholds on a 0.01 grid: the setting that passes the most
     content-rule positives with no negative. The two thresholds then get a margin of 0.02.
   - **Text-only threshold:** the lowest value no content-rule negative reaches, plus 0.02.
   - **Identifier floors:** above every negative that shares the document number, plus 0.02, and
     at least 0.20.
   - **Low thresholds:** 99.5% of positives flagged by each layer.
   - **Close margin:** fixed at 0.10, not tuned.

Result, 187,502 pairs, 417 positive (every true revision had its family among the candidates):

| Setting | Value |
|---|---|
| Fingerprint (`neardup.VERSION`) | `oph-v1-w5-b128-l64x2`: 5-word shingles, 128 bins, 64 bands × 2 rows |
| Cosine cutoff (L4) | 0.95 |
| `text_low` / `text_high` / `text_only_high` | 0.37 / 0.62 / 0.94 |
| `vector_low` / `vector_high` | 0.18 / 0.91 |
| `identifier_text_floor` / `identifier_vector_floor` | 0.76 / 0.63 (5 calibration negatives shared a number) |
| `close_margin`, `sample`, `neighbours`, `max_candidates` | 0.10, 32, 16, 5 |
| Detector version | `detect-v1`; `embedding_model = "revcite-bench-hash-384"` |

These are revcite's `DetectorConfig()` defaults, committed before this file.

## 4. Systems

All systems run on one in-memory store with exact search (`bench/m6_systems.py`). The revcite
systems register each night in `plan_batch` order; the oracle uses the true order.

| Id | What |
|---|---|
| D0 | Document id only: `plan(detect=False)`. A renamed file is a new document; duplicates are registered |
| D1 | M5 behaviour: no detection; if the file name looks like an existing document's, the file is filed as that document's next revision (first candidate); duplicates are registered |
| D2 | Text fingerprint only (L3): `use_source_id`, `use_identifiers`, `use_vectors` off |
| D3 | L1, L2 and L3: `use_vectors` off |
| D4 | All layers with the probe: the system under test |
| D5 | Oracle: every revision filed under its family's document, in true order |
| F0 | M5's latest-only flag (B3), keyed by file id, for the filter comparison |

- **The host's behaviour for D2 to D4,** by outcome:
  - `duplicate`: not indexed;
  - `new_revision` (an automatic link): registered as its own document, linked;
  - `unsure`: registered as its own document with pending links. **Nobody reviews**: pending links
    stay pending;
  - `new_document`: registered.
- **Filters for the questions:**
  - D0 to D5 use `filter()` (F1, the full current filter of ADR 0003) and `filter(as_of=t)`;
  - D4 is asked the current questions a second time with `filter(fast=True)` (F2);
  - F0 uses `is_latest = 1`.

## 5. Metrics

### Detection

- **Detection cases** are fixed by the ground truth, the same for every system: every file whose
  document id differs from its family's previous file (first uploads, hard negatives, renamed
  revisions, revisions with the label in the name), plus every copy (bytes or text). Re-uploads
  and revisions under an unchanged id are not detection cases.
- **Truth:** `first upload`, `hard negative`, `revision`, `duplicate`.
- **Outcome per file:** `linked-right` (an automatic link to the file's own family, or filed under
  a document of its family), `linked-wrong`, `duplicate`, `new`, `unsure-right` (pending links
  include its family), `unsure-wrong`.
- **Measures:**
  - **Automatic links:** files with `linked-*`.
  - **False automatic links:** `linked-wrong`. This is the headline, with a 95% Wilson interval
    on false / automatic.
  - **Auto-link precision:** 1 − false / automatic.
  - **Auto-link recall:** `linked-right` revisions / revisions.
  - **Silent misses:** revisions with outcome `new` / revisions.
  - **Flagged recall:** revisions `linked-right` or `unsure-right` / revisions.
  - **Unsure rate:** unsure files / detection cases, and unsure revisions / revisions.
  - **Unsure precision:** `unsure-right` files that are revisions or duplicates / unsure files.
- **Breakdowns,** all reported: overall; by edit size (tiny, small, medium, large, and small plus
  medium together); by identifier condition; by how the name changed (renamed, label in the
  name); by format noise.
- **Identifier condition** of a revision, from `extract_identifiers()` on it and on its
  predecessor:
  - `present`: both have the same number;
  - `absent`: either has none;
  - `conflicting`: both have one, and they differ.

### Answers (retrieval level, no language model)

- **Questions** (`m6_eval.questions`, seed + 1), at most 1,200 current questions and 600
  as-of-valid-time questions:
  - current questions: up to two per family, facts that changed in its history first;
  - as-of questions: one per family with at least two revisions, at a time at least six hours from
    any night.
- **Search:** restricted to the question's family (an oracle field, as in M5), top 5, with the
  system's version filter.
- **Per question:**
  - **Stale:** the first hit about the asked fact comes from another revision and shows another
    value.
  - **Mixing:** the top 5 hold units of two or more revisions of the family.
  - **Citation revision right:** the top hit is from the target revision.
  - **Value right:** the first hit about the fact shows the target value.
  - **Answer hidden:** no hit about the fact. This is how a false link shows up.
  - **Disclosed conflict:** `Registry.disclose()` on the pinned top 5 flags a pending pair.
- **Stale, undisclosed** and **mixing, undisclosed** count the stale and mixed questions without a
  disclosed conflict. A disclosed conflict is not counted as stale, and not as correct either; all
  three numbers are reported.
- **Groups:** pooled; current; as-of; and by family history (renamed in its history, look-alike
  group, plain).

## 6. Decision rules

D4 is the system under test. The rules are listed here in the order the report shows them; the
first one that fails is written first in the report.

1. **Automatic linking allowed** only if, on the test split, all three hold:
   - false automatic links are at most 0.5% of automatic links;
   - at least 400 hard negatives were in the test split;
   - the 95% Wilson upper bound on the false-link rate is at most 1.5%.

   Otherwise automatic linking is **killed**: everything uncertain goes to `unsure`
   (`auto_link=False`), and the report says so.
2. **Detection worth keeping** only if all three hold:
   - flagged recall is at least 99% overall;
   - silent misses are at most 1% overall;
   - auto-link recall is at least 80% on small and medium edits together.

   Otherwise the report names the failing layer and why.
3. **End to end:** D4's pooled undisclosed stale rate is at most one third of D0's and of D1's,
   **and** its pooled undisclosed mixing rate is at most one third of D0's and of D1's. Where a
   baseline rate is 0, D4 must be 0. Otherwise the report says the layers did not pay for
   themselves.
4. **Speed:** every limit of section 7 holds. A failed limit is reported with how far it missed;
   no limit is widened.
5. **F2:** it meets the filter-latency limits, and returns exactly the same units as F1 (same
   documents, revisions and facts, in the same order) for every current question.

## 7. Performance contract (absolute limits)

These cover revcite's own work, not the host's text extraction, embedding or store writes.

| What | Limit | Measured by `m6_speed.py` |
|---|---|---|
| Detection overhead per page: `extract_identifiers` + `plan()` (all layers, one probe call on the server) / pages | median at most 10 ms, 95th percentile at most 25 ms | new 20-page and 200-page documents, with 1,000 and then 10,000 live three-page documents registered; 20 documents per setting, half of them starting with a live document's text |
| `plan()` for a 200-page document against 10,000 live documents | 95th percentile at most 500 ms | same samples |
| Probe round trips per document | at most 4 | the probe's call counter |
| Added query latency of a version filter on a 100,000-unit collection, against the same query with no filter | median at most +3 ms, 95th percentile at most +10 ms | F1 and F2 must pass; F0 is reported. 30 warm-up queries, 300 interleaved rounds, 5 repetitions; p50 and p95 are medians over the repetitions; added = filtered − unfiltered |
| Memory of signatures and registry | report only | registry file size |

- 1,000,000 units: not run, because the Docker VM has 8 GB.
- Host sockets in TIME_WAIT are recorded before and after. If they climb, the run is aborted and
  reported.

## 8. What counts as a change after the registration

- Any change after this commit to the code, the data, the procedure or a threshold is a post-hoc
  change. It gets a dated addendum to `REPORT-M6.md` and never changes the registered numbers or
  verdicts.
- Bugs found by the run are fixed in later commits. A re-run with the fix is labelled as an
  addendum, as in M5.

## 9. Secondary check on real text (not part of any verdict)

`bench/m6_versionqa.py` uses VersionQA-Software (Hugging Face `VersionRAG/VersionQA-Software`,
revision `6b76a11a`). The questions and chunking are under CC BY 4.0; the corpus text is under the
licences in its LICENSES.md. The data is kept locally under `bench/data/` (gitignored, never
redistributed).

- **Setup:** 882 files, versions of 50 documents (documentation and changelogs). Each version
  arrives under its own path, one version rank per night, with time hints in version order.
- **Systems:** D0, D2, D3 and D4 with the frozen settings.
- **Reported:** detection outcomes per document type for first and later versions, version mixing
  on the 869 questions (top 5 over everything in force), and the share of hits from each document's
  newest version.
- **Not available:** stale answers, because the questions have no gold version.

## 10. Development before this registration

- **Development seeds** 1, 3, 7, 11 to 14 (small) and 31 (full size) were used to debug the
  harness. Their results were looked at.
- **The calibration split** was used only by the procedure of section 3. It ran three times:
  - The first run had a bug: the oracle did not store fingerprints and identifiers, so no pair
    could share a number.
  - After the fix, the second run gave the values above, with the same shingle size and bands as
    the first.
  - After the copy fix below, a third run gave the same values again.
- **The cosine-cutoff grid** was widened to 0.97 and 0.99 after a development run on seed 7 chose
  the edge of the first grid (0.95). This was before the calibration split was used.
- **Changes from development runs,** all before this registration:
  - the unlabelled "number Rev x" pattern of the extractor accepts numbers whose first part mixes
    letters and digits;
  - the classification of filings without a link: a file filed under a known id counts by the
    document it joined;
  - the oracle uses the true order of files;
  - file ids carry a folder, so that two families never share a name;
  - a copy is moved to a night after its original's. The full-size development run (seed 31) showed
    that a copy processed before its original in the same night swapped the two roles, so a
    revision was counted as a duplicate.
- **The test split** was never run before this commit.

## Changes after the registered run (3 December 2026)

The registered run (`12db47e`) and its report stay as generated (`b9a1633` commits the report).
Since then:

1. **Server conformance harness:** one gRPC client per test (`7f89156`). Over REST, the server run
   failed with disconnects (the M4 failure mode). This is test code only; the registered runs did
   not use it.
2. **`bench/m6_analyse.py` added.** It replays D4 on the test split to explain the verdicts, for the
   report's addendum. It changes no number above.

### 4 December 2026, after the owner's review

3. **revcite's default became `auto_link=False`,** as rule 1 above requires after its kill. The
   registered systems now pass `auto_link=True` explicitly (`System.auto_link` in
   `bench/m6_systems.py`, and in `m6_calibrate.py`, `m6_speed.py`, `m6_versionqa.py`), so they
   run exactly as registered.
4. **A follow-up run, post-hoc:** D4 with automatic links off, on this test split.
   - Harness `e6cbed9` (`bench/m6_followup.py`); plan committed alone before the run (`36b0342`,
     `bench/PLAN-M6-FOLLOWUP.md`); result in `bench/REPORT-M6-FOLLOWUP.md`.
   - It added one system and changed no registered number. Every registered number reproduced
     exactly.

