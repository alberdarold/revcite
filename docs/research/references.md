# References

Checked on 2 December 2026.

- **✓** means I opened the page, or queried the arXiv API or the Crossref API, and the title, authors and
  year match the entry.
- **⚠** means I could not open the source. Such entries are kept because the brief lists them, but they
  must not be cited as checked.

Summaries are in my own words, from the abstracts or the pages.

revcite implements **mechanisms** that these sources describe. It makes no claim of compliance with any
standard.

## 1. Version-aware and temporal RAG (from the brief)

| Reference | Status | Why it matters for revcite |
|---|---|---|
| L. Stuhlmann, K. Mathitharan, D. Huwiler, K. Stockinger, J. Fürst. *VersionRAG: Version-Aware Retrieval-Augmented Generation for Evolving Documents.* Findings of EACL 2027. [arXiv:2510.08109](https://arxiv.org/abs/2510.08109). Code [jofulab/versionrag](https://github.com/jofulab/versionrag) (MIT); data [huggingface.co/VersionRAG](https://huggingface.co/VersionRAG) | ✓ arXiv API, README | An explicit version lineage beats flat retrieval by 21–47 points. A change layer adds 12–15 points on explicit-change questions and 21–36 on implicit-change questions. Its datasets are VersionQA-Software and VersionQA-Legal. Supports C1, C11 and C13. |
| Y. Nam, J. Kim, H. Song, S. Yoon et al. *TimelyRAG: Semantic-Temporal Hybrid Retrieval for Time-Critical Question Answering in Overlapping-Evolving Documents.* [arXiv:2609.11572](https://arxiv.org/abs/2609.11572) (2026-09-10). Code [kaist-dmlab/TimelyRAG](https://github.com/kaist-dmlab/TimelyRAG) | ✓ arXiv API | Amendments that override some clauses while keeping most of the text. Ranking by temporal distance gives up to +28.6% nDCG@10, measured on the TimelyQABench benchmark. revcite models whole-document revisions; overlapping amendments are out of scope (ADR 0003). |
| J. Han et al. *RAG Meets Temporal Graphs: Time-Sensitive Modeling and Retrieval for Evolving Knowledge* (Temporal GraphRAG). [arXiv:2510.13590](https://arxiv.org/abs/2510.13590) | ✓ arXiv API | A temporal knowledge graph with incremental updates; the ECT-QA dataset. It evaluates update cost and retrieval stability, two ideas we reuse for the benchmark's update-cost metric. |
| P. Rasmussen et al. *Zep: A Temporal Knowledge Graph Architecture for Agent Memory.* [arXiv:2501.13956](https://arxiv.org/abs/2501.13956) | ✓ arXiv API; Graphiti README | Graphiti keeps facts with bi-temporal validity and invalidates them automatically. It is the closest conceptual model for our valid-time and recorded-time filters. |
| T. Prajapati. *LiveVectorLake: A Real-Time Versioned Knowledge Base Architecture for Streaming Vector Updates and Temporal Retrieval.* [arXiv:2601.05270](https://arxiv.org/abs/2601.05270) (v1 dated 2025-11-24) | ✓ arXiv API | SHA-256 chunk hashes for change detection; current chunks in a hot vector index and history in cold columnar storage; point-in-time queries. Supports C3, the hashes in C13, and a later "history collection". |

## 2. RAG, citations, evaluation

| Reference | Status | Note |
|---|---|---|
| P. Lewis et al. *Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks.* NeurIPS 2020. [arXiv:2005.11401](https://arxiv.org/abs/2005.11401) | ✓ | The original RAG paper; it names provenance as an open problem. |
| T. Gao, H. Yen, J. Yu, D. Chen. *Enabling Large Language Models to Generate Text with Citations* (ALCE). EMNLP 2023. [arXiv:2305.14627](https://arxiv.org/abs/2305.14627) | ✓ | A benchmark for citation quality; ideas for answer-level metrics behind the optional LLM flag. |
| S. Es, J. James, L. Espinosa-Anke, S. Schockaert. *Ragas: Automated Evaluation of Retrieval Augmented Generation.* [arXiv:2309.15217](https://arxiv.org/abs/2309.15217) | ✓ | Reference-free RAG evaluation; optional answer-level metrics only. |

## 3. Temporal QA and stale knowledge

| Reference | Status | Note |
|---|---|---|
| W. Chen, X. Wang, W. Y. Wang. *A Dataset for Answering Time-Sensitive Questions* (TimeQA). NeurIPS 2021 Datasets. [arXiv:2108.06314](https://arxiv.org/abs/2108.06314) | ✓ | Facts that change over time. |
| M. J. Q. Zhang, E. Choi. *SituatedQA: Incorporating Extra-Linguistic Contexts into QA.* EMNLP 2021. [arXiv:2109.06157](https://arxiv.org/abs/2109.06157) | ✓ | The correct answer depends on when the question is asked. |
| B. Dhingra et al. *Time-Aware Language Models as Temporal Knowledge Bases* (TempLAMA). TACL. [arXiv:2106.15110](https://arxiv.org/abs/2106.15110) | ✓ | Facts with expiry dates. |
| A. Liška et al. *StreamingQA: A Benchmark for Adaptation to New Knowledge over Time in Question Answering Models.* [arXiv:2205.11388](https://arxiv.org/abs/2205.11388) | ✓ | Knowledge evolves; QA systems must keep up. |
| J. Kasai et al. *RealTime QA: What's the Answer Right Now?* [arXiv:2207.13332](https://arxiv.org/abs/2207.13332) | ✓ | Questions about the present. |
| J. Jang et al. *TemporalWiki: A Lifelong Benchmark for Training and Evaluating Ever-Evolving Language Models.* EMNLP 2022. [arXiv:2204.14211](https://arxiv.org/abs/2204.14211) | ✓ | Snapshots of a changing corpus. |
| Y. Kim et al. *Carpe Diem: On the Evaluation of World Knowledge in Lifelong Language Models* (EvolvingQA). NAACL 2024. [arXiv:2311.08106](https://arxiv.org/abs/2311.08106) | ✓ | Outdated knowledge must be overwritten by updated knowledge. |
| T. Vu et al. *FreshLLMs: Refreshing Large Language Models with Search Engine Augmentation* (FreshQA). [arXiv:2310.03214](https://arxiv.org/abs/2310.03214) | ✓ | Questions that test current knowledge. |
| S. Longpre et al. *Entity-Based Knowledge Conflicts in Question Answering.* EMNLP 2021. [arXiv:2109.05052](https://arxiv.org/abs/2109.05052) | ✓ | Context against memorised knowledge. |
| K. Wu, E. Wu, J. Zou. *ClashEval: Quantifying the tug-of-war between an LLM's internal prior and external evidence.* [arXiv:2404.10198](https://arxiv.org/abs/2404.10198) | ✓ | Models often follow wrong retrieved content, so wrong-revision retrieval is harmful, not merely unhelpful. |

## 4. New since October 2025 (found by search; abstracts read via the arXiv API)

| Reference | Status | Why it matters |
|---|---|---|
| M. S. Ahmed, L. Galke Poech, R. Röttger. *Stale-Document Poisoning: When Outdated Retrieval Overrides Correct Model Answers.* [arXiv:2609.31342](https://arxiv.org/abs/2609.31342) | ✓ | Built on 317 verified knowledge reversals. Outdated retrieved evidence flipped 30% (Llama) and 37% (Qwen) of answers that were correct without retrieval; across models and domains the range is 17–91%. The strongest motivation for current-only filtering. |
| G. Dong et al. *The Revision Is the Evidence: Evolution-Aware Retrieval for Auditing 5G Security Standards.* [arXiv:2611.39386](https://arxiv.org/abs/2611.39386) | ✓ | 3GPP Change Requests organised into a bitemporal graph. An audit must answer which clause version held at a date and what a revision touched. This is the engineering-standards use case. |
| M. Sunil, T. AS. *GovernRAG: Governance of Retrieval and Response Generation.* [arXiv:2612.02208](https://arxiv.org/abs/2612.02208) | ✓ | Industrial maintenance RAG. An approved snapshot of document and chunk ids, file hashes and index manifests; inference is blocked when sources drift until a human approves again. This matches revcite's register, approval and citation check. |
| R. Cymbler, D. Guez, L. Fabre. *Temporal Misgrounding in Legal RAG: A Versioned-Corpus Benchmark for French Tax Law.* ICML 2026 AI4Law workshop. [arXiv:2608.09393](https://arxiv.org/abs/2608.09393) | ✓ | 32,436 versions of tax-code articles. RAG cites the version in force today when an earlier or later one applies. Motivates as-of in valid time; a possible extra benchmark (licence to check). |
| M. E. Sobhani et al. *Time Present and Time Past: Benchmarking Large Language Models on Temporally Evolving Document Understanding* (TIDE). [arXiv:2608.08512](https://arxiv.org/abs/2608.08512) | ✓ | Version resolution (which version was in force on the date asked) is the central task. |
| G. Xu. *Governed Persistent Memory: Source-Bound State Semantics and Fail-Closed Release for Long-Horizon Agents.* [arXiv:2608.12476](https://arxiv.org/abs/2608.12476) | ✓ | A bitemporal state model; fail-closed release; retracted or deleted records never revive. Supports our fail-closed switch order (ADR 0002) and purge semantics (ADR 0005). |
| L. Zeng, Y. Jin. *FinCacheServe: Dependency-Consistent Answer Reuse for Cost-Efficient RAG Serving over Mutable Enterprise Documents.* [arXiv:2607.26076](https://arxiv.org/abs/2607.26076) | ✓ | Cached answers guarded by document versions and evidence fingerprints. Another use of `check()` on pinned citations. |
| S. Brown. *Quipu: A Governed Bitemporal Knowledge Graph Store.* [arXiv:2608.16813](https://arxiv.org/abs/2608.16813) | ✓ | An embeddable store with a write gate and bitemporal facts and rules. Adjacent (graph store, not documents). |
| T. R. Kumar et al. *SentryLine: Evidence-Grounded Question Answering over Evolving Documents in Oncology Care.* [arXiv:2609.08364](https://arxiv.org/abs/2609.08364) | ✓ | Living guidelines; drift notes when a cited guideline changes. Another use of the citation check. |

## 5. Temporal databases

| Reference | Status | Note |
|---|---|---|
| C. S. Jensen, R. T. Snodgrass. *Temporal data management.* IEEE TKDE, 1999. [doi:10.1109/69.755613](https://doi.org/10.1109/69.755613) | ✓ Crossref | Valid time and transaction time, the basis of ADR 0003. |
| R. T. Snodgrass. *Developing Time-Oriented Database Applications in SQL.* Free PDF at https://www2.cs.arizona.edu/~rts/tdbbook.pdf | ⚠ host did not resolve on 2 Dec 2026, from this machine or from a separate web fetch | Not verified. Retry before citing. |
| K. Kulkarni, J.-E. Michels. *Temporal features in SQL:2011.* ACM SIGMOD Record, 2012. [doi:10.1145/2380776.2380786](https://doi.org/10.1145/2380776.2380786) | ✓ Crossref | Application-time and system-versioned tables; our filters follow the same half-open interval convention. |

## 6. Diff and near-duplicates

| Reference | Status | Use |
|---|---|---|
| E. W. Myers. *An O(ND) difference algorithm and its variations.* Algorithmica, 1986. [doi:10.1007/BF01840446](https://doi.org/10.1007/BF01840446) | ✓ Crossref | Text diff of units in M4. Note: Python's `difflib` uses a different matching algorithm, so M4 decides whether to implement Myers as the brief asks. |
| S. S. Chawathe, A. Rajaraman, H. Garcia-Molina, J. Widom. *Change detection in hierarchically structured information.* SIGMOD 1996. [doi:10.1145/233269.233366](https://doi.org/10.1145/233269.233366) | ✓ Crossref | Moves and updates in structured documents (sections that move between revisions). |
| A. Z. Broder. *On the resemblance and containment of documents.* SEQUENCES 1997. [doi:10.1109/SEQUEN.1997.666900](https://doi.org/10.1109/SEQUEN.1997.666900) | ✓ Crossref (no year field; the DOI and proceedings name give 1997) | MinHash for `possible_revision_of`. |
| M. S. Charikar. *Similarity estimation techniques from rounding algorithms.* STOC 2002. [doi:10.1145/509907.509965](https://doi.org/10.1145/509907.509965) | ✓ Crossref | SimHash, an alternative fingerprint. |
| G. S. Manku, A. Jain, A. Das Sarma. *Detecting near-duplicates for web crawling.* WWW 2007. [doi:10.1145/1242572.1242592](https://doi.org/10.1145/1242572.1242592) | ✓ Crossref | Practical SimHash thresholds and lookup. |

## 7. Provenance

| Reference | Status | Use |
|---|---|---|
| W3C. *PROV-DM: The PROV Data Model.* W3C Recommendation, 30 April 2013. https://www.w3.org/TR/prov-dm/ | ✓ opened | Entities, activities and agents for the register export. |
| W3C. *The PROV-JSON Serialization.* W3C Member Submission, 24 April 2013. https://www.w3.org/submissions/prov-json/ | ✓ opened | Note: a Member Submission, not a W3C Recommendation. M4 validates against the structure this submission defines. |
| P. Buneman, S. Khanna, W.-C. Tan. *Why and Where: A Characterization of Data Provenance.* ICDT 2001, LNCS. [doi:10.1007/3-540-44503-X_20](https://doi.org/10.1007/3-540-44503-X_20) | ✓ Crossref | "Where" provenance is what a pinned citation records. |
| OpenLineage object model. https://openlineage.io/docs/spec/object-model | ⚠ page did not resolve. ✓ the [spec file on GitHub](https://github.com/OpenLineage/OpenLineage/blob/main/spec/OpenLineage.json) was opened | Core types: RunEvent, JobEvent, DatasetEvent, Run, Job, Dataset, each with facets. A later export option. |

## 8. Content addressing and identifiers

| Reference | Status | Use |
|---|---|---|
| R. C. Merkle. *A Digital Signature Based on a Conventional Encryption Function.* CRYPTO '87, LNCS (volume dated 1988). [doi:10.1007/3-540-48184-2_32](https://doi.org/10.1007/3-540-48184-2_32) | ✓ Crossref | Hash trees: a root over each revision's unit hashes, and the event chain. |
| S. Quinlan, S. Dorward. *Venti: a new approach to archival storage.* USENIX FAST 2002. https://www.usenix.org/legacy/publications/library/proceedings/fast02/quinlan.html | ✓ opened | Blocks addressed by content hash, with a write-once policy: the model for the blob store. |
| IETF. *RFC 9562: Universally Unique IDentifiers (UUIDs).* Proposed Standard. https://www.rfc-editor.org/rfc/rfc9562 | ✓ opened | UUIDv8 (custom layout) for unit ids derived from SHA-256 (ADR 0001). |

## 9. Document control (standards are paywalled: identity checked, contents not read)

| Reference | Status | Mechanisms we implement (no compliance claim) |
|---|---|---|
| ISO 9001:2026, Quality management systems, Requirements | ✓ published: [DNV news](https://www.dnv.com/news/2026/new-edition-of-the-quality-management-system-standard-iso-9001-released/) opened (first update since 2015; familiar structure kept). ISO's own pages returned HTTP 403 to automated access. ⚠ The date of 16 September 2026 comes from an NSF article title seen in search results (that page also returned 403). ⚠ Clause numbering, including 7.5 "Documented information", not verified for the 2026 edition | Identification, approval, version control, prevention of unintended use of obsolete documents, retention |
| SAE AS9100D, Quality Management Systems, Requirements for Aviation, Space and Defense Organizations | ✓ SAE page exists (content paywalled) | Same as ISO 9001, plus configuration management expectations |
| ECSS-M-ST-40C Rev.1, Configuration and information management (6 March 2009) | ✓ [ecss.nl page](https://ecss.nl/standard/ecss-m-st-40c-rev-1-configuration-and-information-management/) opened; the document itself was not downloaded (registration required) | Document identification and status, configuration baselines, change records |
| IEC 82045-1:2001, Document management, Part 1: Principles and methods | ✓ [IEC webstore page](https://webstore.iec.ch/publication/7508) (Edition 1.0, 2001-09-26, 67 pages, TC 3) | Document metadata across the life cycle, versions and revisions, status |
| ISO 15489-1:2016, Information and documentation, Records management, Part 1: Concepts and principles | ✓ title via [Wikipedia](https://en.wikipedia.org/wiki/ISO_15489); ⚠ the ISO page returned 403, so current status not verified | Records retention and disposition, evidence integrity |

## 10. Licensing

| Reference | Status |
|---|---|
| Apache License 2.0. https://www.apache.org/licenses/LICENSE-2.0 | ✓ opened |
| Developer Certificate of Origin 1.1. https://developercertificate.org/ | ⚠ host did not resolve; ✓ the same text was verified in the [Linux kernel documentation](https://www.kernel.org/doc/html/latest/process/submitting-patches.html) |

## 11. Implementation facts used in the ADRs

| Fact | Source | Status |
|---|---|---|
| Qdrant can set or overwrite payload on all points that match a filter | https://qdrant.tech/documentation/manage-data/payload/ | ✓ opened |
| Qdrant payload indexes: `integer` (match and range), `datetime` (range, since v1.8.0) | https://qdrant.tech/documentation/manage-data/indexing/ | ✓ opened |
| Qdrant's IDF modifier for sparse vectors depends on the documents currently stored | same page, "IDF Modifier" | ✓ opened |
| Qdrant supports sparse vectors and multivectors (late interaction) | https://qdrant.tech/documentation/manage-data/vectors/ | ✓ opened |
| `qdrant-client` 1.20.0 (2026-10-22) requires Python ≥3.10; `llama-index-core` 0.14.26 requires Python ≥3.11 | PyPI JSON API | ✓ |
| LangChain `index()` cleanup modes `incremental`, `full`, `scoped_full` | `langchain_core/indexing/api.py` on GitHub | ✓ opened |
| LlamaIndex `DocstoreStrategy` values | `llama_index/core/ingestion/pipeline.py` on GitHub | ✓ opened |

## 12. Benchmark datasets (licences)

| Dataset | Licence (from the Hugging Face dataset card) | Use in M5 |
|---|---|---|
| [VersionQA-Software](https://huggingface.co/datasets/VersionRAG/VersionQA-Software) | Questions, gold answers and chunking: CC BY 4.0. The corpus mixes licences: BSD-3-Clause, MIT, Apache-2.0, PSF, CC BY 4.0, PostgreSQL, and GPLv2 for Wireshark | Allowed with attribution. Download at run time; never commit corpus files; leave the GPLv2 files out of any cached subset |
| [VersionQA-Legal](https://huggingface.co/datasets/VersionRAG/VersionQA-Legal) | Legislation: Open Government Licence v3.0. Questions and answers: CC BY 4.0 | Optional, with attribution |
| TimelyQABench | ⚠ no licence statement found in the lines of the README checked | Not used until checked |
