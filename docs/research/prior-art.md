# Prior-art check (Step 0)

Date: 2 December 2026. Status: complete. Re-run it before any public release, because this space moves
fast (see "Watch list" at the end).

## Question and answer

The question: does a permissive (Apache-2.0, MIT or BSD), maintained project already cover at least 70%
of the revcite MVP? Maintained means a release in the last 6 months (since 2 June 2026) and at least 5
contributors. If one did, we would contribute there instead of building. Is the name `revcite` free?

**Answer: no such project exists, and the name is free on PyPI, npm and GitHub. Recommendation: go to
M1.** The highest overlap is 50%, from an AGPL-3.0 application with 3 contributors. See the
[Conclusion](#conclusion).

## Method

- **Repository facts.** Taken from the public GitHub REST API without login on 2 December 2026. The raw
  responses and the scripts that fetched them are kept outside the public repository.
  - Contributors are GitHub accounts from the contributors endpoint; bots are counted separately.
  - "Latest release" is the newest GitHub release, or the newest PyPI upload where the project
    publishes there.
- **Licences.** GitHub's detection, checked against the licence file wherever GitHub said
  `NOASSERTION`.
- **Features.** Taken from each project's README, docs or source files, read on the day. I did not run
  any of the code. A README claim is taken at face value and marked "README".
- **Overlap scoring.** Each project is scored against the 17 MVP capabilities below: 1 = documented,
  ½ = partial, or plausible but not documented in detail, 0 = absent.
  - Unknowns lean generous, which makes a high score more likely, not less.
  - All capabilities carry equal weight. Weighting by effort would lower every score, because the
    hardest parts (C6 safe replace, C7 store adapters, C12 citation check) are the ones nobody covers.
- **Searches:**
  - GitHub repository search, 11 queries (stored with the data).
  - PyPI and npm name lookups. PyPI has no search API, so I checked likely names directly.
  - arXiv API: 8 queries for papers since 1 October 2025.
  - Hacker News (Algolia API): 5 queries.
  - Reddit's API refused unauthenticated requests (HTTP 403). A web search for Reddit threads returned
    mostly blog posts, not threads.
- **Limits:**
  - The unauthenticated GitHub quota (60 calls per hour) did not leave room for contributor counts of
    the large adjacent projects. They do not affect the stop rule, because none of them covers 70%.
  - Several hosts did not resolve from this machine on the day: docs.trychroma.com, milvus.io,
    docs.deeplake.ai and openlineage.io. Where a row relies on a search-engine summary instead of the
    page itself, it says so.

### MVP capabilities used for scoring

| # | Capability (from milestones M1–M4 of the brief) |
|---|---|
| C1 | Stable document identity and revision lineage (sequence number plus the customer's label) |
| C2 | Revision status lifecycle (draft … archived) with optional approval |
| C3 | Ingest planning: identical, duplicate, new document, new revision, near-duplicate suggestion |
| C4 | Content-addressed, write-once storage of original files |
| C5 | Append-only, hash-chained event log |
| C6 | Safe replace: new revision invisible until fully written, failure keeps the old one live, recovery |
| C7 | Store adapters that do not own the vectors (Qdrant dense, sparse, multi-vector first) |
| C8 | Current-only retrieval filter |
| C9 | As-of filter in valid time ("what was in force on date t") |
| C10 | As-of filter in recorded time ("what the system showed on date t") |
| C11 | Filter to a specific revision |
| C12 | Citation pinning and later check (fresh, superseded, withdrawn) |
| C13 | Change layer between revisions (unit and page diff, short summary) |
| C14 | Register export (CSV, JSON) and W3C PROV-JSON |
| C15 | Retention policies and garbage collection with a dry run |
| C16 | Revision-label parsing (suggestions only) |
| C17 | Delivered as a library with a framework integration (LlamaIndex), not as an application |

## Direct prior art

### Facts (2 December 2026)

| Project | Licence | Stars | Contributors | Latest release | Last push | Maintained by the rule? |
|---|---|---|---|---|---|---|
| [GanymedeNil/document.ai](https://github.com/GanymedeNil/document.ai) ("EAER") | AGPL-3.0 | 3,665 | 3 (top account 98% of commits) | none | 2026-11-16 | No: no release, 3 contributors |
| [Saiyam-Sandhir-Jain/kbvc](https://github.com/Saiyam-Sandhir-Jain/kbvc) | MIT | 3 | 1 | v0.1.4, 2026-06-09 | 2026-06-09 | No: 1 contributor |
| [sourangshupal/ragversion](https://github.com/sourangshupal/ragversion) (found on PyPI) | MIT | 0 | 1 | v0.11.0, 2026-01-20 | 2026-01-21 | No |
| [PranavMotarwar/raglineage](https://github.com/PranavMotarwar/raglineage) | Apache-2.0 (licence file; GitHub shows NOASSERTION because a copyright line precedes the text) | 3 | 1 | v0.2.12, 2026-11-15 | 2026-11-29 | No: 1 contributor |
| [jofulab/versionrag](https://github.com/jofulab/versionrag) | MIT | 28 | 2 | none | 2026-11-28 | No |
| [Duade10/ragtrack](https://github.com/Duade10/ragtrack) | none detected (all rights reserved by default) | 7 | 1 | none | 2026-06-16 | No |
| [Detective-XH/DocGraph](https://github.com/Detective-XH/DocGraph) | MIT | 9 | 2 (1 human, 1 bot) | v0.3.4, 2026-06-15 | 2026-09-07 | No |
| [rhiokim/ragit](https://github.com/rhiokim/ragit) | Apache-2.0 | 2 | 1 | v2.0.0, 2026-07-16 | 2026-07-16 | No |
| [rodmena-limited/ragit](https://github.com/rodmena-limited/ragit) | Apache-2.0 | 4 | 1 | GitHub v0.7.1 (2025-12-17); PyPI 0.12.2 (2026-08-23) | 2026-08-23 | No |
| Graphlit (SaaS) | proprietary | – | – | – | – | n/a (not open source) |

### What each one is

- **document.ai / EAER** (README read, in Chinese). A complete question-answering application: FastAPI,
  PostgreSQL, OpenSearch, LangGraph and a web UI. It does parsing, chunking, embedding and answering
  itself.
  - It has three kinds of time query: in force now; in force on a given day (by validity period); and
    what the system knew on a given day (by approval time, using the validity recorded then). That is
    bitemporal, like C9 and C10.
  - Lifecycle: upload, review, searchable, archived. A new version's effective date ends the old
    one's, and validity and version relations are append-only.
  - It checks citations, permissions and validity again in the database before it answers.
  - The repository dates from 2023. Its README says the 2023 demo was moved to `legacy/`, so most stars
    probably predate EAER (not verified).
  - It is the closest project in concept, but it is an application, not a library, and it is AGPL.
  - Precaution: we did not read its source and should not, so that no AGPL code finds its way into
    revcite.
- **kbvc** (README). Git-style commits for a knowledge base: a commit DAG of SHA-256 objects,
  `checkout` of a past knowledge-base state, `diff`, `explain <vector_id>`, stale and contradiction
  checks, Qdrant and LanceDB backends. It embeds and answers itself.
- **ragversion** (README). An asynchronous document version tracker (SQLite or Supabase): change
  detection by hash, version history, diffs, restore, and LangChain and LlamaIndex sync helpers. It has
  no time filters, no safe switch and no citation check. No commits since January 2026.
- **raglineage** (README). "Lineage nodes" with content hashes and dataset versions, a lineage graph,
  incremental rebuilds, answer audits and staleness checks. It owns ingestion, chunking and the store.
  Versions apply to the whole dataset, not to individual document revisions.
- **versionrag** (README). The reference code of the VersionRAG paper: a version graph in Neo4j, chunks
  in Qdrant filtered by (document, version), and a change layer extracted by an LLM. It is a research
  pipeline served over HTTP. Its strength is C11 and C13.
- **ragtrack** (README). A CLI and small web UI: file hashes, document versions in SQLite, search
  restricted to the latest version, and diffs between the latest two versions. No licence file was
  detected.
- **DocGraph** (README). A Go MCP server that indexes documents into a SQLite graph and audits drift:
  stale policies, documents citing superseded documents, and conflicts. It does governance audits; it
  does no revision control for vector stores.
- **rhiokim/ragit** (README). Knowledge snapshots bound to git commits, for agent workflows.
- **rodmena-limited/ragit** (README). A general RAG toolkit (loading, chunking, vector search, LLM). It
  is not about versioning.
- **Graphlit.** Its 1 MB documentation dump (`docs.graphlit.dev/llms-full.txt`) never mentions
  versioning, supersede or document versions. "Revision" there means an LLM revising its own answer.

### Overlap scores (1 / ½ / –)

| Project | C1 | C2 | C3 | C4 | C5 | C6 | C7 | C8 | C9 | C10 | C11 | C12 | C13 | C14 | C15 | C16 | C17 | Total | Share |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| EAER (AGPL) | 1 | 1 | – | ½ | ½ | ½ | – | 1 | 1 | 1 | ½ | ½ | ½ | – | ½ | – | – | 8.5 | 50% |
| kbvc | 1 | – | ½ | ½ | 1 | – | ½ | ½ | – | ½ | ½ | ½ | ½ | – | – | – | ½ | 6.5 | 38% |
| ragversion | 1 | – | ½ | ½ | ½ | – | ½ | ½ | – | – | ½ | – | ½ | – | – | – | 1 | 5.5 | 32% |
| raglineage | ½ | – | ½ | – | ½ | – | – | ½ | – | ½ | ½ | ½ | ½ | – | – | – | ½ | 4.5 | 26% |
| versionrag | 1 | – | – | – | – | – | – | ½ | – | – | 1 | – | 1 | – | – | – | – | 3.5 | 21% |
| ragtrack | 1 | – | ½ | – | – | – | – | 1 | – | – | – | ½ | ½ | – | – | – | – | 3.5 | 21% |
| DocGraph | – | ½ | ½ | – | – | – | – | – | – | – | – | ½ | – | – | – | – | – | 1.5 | 9% |
| rhiokim/ragit | – | – | – | – | ½ | – | – | ½ | – | ½ | – | – | – | – | – | – | – | 1.5 | 9% |
| rodmena-limited/ragit | – | – | – | – | – | – | – | – | – | – | – | – | – | – | – | – | – | 0 | 0% |
| Graphlit | no document versioning documented | | | | | | | | | | | | | | | | | 0 | 0% |

Nobody fully covers C6 (safe replace with a recovery protocol) or C7 (adapters that leave the vectors to
the host); the ½ scores there are partial at best. Nobody covers C14 (PROV export) or C16 (label
parsing) at all.

## Adjacent projects

These are maintained and mostly permissive, but they version a whole table, collection or dataset, or
they only deduplicate. None of them gives per-document revision semantics on top of someone else's
vector store.

| Project | Licence | Stars | Latest release | Relevant feature | Overlap with revcite | Evidence |
|---|---|---|---|---|---|---|
| [LanceDB](https://github.com/lancedb/lancedb) | Apache-2.0 | 12,027 | v0.43.0-beta.1, 2026-12-02 (PyPI 0.42.1, 2026-11-30) | Every write creates a table version; checkout, restore, tags and branches | Snapshots of a whole table; owns the vectors. A good later adapter target (tags as knowledge-base snapshots) | docs page opened; tag and branch details from search results |
| [CocoIndex](https://github.com/cocoindex-io/cocoindex) | Apache-2.0 | 11,985 | v1.3.1, 2026-11-27 | Incremental indexing ("only the delta"); lineage from source to target rows | Keeps an index in sync; no revision history or status | README opened; lineage from search results only |
| [Deep Lake](https://github.com/activeloopai/deeplake) | Apache-2.0 | 9,277 | GitHub v4.5.2, 2026-02-11 (PyPI 4.7.5, 2026-11-20) | Dataset version control: commit, branch, tag | Dataset-level; owns storage | search results only (docs host did not resolve) |
| [Graphiti](https://github.com/getzep/graphiti) | Apache-2.0 | 33,256 | v0.32.1, 2026-11-24 | "Explicit bi-temporal tracking with automatic fact invalidation" | Bitemporal facts in a knowledge graph built by an LLM; not document revisions. The closest conceptual model for C9 and C10 | README opened |
| [Pathway](https://github.com/pathwaycom/pathway) | BSL 1.1 (changes to an open licence four years after each merge) | 61,932 | v0.32.1, 2026-08-01 (PyPI 0.33.1, 2026-11-05) | Streaming ETL with live indexes | Not permissive; no revision semantics | licence file opened |
| [Chroma](https://github.com/chroma-core/chroma) | Apache-2.0 | 29,820 | PyPI chromadb 1.5.9, 2026-05-05 | Collection forking (copy-on-write), Chroma Cloud only | Collection-level | search results only (docs host did not resolve) |
| [Milvus](https://github.com/milvus-io/milvus) | Apache-2.0 | 46,792 | v3.0.7, 2026-11-30 | Collection snapshots (point-in-time image) | Collection-level | Zilliz Cloud docs opened; Milvus docs host did not resolve |
| [LangChain](https://github.com/langchain-ai/langchain) indexing API | MIT | 150,303 | langchain-core 1.8.5, 2026-11-25 | `index()` with a record manager; cleanup modes `incremental`, `full`, `scoped_full` | Hash-based dedup; deletes old documents after writing new ones; no history, no as-of, no citations | source opened |
| [LlamaIndex](https://github.com/run-llama/llama_index) ingestion pipeline | MIT | 53,110 | v0.14.26, 2026-11-13 | `DocstoreStrategy`: `upserts`, `duplicates_only`, `upserts_and_delete` | Dedup and upsert by id and hash; no history | source opened |
| [Onyx](https://github.com/onyx-dot-app/onyx) | MIT outside `ee/` folders; Onyx Enterprise License inside | 33,631 | v5.1.4, 2026-11-30 | `doc_updated_at` (UTC update time of the source) on every document | A single timestamp; no history | source and licence opened |
| [RAGFlow](https://github.com/infiniflow/ragflow) | Apache-2.0 | 95,062 | v1.0.0, 2026-11-06 | None yet; [issue #17815](https://github.com/infiniflow/ragflow/issues/17815) asks for it | See "Demand signals" | issue opened |
| [Utopia (DeepLethe)](https://github.com/deeplethe/utopia) | Apache-2.0 | 8,878 (repository created 2026-08-07) | v0.1.0-rc9, 2026-10-11 | Enterprise knowledge platform with a bitemporal graph of extracted facts, PROV-O ontology pack, pgvector | A platform built on facts, not document revisions | README opened |

### Other small projects found

None of these meets the maintained rule; they are listed for completeness.

- [Emmimal/temporal-rag](https://github.com/Emmimal/temporal-rag) (MIT, 53 stars, last push 2026-05-15). A
  layer that runs after retrieval:
  - it filters by validity, collapses `supersedes` chains and applies time decay;
  - about 15% overlap;
  - because it filters only the top-k hits, superseded passages can crowd out current ones before the
    filter runs.
- [nradawg/as-of-retrieval](https://github.com/nradawg/as-of-retrieval) (TypeScript, MIT, 0 stars, last push
  2026-08-14). An in-memory bitemporal as-of index. Its README makes two points that we adopt:
  - Resolve the version first, then rank. Ranking all versions and collapsing afterwards loses recall.
  - Keeping every version in one index skews corpus statistics such as IDF.
- [BryanLim0214/ChronoStream-RAG](https://github.com/BryanLim0214/ChronoStream-RAG). A student project that
  names the failure we call "version tearing": a revision with fewer chunks leaves stale chunks behind.
- GitHub returns 131 repositories for `"version-aware" rag`, almost all created in 2026 and with 0 stars.
  The topic is popular in coursework and prototypes.

## Demand signals

- **RAGFlow issue #17815**, "Add version management for documents within datasets". Opened 2026-08-04,
  still open, 1 comment. It asks for:
  - a stable logical identity with immutable versions, and exactly one active version in retrieval;
  - atomic activation and rollback, retention, and versioned citations;
  - and: if a new version fails to parse or index, the active one must stay available.

  This is close to revcite's scope, and RAGFlow is Apache-2.0 and written in Python.
- **Papers since October 2025** (abstracts read; see [references](references.md)):
  - Stale-document poisoning: outdated retrieved evidence flips 30–37% of answers the model got right
    without retrieval.
  - Evolution-aware retrieval for auditing 3GPP standards.
  - GovernRAG for industrial maintenance manuals and SOPs.
  - Temporal misgrounding in French tax law.
  - TIDE (customs instruments).
  - SentryLine (oncology guidelines).
  - VersionRAG (EACL 2027 Findings) and TimelyRAG.
- **Hacker News:** no notable discussion. The top hits for these queries are unrelated or below 10
  points.

## Name check

| Name | PyPI | npm | GitHub account | GitHub repositories with the name |
|---|---|---|---|---|
| `revcite` | free (404) | free (404) | free (404) | none (search total 0) |
| `docvers` | free | free | free | 2 tiny repositories (2013, 2026), plus LSST's `docverse` |
| `revisio` | free | free | **taken** | searches are swamped by "revision" |

A 404 is not a reservation. PyPI and npm can still refuse a name that looks too close to an existing
one, and no trademark search was done. Before publishing: register the PyPI name and the GitHub
organisation on the same day, and run a quick trademark search (EUIPO and USPTO). Suggested order:
`revcite`, then `docvers`, then `revisio`.

## Conclusion

1. **The stop rule is not met.** No permissive, maintained project covers 70% of the MVP. The best
   overlap (EAER, 50%) is AGPL, has no releases and has 3 contributors. Among the permissive projects,
   the best is kbvc at 38%, with 1 contributor.
2. **The large maintained projects version at the wrong level.** They work on whole tables,
   collections or datasets (LanceDB, Milvus, Chroma, Deep Lake), or they deduplicate (LangChain,
   LlamaIndex). None offers revision status, bitemporal filters or citation checks over an external
   vector store. That library-shaped gap is where revcite fits.
3. **Demand is real, but so is the crowd.** Dozens of prototypes and several 2026 papers attack the
   same problem. revcite must win on shape and rigour, not on novelty:
   - store-agnostic, and leaves vectors to the host;
   - a safe-replace protocol tested for conformance under failure injection;
   - exact as-of semantics;
   - citation checks and an audit trail;
   - honest benchmark numbers.
4. **Risk: a platform adds this natively.** RAGFlow's open issue shows the intent. revcite could become
   the reference such platforms adopt, or it could compete with them.

**Recommendation: GO to M1**, subject to the owner's decisions at the time.

## Update, 12 December 2026 (before the first release)

Projects on PyPI that the check of 2 December missed. Only their PyPI pages and READMEs were read, no source
code. They are not in the overlap scores above.

| Project | Licence | Version | What it does | Overlap |
|---|---|---|---|---|
| [clamp-rag](https://pypi.org/project/clamp-rag/) | MIT, per its page | 1.2.0, 2025-12-17 | Git-style commits per group of documents in Qdrant: history in a local SQLite file, rollback by flipping flags on the points | the closest in shape: a library beside the host's Qdrant, with C8 and C11. Its page describes no dates, crash recovery, citation check or detection of renamed files. The repository it links to gave a 404 |
| [ragfresh](https://github.com/nac7/ragfresh) | MIT | 0.1.0 | finds changed, deleted and missing documents in an index, and can re-embed them | complementary: drift, no revisions |
| [raghealth](https://github.com/vkk1978/raghealth) | MIT | 0.5.5, 2026-08-30 | compares an index with its sources and lists the chunks to fix | complementary |
| [rag-staleness-check](https://github.com/rimironenko/rag-staleness-check) | Apache-2.0 | 0.1.2, 2026-10-11 | read-only checks for stale, orphaned and duplicate chunks | complementary |

The conclusion stands: no maintained project covers 70% of the MVP.

## Watch list (re-check before any release)

EAER (licence and scope), clamp-rag, kbvc, ragversion, raglineage, RAGFlow #17815, LanceDB tags and branches,
CocoIndex lineage, and Graphiti.
