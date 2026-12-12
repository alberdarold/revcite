# Pre-registration of the M5 benchmark run

- Written and committed on 3 December 2026, before the first run with the registered seed.
- It fixes what the run measures and how the result is judged. Nothing in it changes after the run;
  any later change gets its own dated section below, with the reason.
- The plan this follows: [docs/bench/plan.md](../docs/bench/plan.md) (M0).

## The registered run

- Command:
  `uv run python bench/run.py --qdrant-url http://127.0.0.1:6333 --container revcite-qdrant-test`
  (defaults: seed 20261203, 200 documents).
- Corpus generator: `bench/workload.py`, as committed with this file.
  - 6 to 9 facts per document (parameter values with units), 3 generic clauses, one scope clause.
  - 3 to 5 revisions per document, 20 to 80 days apart. Each later revision is cosmetic (15%), or
    changes 1 or 2 values, adds a fact (30%), removes a fact (20%) and moves a clause (15%).
  - Dates: about 15% of later revisions take effect 5 to 40 days after release, about 10% are
    backdated by 1 to 10 days.
  - About 10% of documents get their last revision under a new file name (identity drift).
  - Withdrawal: probability 6% for documents whose last revision took effect more than 30 days
    before the end of the timeline.
  - About 8% of documents get a last revision released 3 to 9 days before "now" and taking effect 5
    to 30 days after it.
  - Labels in four styles: `Rev.B`, `Issue 2 Rev 1`, `Rev.3(12May2026)`, `2026-05-12`.
- Embedder: hashed words and character trigrams, 384 dimensions (`bench/embedder.py`).
- k = 5. Every system writes a revision in calls of 8 points.

### Question counts (upper bounds; a scenario takes what the corpus offers)

| Scenario | What | Count |
|---|---|---|
| S1 | Steady state: current value, documents without drift, withdrawal or pending revision | 400 |
| S2 | Renamed files: current value | 80 |
| S5-future | A newer revision released but not yet in force: current value | 80 |
| S5-backdated | A backdated revision: as of a time in the backdated gap, valid and recorded time | 80 |
| S6-valid | As of a random past time, valid time | 300 |
| S6-recorded | As of a random past time, recorded time | 300 |
| S6-revision | A named revision | 200 |
| S7 | Change questions: which facts changed between two consecutive revisions | 200 |
| S8 | Withdrawn documents: current value (the right answer is nothing) | 60 |
| S3 | Replace in flight: updates traced | 50 |
| S4 | Update failing part-way: updates | 50 |

## Systems

All systems use the same embedder, the same store and the same filter evaluation. Questions name the
document; every system restricts the search to that document number.

| Id | Update | Withdrawal | Current questions | As-of questions | Named revision |
|---|---|---|---|---|---|
| B0 naive overwrite | Upsert with ids from (document id, chunk position); no deletes | Delete the document's points | Everything stored | Same as current | Label filter |
| B1 wipe and re-index | Delete the document id's points, then write | Delete the document's points | Everything stored | Same as current | Label filter |
| B2 keep all | Write every revision | Nothing | Everything stored | Same as current | Label filter |
| B3 latest-only flag | Write the new revision with `is_latest = 1`, then set 0 on older revisions of the same document id | Clear the flag | `is_latest = 1` | Same as current | Label filter |
| R revcite | `plan`, `begin`, write units, `commit`; accepts a `possible_revision_of` hint (re-plans under the suggested id) | `withdraw()` | `filter()` | `filter(as_of=...)` (valid or recorded) | `filter(revision=...)` |
| R revcite (hint ignored) | As R, but files a renamed revision under its new id | As R | As R | As R | As R |

Baselines ingest when a file arrives; they do not know effective dates. For change questions, B2
and B3 compare the two revisions' chunk texts as sets (label filter), and R uses `diff()` (changed,
added and removed units; moved units are not changes of a fact). B0 and B1 cannot answer.

## Metrics

Retrieval level, no language model:

- **Stale answer.** The highest-ranked hit about the asked fact comes from a revision other than the
  target and shows a different value. When the right answer is nothing (withdrawn, or before the
  first release), any hit about the fact counts as stale.
- **Version mixing.** The top k holds units of two or more revisions of the document.
- **Citation revision right.** The top hit comes from the target revision. When the right answer is
  nothing, no hit at all counts as right.
- **Value right.** The highest-ranked hit about the fact shows the target value (or, when the right
  answer is nothing, there is no such hit).
- **Change questions (S7).** Precision and recall of the reported changed facts, over all questions.
- **Availability (S3).** A probe after every store operation of the traced updates, and once after
  the update returns: one revision complete, one revision partial, zero, two or more.
- **Failure (S4).** After the store fails at half of the new revision's write calls: what a current
  question sees.
- **Update cost.** Store calls, points written, updated and deleted, and payload bytes per update
  (in memory). Wall time per update on the Qdrant server: the flag's two steps against revcite's
  three, 30 updates.
- **Filter latency.**
  - Setup: Qdrant v1.20.3 (`sha256:688a2aad…3649`), a single node in Docker on this Mac, one gRPC
    client for the whole run.
  - Data: 10,000 and 100,000 units, four revisions per document, payload indexes on every filter
    field.
  - Queries: top 5 over the whole collection, with no filter, the flag, revcite's current filter,
    and an as-of filter.
  - Measurement: 30 warm-up queries, then 300 interleaved rounds, repeated three times. The p50 and
    p95 are the medians over the three repetitions.
- **Storage per page per revision:** `bench/visual_storage.py`, 20 pages and 3 revisions of 1,030 ×
  128 float32 vectors per page, measured on disk.

## Decision rule (the brief's go / kill check)

- **GO** if both hold:
  - revcite's pooled stale-answer rate, or its pooled version-mixing rate, is at least 30% lower than
    B3's. Pooled means S1, S2, S5-future, S5-backdated, S6-valid, S6-recorded, S6-revision and S8.
  - The filter latency overhead of revcite's current filter against the flag is under 10% at both
    p50 and p95, at 100,000 units.
- **KILL** otherwise. The report then says so plainly and recommends keeping revcite internal.

## Expected outcomes, stated before the run

| Scenario | Expected |
|---|---|
| S1 | B3 and R about equal; B2 worst; B0 a little mixing where a shorter revision leaves old chunks |
| S2 | B3 mixes two "latest" documents; R with the hint accepted is right; R with the hint ignored behaves like B3 |
| S3 | R shows exactly one complete revision at every probe; B1 gaps and partial revisions; B3 a mixing window; B2 always mixed; B0 mixing |
| S4 | R keeps the previous revision complete; B1 a partial revision; B0, B2 and B3 mixed |
| S5 | Only R right |
| S6 | Only R right for valid and recorded time; B2, B3 and R right for a named revision |
| S7 | B2 and B3 (set comparison) about as good as R; B0 and B1 cannot answer |
| S8 | R, B0, B1 and B3 return nothing; B2 keeps answering |
| Latency | Uncertain: revcite's filter has seven range conditions against the flag's one equality |

## Deviations from the plan (decided before the run)

1. **No Qdrant for the quality scenarios.** They run on an in-memory store with exact cosine search
   and revcite's filter evaluation; the conformance suite shows that evaluation gives the same
   results as Qdrant's translation. Qdrant is used for latency, update time and storage.
2. **Probes per operation, not per second.** Availability is probed after every store operation
   (logical time), instead of about 200 probes per second.
3. **Left out:**
   - B4 (the LangChain record manager): it needs an optional dependency.
   - The local sentence-embedding model.
   - IDF drift.
   - Answer-level metrics: there is no language model offline.
   - 1,000,000 units for latency: the Docker VM has 8 GB.
4. **VersionQA-Software is not part of this run.** Its licence allows use with attribution (M0
   research), but it must be downloaded, which needs the owner's OK first.
5. **Metric definitions refined.** "Stale" is judged by value (a wrong value from another
   revision); "citation revision right" covers the revision itself.

## Development before this registration

The harness was debugged on development seeds (1, and 5 in the smoke test) and smaller corpora. These
changes came out of that work, all before the registered run:

- **Move detection in `diff()`.** A removed and an added unit with the same hash are now `moved`.
  This came from reasoning about moved clauses, before any run.
- **Benchmark adapter for revcite.** It counted moved units as changed facts; fixed after a
  development run (seed 1).
- **Labels made unique.** The generator's ISO-date labels could repeat; the smoke test found it.
- **Withdrawal rate.** Tuned towards the plan's "about 5%". While tuning, the number of withdrawn
  documents was printed for the registered seed as well: a corpus property, not a result.
- **Sample split.** S3 and S4 split the eligible documents when a corpus is small.

## Changes after the registered run (3 December 2026)

The registered run (`60e79ca`) and its report stay as generated: `db91640` commits the report. Since
then:

1. **`diff()` fixed** (`414abc5`). The registered S7 numbers are unchanged; a re-run of S7 alone
   with the fix is reported in the report's addendum. S7 is not part of the decision rule.
2. **`bench/explore_current_filter.py` added.** It is an exploratory measurement of a two-condition
   "current" filter, reported in the addendum. It is not part of the decision rule and does not
   change the verdict.
