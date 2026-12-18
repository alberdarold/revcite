<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/alberdarold/revcite/main/docs/assets/readme/hero-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/alberdarold/revcite/main/docs/assets/readme/hero-light.svg">
  <img alt="revcite: version control for the documents behind your RAG. Keep every revision straight in your vector store, and check any citation later." src="https://raw.githubusercontent.com/alberdarold/revcite/main/docs/assets/readme/hero-light.svg" width="100%">
</picture>

<p align="center">
  <a href="#get-started"><b>Get started</b></a>&nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="https://github.com/alberdarold/revcite/blob/main/docs/README.md">Docs</a>&nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="https://github.com/alberdarold/revcite/blob/main/examples/README.md">Example</a>&nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="https://github.com/alberdarold/revcite/blob/main/bench/README.md">Benchmarks</a>&nbsp;&nbsp;·&nbsp;&nbsp;
  <a href="https://github.com/alberdarold/revcite/discussions">Discussions</a>
</p>

<p align="center">
  <a href="https://github.com/alberdarold/revcite/actions/workflows/ci.yml"><img src="https://github.com/alberdarold/revcite/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://pypi.org/project/revcite/"><img src="https://img.shields.io/pypi/v/revcite?label=PyPI" alt="PyPI"></a>
  <img src="https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue" alt="Python 3.11 to 3.13">
  <a href="https://github.com/alberdarold/revcite/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-green" alt="Apache-2.0"></a>
  <a href="https://scorecard.dev/viewer/?uri=github.com/alberdarold/revcite"><img src="https://api.scorecard.dev/projects/github.com/alberdarold/revcite/badge" alt="OpenSSF Scorecard"></a>
</p>

<p align="center"><sub>Open source&nbsp;&nbsp;·&nbsp;&nbsp;No dependencies in the core&nbsp;&nbsp;·&nbsp;&nbsp;Your vectors stay yours&nbsp;&nbsp;·&nbsp;&nbsp;No model needed</sub></p>

**Your RAG answered from Rev.A. Rev.B has been in force since Monday.** A vector database stores chunks,
not revisions. revcite is a small Python library that sits next to it: it keeps the revision history of
every document, switches revisions safely, and gives you a filter that finds only the right one.

> [!NOTE]
> **Alpha (0.1.0).** The core is tested, also against a real Qdrant server, but interfaces may change
> before 1.0. Our benchmarks are pre-registered and we publish the failures too:
> [read them](#what-the-benchmarks-found) before you rely on revcite.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/alberdarold/revcite/main/docs/assets/readme/how-it-works-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/alberdarold/revcite/main/docs/assets/readme/how-it-works-light.svg">
  <img alt="Your pipeline parses, chunks and embeds. revcite works in four steps: register (a new document, or a revision of an old one?), switch (old out, new in, at one instant, safe in a crash), filter (only what is in force, now or as of a date), and cite (pin each source and check later if it still holds). Your vectors stay in your own store." src="https://raw.githubusercontent.com/alberdarold/revcite/main/docs/assets/readme/how-it-works-light.svg" width="100%">
</picture>

You keep your parser, your embeddings, your vector store and your model. revcite works with
**Qdrant** today, and with an in-memory store for tests.

## What you get

### The right answer for the right date

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/alberdarold/revcite/main/docs/assets/readme/timeline-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/alberdarold/revcite/main/docs/assets/readme/timeline-light.svg">
  <img alt="A timeline of one torque value. Rev.A says 12 Nm. Rev.B, 14 Nm, is released on day 10 for day 17. Rev.C, 15 Nm, is released late on day 20 and applies from day 18. Asked on day 10, the answer is 12 Nm. What applied on day 19 is 15 Nm, as known today. What was answered on day 19 was 14 Nm." src="https://raw.githubusercontent.com/alberdarold/revcite/main/docs/assets/readme/timeline-light.svg" width="100%">
</picture>

Each revision has a date from which it applies. revcite also remembers when you learned about it, so "what
applied on that day?" and "what did we answer on that day?" both have an answer. This is the story of the
[offline example](https://github.com/alberdarold/revcite/blob/main/examples/README.md).

### And the rest of the life of a document

| | |
|---|---|
| **Safe replace** | A new revision becomes visible only when all of it is written. After a crash the old one is still live, and `recover()` cleans up. |
| **Citations you can check** | A stored citation tells you later if it is fresh, superseded or withdrawn, and if the cited text still exists. |
| **Renamed files** | "Pump spec issue C.pdf" may be a revision of a file you have. revcite finds such pairs and puts them in a review queue. |
| **Decisions by a program** | A rule or model of yours may settle a pair in that queue. revcite refuses what contradicts the facts, records who decided, and can undo it. |
| **Withdraw, purge, retain** | Take a document out of force, erase it on request, or keep the last N revisions. Clean-up is a dry run by default. |
| **Audit trail** | A hash-chained event log, the original files, and a document register as CSV, JSON or W3C PROV-JSON. |

## Get started

```bash
pip install "revcite[qdrant]"        # the core alone: pip install revcite
```

Or see it work first, with no server and no model:

```bash
git clone https://github.com/alberdarold/revcite && cd revcite
uv run python examples/versioned_qa.py
```

### Add it to your pipeline

```python
from qdrant_client import QdrantClient, models

from revcite import Citation, Locator, Registry
from revcite.adapters.qdrant import QdrantAdapter, combine

client = QdrantClient(url="http://localhost:6333")
store = QdrantAdapter(client, "kb1_text", name="text")

with Registry.open("./.revcite") as reg:
    reg.recover([store])  # at start-up: finish whatever a crash left half done

    # 1. Index a new revision. Until commit() its points are invisible to every query.
    plan = reg.plan("kb1", "SPEC-104", "Spec-RevB.pdf", text=extracted_text)
    with reg.begin(plan, "Spec-RevB.pdf", [store], label="Rev.B") as txn:
        for chunk in chunks:  # your own parsing, chunking and embedding
            unit = txn.unit_payload(Locator(page=chunk.page, chunk=chunk.index))
            point = models.PointStruct(
                id=unit.unit_id, vector=chunk.vector, payload={**chunk.payload, **unit.fields}
            )
            client.upsert("kb1_text", points=[point])
        txn.commit()  # Rev.A and Rev.B switch at one instant

    # 2. Retrieve only what is in force (or as of a date, or one revision).
    versions = reg.filter()  # reg.filter(as_of=when), reg.filter(revision=(...))
    hits = client.query_points(
        "kb1_text", query=vector, query_filter=combine(your_filter, versions.expr), limit=5
    ).points

    # 3. Pin citations, and check them again whenever the answer is shown.
    uris = [reg.pin(hit.payload, point_id=str(hit.id)).to_uri() for hit in hits]
    # revcite:kb1/SPEC-104@2?at=...#page=12&chunk=40
    for result in reg.check_all(Citation.from_uri(u) for u in uris):
        print(result.status, result.current_label, result.text_still_present)
```

<details>
<summary><b>From the command line</b>: register files, read the history, check the log</summary>

```bash
revcite --registry ./.revcite register Spec-RevA.pdf -d SPEC-104 --label "Rev.A"
revcite --registry ./.revcite revisions -d SPEC-104
revcite --registry ./.revcite log --verify
revcite --registry ./.revcite export --format prov-json -o register.prov.json
```

</details>

The [user guide](https://github.com/alberdarold/revcite/blob/main/docs/guide.md) covers every feature.

## Is it for you?

**Yes, if** your answers come from controlled documents: work instructions, service manuals, SOPs,
specifications, drawings, policies, contracts or regulations. Also if you build a RAG platform and need
a version layer, or must show which source an answer used.

**No, if** your documents never change, or your index cannot filter on metadata. If every revision applies
from the moment you upload it, files keep their names and nobody asks about the past, a "latest" flag on
each chunk is enough. revcite is not a vector database and not a RAG framework.

How it differs from the LangChain and LlamaIndex indexing helpers, LanceDB versions, clamp-rag, kbvc and others:
[comparison](https://github.com/alberdarold/revcite/blob/main/docs/comparison.md).

## What the benchmarks found

We fixed the plan and the pass rules before each registered run. The data is synthetic, and no language
model writes answers: we measure the passages that are found.

| Question | Result | Rule met |
|---|---|---|
| Fewer wrong-revision answers than a "latest" flag? | stale 11.3% → 0.0%, two revisions mixed 10.4% → 0.0%, when renamed files are linked | yes |
| Are renamed files caught? | 98.3% go to review (target 99%); 50.8% of small and medium edits linked automatically (target 80%) | **no** |
| Is linking them automatically safe enough? | 2 wrong links in 212 (limit 0.5%), so it is off by default | **no** |
| Is a query as fast as with the flag? | +1 ms in the first run, above our 10% limit; a later run did not repeat it | **no** |
| Can a small local model help with the queue? | 2 of its 1,476 "revision" suggestions were wrong | yes |

**Someone must work the review queue.** If nobody confirms a renamed file, both documents stay in force. In
that test 6.1% of answers were stale and 40.1% mixed two revisions, close to having no detection. Each of
them was flagged.

**Letting a model decide is a trial.** The add-on
[`revcite-judge`](https://github.com/alberdarold/revcite/tree/main/addons/revcite-judge) records what it would
link and changes nothing. On development data 1 of 703 links was wrong (95% interval 0.03% to 0.80%, our
limit is 0.5%).

[All results, plans and reports](https://github.com/alberdarold/revcite/blob/main/bench/README.md).

## Principles

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>No ownership</h3>
      Your store keeps your vectors. revcite adds a few small fields to each point and gives back filters.
    </td>
    <td width="33%" valign="top">
      <h3>No surprises</h3>
      By default nothing links documents, deletes data or changes what is in force unless you ask for it.
    </td>
    <td width="33%" valign="top">
      <h3>No big claims</h3>
      We publish failed benchmarks. And using revcite does not make anyone compliant with a standard.
    </td>
  </tr>
</table>

## Roadmap

- **Next:** a pgvector adapter, and thin LlamaIndex and LangChain integrations.
  [Tell us which one you need](https://github.com/alberdarold/revcite/issues/new?template=feature_request.yml).
- **In trial:** letting a model decide the sure cases without a person. The add-on refuses `mode = "auto"`
  until a pre-registered test passes. It will stay off by default.
- **Later:** LanceDB and Chroma adapters, and Postgres storage for the registry.

## Learn more

- **[User guide](https://github.com/alberdarold/revcite/blob/main/docs/guide.md)** and **[API reference](https://github.com/alberdarold/revcite/blob/main/docs/api.md)**
- **[All docs](https://github.com/alberdarold/revcite/blob/main/docs/README.md)** and the **[architecture decisions](https://github.com/alberdarold/revcite/blob/main/docs/adr/README.md)**
- **[Comparison](https://github.com/alberdarold/revcite/blob/main/docs/comparison.md)** with nearby projects
- **[llms.txt](https://github.com/alberdarold/revcite/blob/main/llms.txt)**: the entry point for AI tools that read about revcite

## Contributing

We'd love your help. Start with [CONTRIBUTING.md](https://github.com/alberdarold/revcite/blob/main/CONTRIBUTING.md) (it also maps the repository), and
[AGENTS.md](https://github.com/alberdarold/revcite/blob/main/AGENTS.md) if a coding agent does the work. Ask questions in
[Discussions](https://github.com/alberdarold/revcite/discussions). Report a vulnerability
[in private](https://github.com/alberdarold/revcite/security/advisories/new), as
[SECURITY.md](https://github.com/alberdarold/revcite/blob/main/SECURITY.md) explains.

## License

[Apache-2.0](https://github.com/alberdarold/revcite/blob/main/LICENSE). Copyright 2026 The revcite Authors. To cite revcite
in research, use GitHub's "Cite this repository" button or [CITATION.cff](https://github.com/alberdarold/revcite/blob/main/CITATION.cff).
