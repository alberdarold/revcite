# How revcite compares

Checked against each project's documentation on 2 and 12 December 2026
([details](research/prior-art.md)); corrections welcome.

| | Per-document revisions | Safe switch, crash recovery | As-of retrieval | Citation check | Owns your vectors |
|---|---|---|---|---|---|
| **revcite** | yes | yes | valid and recorded time | yes | **no** |
| LangChain indexing API | no (hash dedup, cleanup) | no | no | no | no |
| LlamaIndex docstore strategies | no (upsert, dedup) | no | no | no | no |
| LanceDB or Deep Lake versions | whole table or dataset | atomic per table write | checkout of a whole table version | no | yes |
| A "latest" flag on each chunk | no history | no | no | no | no |
| [clamp-rag](https://pypi.org/project/clamp-rag/) (Qdrant) | commits per group of documents | flips flags; recovery not described | checkout of a past commit, not by date | no | no |
| [kbvc](https://github.com/Saiyam-Sandhir-Jain/kbvc) | commits of the whole knowledge base | not described | checkout of a past commit | explains where a vector came from | embeds and answers itself |
| [ragversion](https://github.com/sourangshupal/ragversion) | yes, with diffs | no | no | no | no |

Tools such as [ragfresh](https://github.com/nac7/ragfresh), [raghealth](https://github.com/vkk1978/raghealth)
and [rag-staleness-check](https://github.com/rimironenko/rag-staleness-check) answer another question: has
the index drifted from the source files? They keep no revisions and go well with revcite.

revcite is not a vector database and not a RAG framework: it is the version layer that sits
between them, and it is meant to work with whichever ones you use.

## When a "latest" flag is enough

If every revision takes effect the moment you upload it, files are never renamed, and nobody asks what
applied on an earlier date, a "latest" flag on each chunk gives the same answers as revcite (0% stale
for both in our steady-state scenario). With effective dates in the future or the past, renamed files
or "as of" questions, the flag gave 13% to 50% stale answers in our [benchmark](../bench/REPORT.md).
A flag also cannot check a citation that was shown in the past.
