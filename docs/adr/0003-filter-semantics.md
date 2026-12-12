# ADR 0003: Filter semantics (current, as of a date, a given revision)

- Status: Accepted (2 December 2026). The project owner accepted the frozen-past rule (D7). The
  predicate and release rules are implemented in `revcite.validity` (M1) and tested against a
  reference model. M3 implements the retrieval filters and the citation check; see
  [Implementation notes (M3)](#implementation-notes-m3).

## Context

The brief asks for three retrieval modes:

- current only (the default);
- "as of" a date, in valid time or in recorded time;
- a specific revision.

The filters must run inside the vector store, before ranking. A filter applied after ranking loses
recall: if the top-k hits are mostly superseded passages, filtering them afterwards leaves too few.
They must also be correct without background jobs, and consistent with the safe-replace switch
(ADR 0002).

Two time axes, as in temporal databases (Jensen and Snodgrass, 1999; SQL:2011):

- **Valid time.** When a revision is in force in the real world: its effective period. The host may
  supply it, for example "effective 30 April 2025".
- **Recorded time** (transaction time). When revcite recorded something: when it released a revision,
  ended one, or cancelled one. Always taken from revcite's clock; never supplied by the caller.

## Decision

### Fields

Every unit carries the fields defined in ADR 0001:

| Field | Meaning | While writing | After release |
|---|---|---|---|
| `rc_state` | `writing` or `ready` | `writing` | `ready` |
| `rc_rec_from` | recorded time of the release (switch time T) | `END` | T |
| `rc_rec_to` | recorded time revcite stopped asserting the revision (cancelled, purged) | `END` | `END`, unless cancelled |
| `rc_val_from` | start of validity; never changes after release | host value, or `END` | effective date |
| `rc_val_to` | end of validity | `END` | `END` until superseded or withdrawn |
| `rc_val_to_rec` | recorded time at which `rc_val_to` last changed | `END` | T of that change |
| `rc_val_to_prev` | value of `rc_val_to` before its last change | `END` | previous value |

`rc_val_to_prev` exists so that the filters stay exact during a switch window too (see "Why this is
exact").

### One predicate for all modes

A unit is **visible at recorded time r and valid time v** when all of the following hold:

```
rc_state = ready
AND rc_rec_from <= r AND r < rc_rec_to
AND rc_val_from <= v
AND ( (rc_val_to_rec <= r AND rc_val_to      > v)      -- end of validity as known at r: the latest value
   OR (rc_val_to_rec >  r AND rc_val_to_prev > v) )    -- or, before that change was recorded, the previous value
```

| Call | r | v | Plain meaning |
|---|---|---|---|
| `filter()` / `filter(current=True)` | now | now | What is in force now, as revcite knows it now. |
| `filter(as_of=t, time="valid")` | now | t | What was (or will be) in force at t, as revcite knows it **now**. Later backdated releases count. Use it for "which revision applied to the contract signed on t". |
| `filter(as_of=t, time="recorded")` | t | t | What revcite would have answered for "current" at t. Use it to reproduce or audit a past answer. |
| `filter(revision=(doc, label or seq))` | – | – | `rc_doc = k AND rc_seq = s AND rc_state = ready`. Includes drafts and superseded revisions, as long as their units are still indexed. |
| `filter(include_drafts=True)` | now | now | The predicate, OR'd with `rc_state = ready AND rc_rec_from = END AND rc_rec_to = END` (reviewers' view). |

- Every filter can be restricted to a namespace (`rc_ns`) and to a list of documents.
- revcite's filter is always combined with the host's own filter by logical AND. It can only narrow the
  host's filter, never widen it.
- `now` is captured once, when the filter object is built. Reuse the same object for all sub-queries of
  one answer to keep one consistent view.

### Why a superseded revision keeps `rc_rec_to = END`

Supersession is a **valid-time** event: the old revision really was in force until its successor
started, and that history stays true. If supersession set `rc_rec_to`, the as-of-valid mode (`r = now`)
could never return a superseded revision for a past date. Only cancellation and purge set `rc_rec_to`.

### The "frozen past" rule

One interval per revision (plus one previous end value) is enough to answer all three modes exactly,
under one rule:

> **A valid-time boundary that has already passed cannot be changed. A boundary still in the future can.**
> `rc_val_from` never changes after release.

| Operation | Allowed? |
|---|---|
| Ordinary release (effective now) | Yes. Ends the revision in force, whose end is `END` or in the future. |
| Future-dated release | Yes. Same; the visible switch happens on the effective date without any write. |
| Backdated release (effective date in the past) | Yes, if the revision in force on that date still has `valid_to = END` and the date is not before its `valid_from`. Its end is set once, to the past date. |
| Withdrawal, now or backdated | Yes, if the revision in force has `valid_to = END` or a future value. A scheduled future revision must be cancelled first, or in the same call (`cancel_scheduled=True`). |
| Cancel a released revision that is not yet in force | Yes. Sets its `rc_rec_to`; restores the predecessor's end (a future boundary). |
| Reschedule a future effective date | As cancel plus release again (new `seq`, same file). `rc_val_from` itself is never edited. |
| Backfill a revision older than every existing one | Yes. Its own `valid_to` is the earliest revision's `valid_from`; nothing else changes. |
| Insert a revision between two revisions whose shared boundary has passed | **No:** `HistoryConflict` in the MVP. Workaround: backfill in reverse chronological order. |
| Correct the dates of history (a past boundary) | **No** in the MVP. Record a new revision or a withdrawal instead, as document control expects. |

### Why this is exact

The filters need the end of validity **as known at r**. The payload stores the latest end
(`rc_val_to`), when it was recorded (`rc_val_to_rec`), and the value before it (`rc_val_to_prev`).

- **When r ≥ `rc_val_to_rec`:** the latest value applies. This is exact by construction.
- **When r < `rc_val_to_rec`:** the previous value applies. The true value at r might be an even older
  one, but the frozen-past rule guarantees that every older value was still in the future when it was
  replaced, so it is later than `rc_val_to_rec`, which is later than r.
  - **As of recorded time (v = r):** "greater than v" gives the same answer for every candidate value.
  - **Current and as of valid time (r = now):** only the change being switched right now can be
    unrecorded, and its previous value is exactly `rc_val_to_prev`.

So all three modes are exact, including during the δ window of a switch.

Arbitrary pairs (known at an old r, valid at an unrelated v) are **not** offered: with this
representation they can be wrong after a future boundary was rescheduled. Full bitemporal history is out
of scope (see the end of this ADR).

## Worked examples

All revisions belong to one document. Times are in 2026, UTC.

**1. Immediate replace.** v1 has been in force since 10 Jan. v2 is committed on 5 Mar at 10:00:00.000;
revcite picks T = 10:00:02.000.

- After the switch writes: v1 has `val_to = T`, `val_to_rec = T`, `val_to_prev = END`. v2 has
  `rec_from = T` and `val_from = T`.
- Current at 10:00:01 returns v1: before T, v1's previous end (`END`) applies. Current at 10:00:02
  returns v2.

**2. Future effective date.** v2 is released on 5 Mar, effective 1 Apr. v1 gets `val_to = 1 Apr`.

| Query | Result |
|---|---|
| Current on 20 Mar | v1 |
| Current on 2 Apr | v2. Nothing was written on 1 Apr. |
| As of 2 Apr, valid time, asked on 20 Mar | v2 (as known now) |
| As of 3 Mar, recorded time | v1 |
| Status of v2 on 20 Mar | `pending` |

**3. Backdated release.** v2 is released on 5 Mar, effective 1 Mar.

| Query | Result | Why |
|---|---|---|
| As of 3 Mar, valid time, asked on 6 Mar | v2 | As known now, v2 was in force on 3 Mar |
| As of 3 Mar, recorded time | v1 | What revcite showed on 3 Mar |

**4. Withdrawal.** v2 is withdrawn on 1 May.

| Query | Result |
|---|---|
| Current on 2 May | nothing |
| As of 15 Apr, valid time | v2 |
| A citation to v2 checked on 2 May | `withdrawn` |

**5. Rejected insertion.** On 1 Jun, someone tries to insert a revision effective 1 Feb between
v1 [10 Jan, 1 Mar) and v2 [1 Mar, …). v1's end (1 Mar) has passed, so the call raises `HistoryConflict`.

## Translation per store

The adapters get the predicate as a small expression tree (And, Or, Eq, In, Range) and translate it.

**Qdrant**, with R and V as integer milliseconds:

```json
{"must": [
  {"key": "rc_state",    "match": {"value": "ready"}},
  {"key": "rc_rec_from", "range": {"lte": R}},
  {"key": "rc_rec_to",   "range": {"gt": R}},
  {"key": "rc_val_from", "range": {"lte": V}},
  {"should": [
    {"must": [{"key": "rc_val_to_rec", "range": {"lte": R}}, {"key": "rc_val_to",      "range": {"gt": V}}]},
    {"must": [{"key": "rc_val_to_rec", "range": {"gt": R}},  {"key": "rc_val_to_prev", "range": {"gt": V}}]}
  ]}
]}
```

**SQL** (pgvector, and similar for LanceDB filter strings):

```sql
WHERE rc_state = 'ready'
  AND rc_rec_from <= :r AND rc_rec_to > :r
  AND rc_val_from <= :v
  AND ((rc_val_to_rec <= :r AND rc_val_to > :v)
    OR (rc_val_to_rec >  :r AND rc_val_to_prev > :v))
```

Qdrant's nested should and must clauses are confirmed by the conformance suite (M3), in Qdrant's
local mode and against a real Qdrant v1.20.3 server (single node, 3 December 2026). Chroma's `$or` is
to be confirmed when its adapter exists.

## Citation check

`check(citation)` resolves the cited `(doc, seq)` in the registry at the time of the check.

| Status | Meaning |
|---|---|
| `fresh` | The cited revision is current. |
| `superseded` | Another revision is current. Returns its `seq` and label, and `text_still_present`: whether the cited unit's hash exists among the current revision's units. |
| `withdrawn` | No revision is current, and the latest one was ended by withdrawal. |
| `pending` | The cited revision is released but not yet in force. |
| `draft` | The cited revision is registered but not released, for example while it awaits approval (M4). |
| `cancelled` | The cited revision was cancelled before it took effect. |
| `archived` | As superseded or withdrawn, and its units are no longer indexed. The citation still resolves. |
| `purged` | The document was erased. Only a content-free tombstone remains. |
| `unknown` | No such document or revision in this registry, a different content id, or a revision that was never released (still being written, or aborted). The result says which. |

Each result also carries `was_current_when_cited`: `visible(t, t)` for the cited revision, with t the
citation's `recorded_at`. It catches citations produced from a stale index.

## Edge cases

- **Clock skew.** Reader and writer clocks must agree within δ (ADR 0002).
- **Before the first release.** An as-of date earlier than the first release returns nothing. That is
  not an error.
- **Archived revisions.** As-of over an archived revision returns nothing for that document, because its
  units are gone. `reg.resolve(doc, at=t, time=...)` still tells which revision should have applied. The
  conformance tests compare `resolve()` with what the backend returns.
- **Adopting an existing index.** Adopted documents become revision 1 without re-embedding.
  - `recorded_at` defaults to the time of adoption.
  - The host may import its own earlier timestamp; the event then marks it as imported.
- **Units and precision.** Times are milliseconds and intervals are half-open, so a boundary instant
  belongs to the later revision.

## Out of scope for the MVP

- **Overlapping amendments,** as in TimelyRAG: acts that change parts of another act. Model each act as
  its own document; an "amends" relation can come later.
- **Ranking by time** (decay, recency boosts). That is the host's ranker.
- **Full bitemporal history** with arbitrary (known-at, valid-at) pairs and corrections of past
  boundaries.

## Consequences

- Seven integer range conditions and one or two equality conditions per query, all on indexed fields.
  M5 measures the overhead (target: under 10% added latency).
- The filter does not need the registry, except for label lookups. Retrieval keeps working while the
  registry is busy.
- The frozen-past rule is visible to users as `HistoryConflict` errors on rare operations. Document it
  with the workaround.

## Implementation notes (M3)

### The filter API

`Registry.filter()` returns a `RevisionFilter`: the expression for the store (`expr`), the mode, and
the two times it fixed.

| Call | Mode | Recorded time r | Valid time v |
|---|---|---|---|
| `filter()` | `current` | now | now |
| `filter(as_of=t)` | `valid` | now | t |
| `filter(as_of=t, time="recorded")` | `recorded` | t | t |
| `filter(revision=(namespace, doc_id, label or seq))` | `revision` | none | none |

- "Now" is `Registry.now()`, fixed when the filter is made. Use one filter for all the searches
  behind one answer, so that they all see the same moment.
- A revision filter is `rc_doc = key AND rc_seq = n AND rc_state = ready`.
  - It needs the registry once, to turn the label into a number.
  - The revision must be ready: not being written, not aborted.
  - It selects nothing once retention has removed the revision's units.
- `namespace=` and `documents=` narrow any mode, by AND. Documents are (namespace, doc_id) pairs and
  become document keys. Unknown documents match nothing (`NOTHING`); they never lift the restriction.
- `revision=` and `as_of=` cannot be combined (`ValueError`).

### Combining with the host's filter

revcite's filter is always ANDed with the host's filter, never used instead of it, so access control
stays with the host.

- In revcite's own language: `RevisionFilter.and_(*conditions)`.
- In Qdrant: `revcite.adapters.qdrant.combine(host_filter, rf.expr)` returns
  `Filter(must=[host_filter, revcite_filter])`. The host's filter is nested whole, so its own `should`
  and `must_not` clauses keep their meaning.

### Context lookups

`filters.same_revision_as(hit)` matches the units of the hit's revision (`rc_doc`, `rc_seq`,
`rc_state = ready`). Use it together with the host's own conditions (same page, neighbouring chunks),
so that neighbours never come from another revision. It also works for a superseded revision, which
as-of answers need.

### The filter language

M3 adds two things:

- `In(field, values)`. In Qdrant it becomes `MatchAny`; a list that mixes text and integers becomes
  an OR of equalities.
- `NOTHING`, a condition that matches no unit.

An empty `In` or `Or` is refused, because stores disagree on what it means.

### Pinning

`Registry.pin(payload, point_id=None, locator=None)` turns a search hit into a `Citation`: namespace,
doc_id, revision number, content id, label, locator, unit hash, and `recorded_at` (the registry's
now).

- The locator comes from revcite's unit records when the point id is given. Otherwise the caller
  passes it; adopted documents have no unit records.
- `pin()` refuses a hit whose revision is unknown or was never released, or whose `rc_rev` differs
  from the registry's content id.
- A citation can be stored as a dict (`to_dict()`) or as a URI:
  `revcite:<namespace>/<doc_id>@<seq>?at=<ms>&rev=…&label=…&unit=…#page=…&chunk=…`. Every part is
  percent-encoded, so ids containing `/`, `@`, `#` or `?` survive the round trip.

### Checking

`Registry.check(citation)` and `Registry.check_all(citations)`:

- **Status.** It follows the table above, from the cited revision's status now. If nothing is in force
  and the latest revision that took effect was withdrawn, a citation of an older revision also
  reports `withdrawn`.
- **Clarified in M3.** `draft` means registered but not released. A citation that names a revision
  still being written, or an aborted one, reports `unknown` with a reason; `pin()` never produces such
  a citation. The other reasons for `unknown`: no such document, no such revision, a different content
  id, an invalid namespace or doc_id.
- **`current_seq`, `current_label`:** the revision in force now, if any.
- **`text_still_present`:** whether a unit with the cited hash exists in the revision in force now,
  in any store. It is `None` when the citation has no unit hash, or when that revision has no unit
  records (an adopted or registry-only revision).
- **`was_current_when_cited`:** `visible(t, t)` for the cited revision, with t the citation's
  `recorded_at`.
- **`purged`** cannot occur until purge exists (M4). A purged document's doc_id is erased, so checking
  its citations will need a tombstone lookup; M4 decides how.

### Evidence

The conformance suite runs on the in-memory store, on Qdrant's local mode (dense and multi-vector
collections) and, when `REVCITE_QDRANT_URL` is set, on a real Qdrant server (passed on v1.20.3, single
node, 3 December 2026). It checks:

- for every mode at six probe times, the units a store returns belong exactly to the revisions that
  `resolve()` names, and those revisions are complete;
- revision filters by label and by number, and namespace and document scopes;
- that context lookups stay inside the hit's revision;
- that a filter keeps the moment it was made.

Mutation checks M14 to M26 were run in milestone M3 (deliberate breakage, all caught by the tests).

## Implementation notes (M4)

`validity.plan_withdrawal()` and `validity.plan_cancel()` implement the rows of the frozen-past table
for withdrawal and cancellation:

- **Withdrawal.** The revision in force at the withdrawal date ends there, with reason `withdrawn`. The
  date may be now, past or future, but not before the revision took effect.
  - A revision that took effect after that date: `HistoryConflict` (it would rewrite history).
  - A revision scheduled after that date: `HistoryConflict` ("cancel it first"), or
    `withdraw(cancel_scheduled=True)` cancels the scheduled revisions first, latest first.
  - An end that has passed, or passes before T, cannot change.
- **Cancellation.** The revision must take effect after T. It is retired at T (`retired_at`,
  `rc_rec_to`). If its predecessor's end was its start, the predecessor gets the cancelled revision's
  end back, with the same reason (`superseded` when a later revision follows, none when open-ended).
- **One change at a time.** A change of a revision that has not taken effect yet (a recorded time
  after now) blocks the next one with `HistoryConflict`; the lease normally prevents this already.

Evidence: the model-based property test of M1 now mixes releases (now, future, backdated, backfill)
with withdrawals (now, backdated, future) and cancellations. For 150 random histories it checks that
every probe time gives exactly what the registry showed then (as of recorded time) and what is known
now (as of valid time). The conformance suite checks the same in the stores, for the in-memory store
and Qdrant local mode, with probes after every store write.

## Open questions

- **DECISION:** accept the frozen-past rule and `HistoryConflict` for the MVP.
- Should as-of in valid time also be offered with "known at t" for audits of past answers about other
  dates? Not exact in this representation; revisit only with a real use case.
