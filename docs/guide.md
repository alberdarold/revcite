# revcite user guide

A tour of the library, from registering a file to checking a citation months later. The
[API reference](api.md) lists every public name; the [ADRs](adr/README.md) explain the design.

## Register files and read the history

```bash
uv sync
uv run revcite --registry ./.revcite plan Spec-RevA.pdf -d SPEC-104
uv run revcite --registry ./.revcite register Spec-RevA.pdf -d SPEC-104 --label "Rev.A"
uv run revcite --registry ./.revcite register Spec-RevB.pdf -d SPEC-104 --label "Rev.B" \
    --valid-from 2027-01-01T00:00:00Z
uv run revcite --registry ./.revcite revisions -d SPEC-104
uv run revcite --registry ./.revcite log --verify
```

```python
from revcite import Registry

with Registry.open("./.revcite") as reg:
    plan = reg.plan("kb1", "SPEC-104", "Spec-RevA.pdf", text=extracted_text)
    print(plan.decision)  # new_document, new_revision, identical, duplicate_of, ...
    revision = reg.register(plan, "Spec-RevA.pdf", label="Rev.A")
    current = reg.resolve("kb1", "SPEC-104")  # in force now
    report = reg.verify_log()  # hash chain and tables
```

## Replace an indexed revision safely

```python
from qdrant_client import QdrantClient, models

from revcite import Locator, Registry
from revcite.adapters.qdrant import QdrantAdapter  # pip install revcite[qdrant]

client = QdrantClient(url="http://localhost:6333")
text = QdrantAdapter(client, "kb1_text", name="text")

with Registry.open("./.revcite") as reg:
    reg.recover([text])  # at start-up: finish whatever a crash left half done
    plan = reg.plan("kb1", "SPEC-104", "Spec-RevB.pdf", text=extracted_text)
    with reg.begin(plan, "Spec-RevB.pdf", [text], label="Rev.B") as txn:
        for chunk in chunks:  # your own parsing, chunking and embedding
            unit = txn.unit_payload(Locator(page=chunk.page, chunk=chunk.index))
            point = models.PointStruct(
                id=unit.unit_id, vector=chunk.vector, payload={**chunk.payload, **unit.fields}
            )
            client.upsert("kb1_text", points=[point])
        txn.commit()  # until here the new units are invisible; both revisions flip at one instant
```

Leaving the `with` block without `commit()` aborts the revision.

`plan()` writes nothing. With the extracted `text`, it can also suggest that an unknown file is
probably a revision of an existing document (a renamed file, for example). By default revcite only
suggests and never links documents by itself (see `auto_link` under revision detection).

## Retrieval and citations

```python
from revcite import Citation, Registry
from revcite.adapters.qdrant import combine

with Registry.open("./.revcite") as reg:
    versions = reg.filter()  # in force now
    # versions = reg.filter(as_of=when)  # in force at a date, as known now
    # versions = reg.filter(as_of=when, time="recorded")  # what was answered at that date
    # versions = reg.filter(revision=("kb1", "SPEC-104", "Rev.A"))  # one revision
    hits = client.query_points(
        "kb1_text", query=vector, query_filter=combine(your_filter, versions.expr), limit=5
    ).points
    citations = [reg.pin(hit.payload, point_id=str(hit.id)) for hit in hits]
    saved = [c.to_uri() for c in citations]  # revcite:kb1/SPEC-104@2?at=...#page=12&chunk=40

    # Later, for example when the answer is shown again:
    for result in reg.check_all(Citation.from_uri(uri) for uri in saved):
        print(result.status, result.current_label, result.text_still_present)
```

- `combine()` ANDs revcite's filter with your own Qdrant filter. It never replaces it, so your access
  rules still apply.
- `revcite.filters.same_revision_as(hit)` keeps context lookups (same page, neighbouring chunks)
  inside the hit's revision.
- `check()` reports `fresh`, `superseded`, `withdrawn`, `pending` and so on; the revision in force
  now; whether the cited text still exists in it; and whether the cited revision was in force when
  the citation was made.

A complete walk-through that runs offline, with Qdrant's local mode and stand-in embeddings:

```bash
uv run python examples/versioned_qa.py
```

```text
day 10: current (Rev.B released, not yet in force)
    Tighten the M8 flange bolts to 12 Nm in a cross pattern.  [pump-housing.pdf Rev.A, p. 4]
day 10: as of day 20
    Tighten the M8 flange bolts to 14 Nm in a cross pattern.  [pump-housing.pdf Rev.B, p. 4]
day 20: what applied on day 19, as known now
    Tighten the M8 flange bolts to 15 Nm in a cross pattern.  [pump-housing.pdf Rev.C, p. 4]
day 20: what was answered on day 19
    Tighten the M8 flange bolts to 14 Nm in a cross pattern.  [pump-housing.pdf Rev.B, p. 4]
...
checked on day 20: superseded; now in force: Rev.C; cited text still present: False
```

## Withdraw, cancel, purge and retention

```python
with Registry.open("./.revcite") as reg:
    reg.withdraw("kb1", "SPEC-104", [text])  # nothing in force from a moment from now
    reg.withdraw("kb1", "SPEC-105", [text], at=effective_date)  # or backdated, or in the future
    reg.cancel("kb1", "SPEC-106", "Rev.D", [text])  # a scheduled revision that never takes effect
    report = reg.purge("kb1", "cv-1234.pdf", [text])  # erasure request: units, files, metadata
    delete_page_images(report.unit_ids)  # what the host derived from the deleted points

    preview = reg.gc([text], keep_last=3)  # a dry run by default: what would be deleted
    reg.gc([text], keep_last=3, dry_run=False)  # deletes exactly what the dry run reported
```

- Withdrawal and cancellation switch every store at the same instant as the registry (ADR 0002). A
  store failure undoes them; `recover()` finishes or undoes an interrupted one.
- `purge()` refuses when another document holds the same original file, and names it;
  `include_duplicates=True` purges both. The log keeps only a content-free tombstone and still
  verifies.
- Old revisions are kept by default, because as-of answers need them, figures included. Deleting on
  replace is an opt-in per store (`retention="delete_on_supersede"`).

## What changed, and the document register

```python
changes = reg.diff("kb1", "SPEC-104", "Rev.A", "Rev.B", text=my_texts, summarize=my_llm_summary)
changes.counts  # {'unchanged': 41, 'changed': 2, 'added': 1, 'removed': 0}
[page for page in changes.pages if page.kind != "unchanged"]

reg.register_export("csv")  # also "json" (with the log head) and "prov-json" (W3C PROV)
```

```bash
uv run revcite --registry ./.revcite export --format prov-json -o register.prov.json
uv run revcite --registry ./.revcite plan "Pump manual Rev.B.pdf"
# label in the name: Rev.B (document part: Pump manual)
# pending link to: default/Pump manual Rev.A.pdf revision 1
```

## Is a new file a revision of an old one?

A renamed revision used to become a new document, with the old revision still in force. `plan()`
now checks, cheapest and most certain first: the same bytes or words, the host's source id, the
document number and revision code in the header, a text fingerprint, and the overlap of the
document's chunk vectors with documents in force (through a probe on the host's store).

```python
from revcite import extract_identifiers
from revcite.adapters.qdrant import QdrantProbe

probe = QdrantProbe(client, "chunks", model="my-embedding-model", name="text")
plan = reg.plan(
    "kb1",
    "Pump spec issue C.pdf",
    data,
    text=text,
    identifiers=extract_identifiers(text),
    vectors=chunk_vectors,
    probe=probe,
)
plan.outcome  # unsure, duplicate or new_document (new_revision only with auto_link=True)
plan.evidence  # which layers fired, the scores, the thresholds, the detector version
txn = reg.begin(plan, data, [text_store])  # registers the file; a pending link changes no store

for link in reg.pending_links("kb1"):  # the review queue: nothing waits for it
    reg.confirm_link(link.link_id, [text_store], actor="u-17")  # or reject_link / undo_link
reg.disclose(citations).text()  # "This answer may involve two versions of one document: ..."
```

- `plan_batch()` plans a night batch in an order that does not depend on the input order.
- Automatic links are off by default: every link stays pending until someone confirms it, and
  answers disclose the pair. `auto_link=True` lets revcite link a revision by itself when one
  candidate meets a rule; it made 2 false links in 212 in the M6 benchmark (limit 0.5%).
- **Plan for someone to work the queue.** Until a link is confirmed, both documents stay in force and
  both can be retrieved. The optional add-on
  [`revcite-judge`](../addons/revcite-judge/README.md) orders the queue and suggests verdicts.
- The vector thresholds belong to one embedding model. With your own model, vector overlap only
  flags files for review until you recalibrate with your reviewers' labels
  (`export_link_labels()`).
- Design: [ADR 0007](adr/0007-revision-detection.md). Measured in
  [bench/REPORT-M6.md](../bench/REPORT-M6.md).


## Let a program decide a pending link

Nothing decides by itself: without this call, revcite behaves as described above. A decider of
your own (a rule or a model) looks at the pair; revcite checks its answer against the facts,
applies it and keeps who decided. How often a given decider is right is not tested yet.

```python
from revcite.deciding import Answer, LinkDecision, blockers, doubts, link_basis

decisions = []
for link in reg.pending_links("kb1"):  # oldest file first
    basis = link_basis(reg, link)  # which revisions are compared; take it before judging
    if basis is None or blockers(reg, link):
        continue  # stays pending, and answers disclose the pair
    answer = my_decider(link)  # Answer.REVISION, Answer.DIFFERENT or Answer.UNSURE
    decisions.append(LinkDecision(link.link_id, answer, "my-decider/1", basis))
    reg.record_decision(decisions[-1])  # changes nothing: a trial run stops after this loop

for decision in decisions:  # all pairs are judged, so doubts() sees two targets of one file
    link = reg.link(decision.link_id)
    if link.state == "pending" and not blockers(reg, link) and not doubts(reg, link):
        reg.apply_decision(decision, [text_store])
```

- A late older revision never replaces the current one, whatever the decider says
  (`DecisionRefused`, see `blockers()`). A document that changed meanwhile gives `StaleDecision`.
- Everything can be reversed: `undo_link()` for a link, `reopen_link()` for "different".
- `reg.link_decisions()` lists the decisions. They are never stored as reviewers' labels.
- `reg.disclose(citations).automatic_text()` names links made without a person, if you want to
  show them.
- The add-on [`revcite-judge`](../addons/revcite-judge/README.md) has a ready decider that asks
  language models. So far it only records what it would do.
- Design: [ADR 0010](adr/0010-automatic-decisions.md).

## Compatibility

revcite is built to be independent of the vector store and the platform, within these limits:

- **Vector stores.** revcite never stores vectors. A store can work with revcite if it can:
  1. keep small integer and keyword fields on each point;
  2. filter a search, before ranking, by AND/OR combinations of equality and integer range
     conditions;
  3. count the points that match a filter;
  4. update fields on the points that match a filter, or return their ids so revcite can update
     them by id.

  Qdrant is the first adapter (M2), tested in local mode and against a Qdrant v1.20.3 server
  (single node; replicated setups are untested). LanceDB, pgvector and Chroma are planned. An
  index with no metadata filtering (a bare FAISS index, for example) is not supported unless the
  host adds a metadata layer.
- **Registry storage.** A SQLite file on a local disk: one host, several processes allowed.
  SQLite's WAL mode does not work over a network filesystem, so NFS or SMB shares are not
  supported. Postgres storage for several hosts is planned; the registry already reaches storage
  only through an interface.
- **Platforms.** Pure Python 3.11 or newer, standard library only, no compiled extensions.
  Developed and tested on macOS; CI also runs the tests on Linux and Windows.
- **Frameworks and languages.** No framework is needed. LlamaIndex and LangChain integrations will
  be optional extras. Other languages: an HTTP sidecar is planned after the MVP.
- **Clocks.** Readers and writers should share a synchronised clock (NTP); the safe switch relies on
  it (ADR 0002).

## Non-goals

- No chunking, no embedding, no LLM answering, no UI, no hosted service. The host application does
  these.
- No access control. The host application decides who may see what. revcite's filters are combined
  with the host's filters (logical AND) and never widen them.
- No ownership of vectors. The host writes its points. revcite supplies point ids and payload fields,
  checks counts and switches visibility.
- No compliance claims. revcite implements mechanisms that document-control standards describe: a
  register, revision identifiers, status, approval, retention and evidence protection. Using revcite
  does not make an organisation compliant with ISO 9001, AS9100, ECSS, IEC 82045, ISO 15489 or any
  other standard.

