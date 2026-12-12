# ADR 0002: Safe-replace protocol

- Status: Accepted (2 December 2026). The project owner accepted the restated guarantees (D5):
  G1 unconditional, G2 and G3 conditional and measured. The open questions are settled in M2.

## Context

A vector store has no transaction that spans many points. The three usual ways to replace a document
each leave a window or a residue:

| Pattern | What readers can see during the replace | If it fails half-way |
|---|---|---|
| Wipe, then re-index | Nothing for that document until the new points exist | The document disappears |
| Write the new revision, then delete the old one | Both revisions at once | Both revisions stay |
| Overwrite in place with deterministic ids | A mix of old and new; old points stay for good when the new revision has fewer units ("version tearing") | A mix of revisions |

The brief asks for four things:

- a new revision becomes visible only after all of it is written;
- a failure leaves the previous revision live;
- `recover()` converges;
- after the first commit, readers never see zero current revisions and never see two.

## Decision

Use multi-version visibility, in the spirit of database MVCC, driven by timestamps in each unit's
payload. Switch from the old revision to the new one at a time **T chosen slightly in the future**, so
that every write the switch needs has landed before any reader can observe it.

### Protocol

1. **`begin()`**
   - Takes a lease on the document (see Concurrency).
   - Stores the original file in the blob store.
   - Inserts the revision (`state = writing`, new `seq`) and logs `rev.begin`.
2. **The host writes the units.** For each unit, `txn.unit_payload(locator, unit_hash)` returns the
   `unit_id` and the `rc_*` payload fields. The host upserts its points with that id and those fields
   to each backend. New units are written **invisible**: `rc_state = writing`, `rc_rec_from = END`. No
   reader filter (ADR 0003) can match them.
3. **`commit()`**
   1. **Verify.** On every backend, count the points with `rc_doc = k`, `rc_seq = s` and
      `rc_state = writing`. The count must equal the number of units reported. If it does not, abort:
      the old revision stays live.
   2. **Plan.** Choose `T = now + δ` (δ defaults to 2 s and must exceed backend write latency plus clock
      skew). In one SQLite transaction, store the plan (T and the old payload values needed to undo it)
      and log `rev.switch_planned`.
   3. **Write B, end the old revision**, on every backend: on the old revision's points, set
      `rc_val_to = vf` and `rc_val_to_rec = T`, and copy the old value of `rc_val_to` into
      `rc_val_to_prev`. Here `vf` is the new revision's effective date; it defaults to T.
   4. **Write A, start the new revision**, on every backend: set `rc_state = ready`, `rc_rec_from = T`
      and `rc_val_from = vf` on the new revision's points.
      **All B writes finish on all backends before any A write starts.**
   5. **Confirm.** In one SQLite transaction, record the release at T and the end of the old revision,
      and log `rev.released` (with T, the unit count, `units_root` and the backends).
   6. **Wait.** Release the lease once T has passed, so the next operation on the document starts from a
      settled state. With `wait=True` (the default), `commit()` returns only after T, so the caller can
      read its own write.
   7. **Check lateness.** If any write landed after T, log `rev.switch_late` with the delay. Tests treat
      this as a failure.
4. **If anything fails before T**, revcite undoes A, then B, restoring the saved values. The old revision
   stays live and `rev.aborted` is logged.

Readers evaluate the filter with their own clock. The old revision stops matching and the new one starts
matching at the same instant T, whatever order the individual points were updated in, provided all
writes landed before T. A future effective date (`vf > T`) works the same way, except that the visible
switch happens at `vf`, with no write at that moment.

### Guarantees

- **G1, never two current revisions (safety).** Holds under every failure we inject, given:
  - each payload update is atomic per point;
  - the clocks of readers and writers differ by less than δ;
  - the order "all B before any A; undo A before B" is respected.

  Why: the new revision can be visible only where its A write landed; A starts only after every B has
  landed; and once B has landed, the old revision is hidden from T onwards.
- **G2, never zero current revisions after the first release (availability).** Holds whenever the switch
  writes land before T. If a backend fails for longer than δ, that backend shows no current revision for
  the document until `recover()` completes. The window is logged.
- **G3, no partial revision.** Readers see all units of the new revision or none, under the same
  condition as G2. During a late switch, a reader may see part of the new revision (never mixed with the
  old one).

The brief's acceptance criterion ("never zero, never two") cannot be guaranteed unconditionally on stores
without multi-point transactions. This ADR makes G1 unconditional and G2/G3 conditional and measured.
The order is deliberately **fail-closed**: when something breaks, revcite prefers showing nothing for a
document to showing a superseded revision next to the current one.

### Recovery

`recover()` is idempotent and safe to run at start-up and periodically.

| Finding | Action |
|---|---|
| A `writing` revision whose lease has expired | Delete its points by filter (`rc_doc`, `rc_seq`, `rc_state = writing`) on every backend; mark it `aborted`. |
| A switch plan without a confirmation, and `now < T − margin` | Undo A, then B; mark the revision aborted. |
| A switch plan without a confirmation, and `now ≥ T − margin` | Roll forward: finish B everywhere, then A, with the same T, then confirm. |
| Points with `rc_state = writing` and no registry row | Delete them. |
| Blobs that no revision references | Report only; `gc` deletes them. |

### Concurrency

- Only one replace per document runs at a time. `begin()`, `release()` and `withdraw()` take a lease row
  (owner and expiry; 15 minutes by default, renewable).
- A second caller on the same document fails fast with `ReplaceInProgress`, or waits up to a timeout.
- Different documents ingest in parallel. SQLite transactions stay short.

### Drafts, release, withdrawal, cancellation

| Call | What it writes | Effect |
|---|---|---|
| `commit(release=False)` | `rc_state = ready` only | A complete draft; nothing becomes current |
| `release()` later | B and A with a new T | As in a normal commit |
| `withdraw()` | B only | Ends the current revision and replaces it with nothing. Leaves zero current revisions, on purpose |
| `cancel()` | Sets `rc_rec_to = T` on a not-yet-effective release, and sets its predecessor's `rc_val_to` back (with `rc_val_to_rec` and `rc_val_to_prev` updated as in B) | A scheduled revision that never takes effect |

The rules on which valid-time boundaries may still change are in ADR 0003 ("frozen past").

### Stores without update-by-filter

Some stores can only update points by id; Chroma, for example, has no update by metadata filter.
There, the adapter first reads the ids that match the filter, then updates them in batches. Because
every value it writes takes effect only at T, batching is safe.

### Retention

The old revision's units stay after the switch, because as-of queries need them, until a retention
policy removes them. The revision then becomes `archived`.

- Policies: keep everything; keep the last N revisions; keep superseded units for D days; delete on
  supersede.
- Decided on 3 December 2026: the default is keep everything, for every store, page-image
  (multi-vector) collections included. Delete on supersede is an opt-in setting. Keep last N and keep D
  days come in M4.
- `gc(dry_run=True)` lists exactly what `gc()` would delete; a test checks that the two agree.

Keeping old revisions in the same collection changes corpus statistics. Qdrant's IDF modifier for sparse
vectors uses the documents currently stored, so a document revised many times inflates the frequency of
its own stable vocabulary. Retention, or a separate history collection (after the MVP), limits this. M5
measures it.

## Conformance suite (M2)

One suite runs against every adapter:

- an in-memory adapter for unit tests, which applies multi-point updates point by point, with yields, to
  imitate a non-atomic store;
- Qdrant, in local mode or Docker, for integration tests.

A **probe** thread queries the current revisions of each document at a high rate during every scenario.
It asserts that there is never more than one distinct revision (G1, always), and exactly one except
inside injected-fault windows (G2). It reports the length of each fault window.

| # | Injected failure | Expected outcome |
|---|---|---|
| F1 | Crash after some unit writes, before `commit()` | Old revision live; `recover()` deletes the partial units |
| F2 | Unit count mismatch at commit | Abort; old revision live |
| F3 | Backend error during B (second backend fails) | B undone on the first backend before T; old revision live |
| F4 | Backend error during A, after all B | Undo before T, old revision live. If undo is impossible before T: zero current (fail-closed), never two; `recover()` converges |
| F5 | Crash after the backend writes, before the registry confirmation | `recover()` rolls forward; registry and backends agree |
| F6 | Concurrent replace of the same document | Second caller rejected; never two plans for one document |
| F7 | Process restart at each step (simulated crash, registry reopened) | `recover()` converges; invariants hold |
| F8 | Reader clock ahead of the writer by less than δ | Still exactly one current revision |
| F9 | Writes delayed beyond δ | `rev.switch_late` logged; G1 holds; the G2 window is measured |

## Alternatives considered

| Alternative | Why not |
|---|---|
| Visibility from the registry: filter by an explicit list of current revisions | Exact and atomic, but the list holds one entry per document and grows with the corpus. Rejected as the default; a possible fallback for small corpora. |
| Collection aliases (blue/green per knowledge base) | An atomic swap, but it re-indexes everything for a one-document change. |
| A stored status flag flipped by a payload update | The same two-step problem, and future effective dates would need a scheduler. |
| Order A before B (fail-open) | Prefers availability to correctness. Rejected because serving a superseded revision next to the current one is the very failure revcite exists to prevent. Can be offered as an option later if users ask. |

## Consequences

- A replace costs:
  - N unit writes (done by the host);
  - per backend, one count and two filtered payload updates;
  - two SQLite transactions;
  - a wait of δ.
- Readers and writers need clocks within δ. Run NTP everywhere.
- Each adapter must support integer range filters, plus filtered payload updates or id lookup. The
  conformance suite checks this per store. Still to verify in M2: Qdrant local mode supports everything
  used here.

## Sketch of the API (not binding until the public API is frozen)

```python
reg = Registry.open("/path/to/registry")  # SQLite file + blobs/
plan = reg.plan(namespace="kb1", doc_id="ECSS-Q-ST-70-60C", file=path, text=extracted_text)
txn = reg.begin(plan, label="Rev.1", valid_from=effective_date, created_by="user:42")
for unit in host_units:  # chunking and embedding stay in the host
    p = txn.unit_payload(locator=Locator(page=unit.page, chunk=unit.index), unit_hash=unit.sha256)
    host_store.upsert(id=p.unit_id, vector=unit.vector, payload={**unit.host_payload, **p.fields})
txn.commit(adapters=[qdrant_text, qdrant_visual])  # verify counts, plan, B, A, confirm, wait
```

## Implementation notes (M2, 2 December 2026)

What the code in `src/revcite/replace.py` and `registry.py` does beyond the sections above, and why.

- **Filters of the two writes.**
  - B targets the predecessor's units by `(rc_doc, rc_seq)`.
  - A targets only the new units still in `rc_state = writing`.
  - Both are safe to repeat, which `recover()` relies on.
- **Undo is persisted before it starts.**
  - When a store fails during the switch, `commit()` first stores the status `undoing`, then
    deletes the new units everywhere, then restores the predecessor.
  - If that undo is interrupted, `recover()` finishes the undo. It never rolls an `undoing` switch
    forward: the undo may already have deleted new units in some stores.
  - A test caught this case before release; mutation M10 shows the suite detects a regression.
- **Leases.**
  - `begin()` takes a lease (15 minutes by default, renewable with `Transaction.renew()`).
  - `commit()` checks the lease before anything else and raises `LeaseLost` if another writer took
    over.
  - After the switch the lease is kept until T has passed. With `wait=False` it simply expires at T.
  - A new writer may take over an expired lease. The abandoned revision is then aborted and its
    invisible units are deleted. A pending switch always blocks new writers until `recover()` ran.
- **Late windows,** measured by the conformance suite. When the switch writes land after T (a slow
  store, a crash, a failed undo), readers can see:
  - no revision (fail-closed, G2 suspended);
  - part of one revision (G3 suspended): a late A or a late undo is applied point by point.

  Readers never see two revisions (G1). `rev.switch_late` records the delay.
- **Retention.**
  - Each store has its own policy, `keep` or `delete_on_supersede`.
  - Deletions run only after T: `commit()` waits when a store needs them, and `recover()` applies
    any that are still pending.
  - A revision becomes `archived` once every store has removed its units.
- **Adoption.** `adopt()` turns points a host already indexed into revision 1 without re-embedding:
  - it tags them with revcite's fields (still invisible), counts them, then switches;
  - the original file may be gone (`blob_present = false`; `rev_id` may be `None`);
  - an imported `recorded_at` dates the switch in the past and is marked `imported` in the log.
- **Switch delay δ.** Default 2 s. In Qdrant local mode the B and A writes together took a median of
  112 ms for 100 units, 164 ms for 1,000 and 340 ms for 5,000 (maximum 442 ms), with 20,000 other
  points in the collection (`bench/switch_latency.py`). On a Qdrant v1.20.3 server (single node,
  Docker) the same writes took 4.5, 19.6 and 83.2 ms (maximum 95.6 ms).

## Implementation notes (M4, 3 December 2026)

### Withdrawal and cancellation

`withdraw()` and `cancel()` follow the table "Drafts, release, withdrawal, cancellation" above. They
share one protocol:

1. **Record first.** In one registry transaction: check that nothing else is changing the document (no
   live lease, no pending switch, no pending operation), compute the change under the rules of ADR 0003,
   write the new values into the revision rows, store a `pending_ops` row (the values before and after,
   the stores to write, and T), take the lease, and append `rev.withdrawn` or `rev.cancelled`.
2. **Write the stores.** Each revision's points get the new `rc_val_to`, `rc_val_to_rec`,
   `rc_val_to_prev` and `rc_rec_to`. Every value takes effect only at T, so the order of the stores does
   not matter before T.
3. **Finish.** Delete the `pending_ops` row, keep the lease until T, wait for T if asked.

The order of revisions matters for a late write. A cancellation first hides the cancelled revision
(`rc_rec_to = T`), then gives its predecessor back its end. Applied late, point by point, this can hide
both revisions for a moment, never show both (G1).

Failures:

- **A store fails.** The operation is undone in the opposite order: the status `undoing` is stored first,
  the stores get the previous values back, the registry rows are restored, and `op.undone` is logged.
  Nothing changed, and the caller gets `SwitchAborted`.
- **The undo fails as well.** The caller gets `SwitchIncomplete`, and `recover()` finishes the undo. As
  with switches, an `undoing` operation is never rolled forward.
- **A crash.** `recover()` writes the stores again from the `pending_ops` row and finishes the operation.
  If T has passed by then, `op.late` records the delay.

New writers, withdrawals, cancellations and purges are refused while an operation is pending on the
document.

### Retention: `gc()`

- Policies, chosen per call: keep all (the default), `keep_last=N` (the N latest revisions that took
  effect, the current one included), `keep_days=D` (revisions that ended less than D days ago). A
  revision is kept if either rule keeps it. Stores with `delete_on_supersede` lose ended revisions
  whatever the policy.
- Never touched: current, scheduled and draft revisions, and documents being changed (live lease,
  pending switch or operation).
- Each deletion uses the same filter as retention after a switch and marks the store's rows removed. A
  revision with no units left anywhere is `archived`; its registry row and original file stay.
- Original files that no revision (other than aborted ones) refers to are deleted once older than
  `orphan_blob_age` (default one hour), and only while no lease is live. The age guards against a file
  that `begin()` has just stored but not yet registered.
- `dry_run=True` (the default) returns the same report that the real run would produce at that moment.
  The real run deletes exactly the reported items; a property test and a conformance scenario check this.

### Storage cost of keeping old page-image revisions

Every revision has its own points, so an unchanged page is embedded and stored again in each revision.
Measured with `bench/visual_storage.py` on a Qdrant v1.20.3 server (single node, Docker), right after
insertion and with the write-ahead log included:

| Pages per revision | Vectors per page | Raw float32 vectors | On disk per revision |
|---|---|---|---|
| 20 | 1,030 × 128 | 10.1 MiB | 22.7 MiB (about 1.1 MiB per page) |

The growth per revision was the same for revisions 1, 2 and 3. Sharing the points of unchanged pages
between revisions would need validity per unit instead of per revision; it is considered after the MVP
only if this cost matters in practice (see ADR 0006).

## Open questions

- Should `commit()` also check `units_root` against the store? That costs a scroll; perhaps as an
  option.
- Re-planning a late switch (a new T instead of the stale one) would shorten the late window, but
  needs A to be undone first so G1 still holds. Not needed for the MVP.
