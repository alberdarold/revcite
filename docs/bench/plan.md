# Benchmark plan (for M5)

- Status: Proposed (M0, 2 December 2026)
- The harness is built in M5, under `bench/`.

## What the benchmark must decide

The brief's go/kill check:

- At least a 30% relative reduction in stale-answer rate or version-mixing rate against the
  **latest-only** baseline, and
- under 10% added filter latency.

Otherwise we report honestly and recommend keeping revcite internal.

Expect a caveat up front. In a steady state, a well-built latest-only flag answers "current" questions
as well as revcite does. revcite's advantages show up in particular situations:

- during and after failed replaces;
- with renamed files;
- with future-dated and backdated revisions;
- with as-of and change questions;
- with citations checked later.

So the pooled number depends on the mix of scenarios. To keep that honest:

1. **Report every scenario separately,** as well as the pooled number.
2. **Fix the scenario mix and question counts in a committed file before the first run** (a
   pre-registration). Do not change it after seeing results.

## Systems compared

All systems use the same embeddings and the same vector store (Qdrant), so differences come only from
version handling.

| Id | System | How it updates a document | Known weakness |
|---|---|---|---|
| B0 | Naive overwrite | Upsert the new revision with deterministic ids (file name, page, chunk); no deletes | Stale chunks stay when the new revision is shorter ("version tearing"); mixed revisions while writing |
| B1 | Wipe, then re-index | Delete the old points, then write the new ones | Gap while writing; a failure loses the document |
| B2 | Keep all | Index every revision; no filter | Version mixing; stale answers |
| B3 | Latest-only flag | Write the new revision with `is_latest = true`, then set `is_latest = false` on the old one | Brief mixing window; no as-of; renamed files become a second "latest" document |
| B4 (optional) | LangChain record manager, `incremental` cleanup | Write new, delete old, by hash | Mixing window; no history; needs an optional dependency |
| R | revcite | Safe replace (ADR 0002); filters (ADR 0003) | Being measured |

## Datasets

### (a) Synthetic engineering specifications (main set; exact ground truth)

A generator builds documents from templates, so every fact is known exactly.

- **Shape.** About 200 documents, each with 3–5 revisions. Numbered clauses, requirement sentences
  ("shall"), and parameter tables (values with units).
- **Changes between revisions:**
  - changed values (for example 12 Nm becomes 14 Nm);
  - added clauses and deleted clauses;
  - renumbered and moved sections;
  - cosmetic-only revisions;
  - about 5% of documents withdrawn.
- **Dates.** Most revisions take effect immediately, about 15% have a future effective date, and about
  10% are backdated.
- **Labels.** Varied styles: "Rev.B", "Issue 2 Rev 1", "-Rev.1(30April2025)", ISO dates.
- **Identity drift.** About 10% of revisions arrive under a new file name.
- **Ground truth.** For every fact: document, revision, valid interval, recorded interval, value.

Question types, each with exact answers:

| Type | Example |
|---|---|
| current value | What is the torque for fastener F12 in spec S-104? |
| as of, valid time | What was the torque on 3 March? |
| as of, recorded time | What would the system have answered on 3 March? |
| specific revision | What does Rev.B say about F12? |
| change | What changed between Rev.B and Rev.C? |
| superseded trap | The most similar passage sits in an old revision |
| withdrawn | The correct output is "withdrawn / no current revision" |

### (b) VersionQA-Software subset (only because the licence allows it)

- The questions, gold answers and chunking are CC BY 4.0. The corpus mixes open licences, including GPLv2
  for the Wireshark files (see `docs/research/references.md`).
- Rules:
  - download at run time;
  - never commit corpus files;
  - leave the GPLv2 files out of any cached subset;
  - put the attribution in `bench/REPORT.md`.
- This dataset has software versions but no valid or recorded dates. Use it for current, specific-version
  and change questions only.

### Later, optional

FiscalQA Pro (French tax-code versions), TIDE and TimelyQABench, each only after a licence check.

## Embeddings

- **Default:** a deterministic offline embedder (hashed bag of words plus character n-grams, 384
  dimensions). No downloads and no network, so it runs in CI.
- **Optional `--embedder local`:** a small local sentence-embedding model, downloaded once and off by
  default. It checks that conclusions hold with semantic embeddings.

## Metrics

Retrieval-level metrics need no LLM. k = 5 unless stated otherwise.

| Metric | Definition |
|---|---|
| Stale-answer rate @k | Share of questions where the highest-ranked unit that contains the asked fact shows a value from a revision other than the target revision |
| Version-mixing rate @k | Share of questions whose top k contains units from two or more revisions of the same document |
| Citation version accuracy | Share of top-1 citations whose (document, revision) equals the target revision |
| As-of accuracy (valid time, recorded time) | Share of as-of questions whose top-1 unit comes from the revision in force at t, per the ground truth |
| Change-question accuracy | Precision and recall of the changed units reported by `diff()`, against the generated change list; plus retrieval of indexed change records |
| Safe-replace availability | Probes run continuously (about 200 per second) while documents are replaced, with failure injection. Report the share of probes that see exactly one current revision, and the counts and lengths of zero-current and two-current windows |
| Update cost | Vector-store operations and payload bytes per revision update; wall time. The host's embedding work is the same for every system and is reported separately |
| Filter latency p50 / p95 | Query latency with the revcite filter, against no filter and against the latest-only flag filter, at 10k, 100k and 1M units. Report the overhead in percent |
| IDF drift | For sparse vectors with Qdrant's IDF modifier: rank change of the current revision's units when history is kept in the same collection, against a collection with current revisions only |

**Answer-level metrics** sit behind `--llm`. They are off by default and never run in CI: answer
accuracy, and abstention on withdrawn documents. They use a local model, or a key from the environment
if the user provides one.

## Scenarios (each reported separately)

| Id | Scenario | Expected outcome, stated before the run |
|---|---|---|
| S1 | Steady state, current questions | B3 and R about equal; B2 worst |
| S2 | Renamed files | B3 counts the renamed file as a second latest document. R is reported twice: with and without the host accepting `possible_revision_of` |
| S3 | Replace in flight | R exactly one revision at all times; B1 gaps; B3 mixing window |
| S4 | Failure part-way through an update | R previous revision stays; B1 loses the document; B0 leaves a mixture |
| S5 | Future-dated and backdated revisions | Only R handles these correctly |
| S6 | As-of questions | Only R; baselines answer with the latest revision |
| S7 | Change questions | R uses the change layer; baselines rely on retrieval |
| S8 | Withdrawn documents | R returns nothing current; B2 and B3 keep answering |

## Reproducibility

- `bench/run.py --all` runs everything with fixed seeds, the Qdrant Docker image pinned by digest, and
  the environment recorded.
- Outputs: `bench/REPORT.md` and JSON.
- The pre-registration file is committed before the first full run.

## Threats to validity

- Synthetic data matches failure modes we designed. That is why S1 and the VersionQA subset are there,
  and why every scenario is reported separately.
- Hashed embeddings make near-identical revisions almost identical vectors. That exaggerates version
  mixing for B2. B3 and R are affected equally.
- Probe-based availability depends on probe frequency, so we report it next to the window lengths.
- Answer-level effects (how an LLM uses wrong-revision evidence) are not measured by default. The
  stale-document-poisoning results (arXiv:2609.31342) suggest they are large.
