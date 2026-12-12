# ADR 0008: A two-field filter for "in force now"

- Status: Proposed (M6, 3 December 2026). It does **not** change ADR 0003; making it the default
  for current questions needs the owner's decision.
- Implemented in M6 as an option: `Registry.filter(fast=True)` and `filters.in_force_now(t)`.

## Context

- **M5's result.** revcite's current filter (ADR 0003) evaluates seven conditions. In the
  registered M5 run it added 34% to the latest-only flag's latency at 100,000 units (about 1 ms
  per query), which failed M5's relative 10% rule.
- **The exploratory measurement.** A filter on two fields matched the flag: −3.0% / −2.7%.
- **Why two fields suffice.** For the current mode (r = v = now), visibility is one interval of
  time per revision under the frozen-past rule. For a revision whose link was undone (ADR 0007), it
  is one interval from the undo on.

## Decision

Every unit carries two more payload fields, both integers with a payload index:

| Field | Meaning |
|---|---|
| `rc_cur_from` | From when the revision is in force, as revcite knows it now |
| `rc_cur_to` | Until when |

`validity.current_window()` computes them from the six time fields, from the revision's last
change on:

- `start = max(recorded_at, valid_from, low)`.
- `end = min(retired_at, high)`.
- An empty window is `(END, END)`.

`high` and `low` depend on how the end of validity last changed:

| Case | `high` | `low` |
|---|---|---|
| The end never changed | `valid_to` | none |
| The previous end was still in the future when it changed (the frozen-past rule) | `max(valid_to, valid_to_recorded_at)` | none |
| After an undone link | `valid_to` | `valid_to_recorded_at` |

The same writes that change the time fields keep both fields up to date. No write happens at the
effective date:

- a new revision's units get both fields at switch A;
- switch B sets `rc_cur_to` on the predecessor, and an undo of the switch restores it;
- withdrawals, cancellations, confirmed links and undone links write both fields from the
  registry's values;
- units being written carry `(END, END)`.

`filters.in_force_now(t)` is `rc_cur_from <= t AND rc_cur_to > t`. It equals `visible(t, t)` for
every t from the last change of each revision on. In practice that covers every current question.
The conformance suite checks this after releases (immediate, future-dated, backdated),
cancellations, withdrawals, links and undone links, in memory, in Qdrant local mode and on a
Qdrant server.

What it cannot answer:

- **As-of questions,** in valid time or in recorded time. Use `visible(r, v)` for those, which
  stays as ADR 0003 defines it.
- **Old units.** Units written before M6 (schema version 4) lack the fields and never match. They need a
  backfill: a `set_fields` per revision from the registry's values. No helper exists yet.

## Result in M6

The rule fixed in advance: F2 passes when it meets the absolute latency limits and returns the same
units as the full filter for every current question of the benchmark. **F2 passed**
(`bench/REPORT-M6.md`):

- It returned the same units as the full filter on all 1,200 current questions of the test split.
- On a 100,000-unit collection on a Qdrant server, the median and 95th-percentile latency changes
  against no filter were:

  | Filter | Median | p95 |
  |---|---|---|
  | F2 | −0.18 ms | −0.30 ms |
  | Full filter | −0.27 ms | −0.43 ms |
  | Latest-only flag | −0.10 ms | −0.19 ms |
  | Limit | +3 ms | +10 ms |

  Every filter was slightly faster than no filter there, because a filter narrows the search.
- M5's 34% overhead of the full filter over the flag did not reproduce. Sub-millisecond
  differences vary between runs on one machine.
- The conformance suite checks F2 against the full filter after every kind of change, including
  inside a switch window. A deliberate-breakage check that drops the switch time from the window is
  caught.

## Consequences

- **Cost.** Two more indexed payload fields per unit, and one more value to keep right on every
  time change. A bug there would show wrong current answers, which the conformance checks guard.
- **If the owner accepts it,** `filter()` could use it for the current mode by default, keeping
  the seven-condition predicate for as-of modes. ADR 0003 would then gain an implementation note.

## Alternatives considered

- **A stored boolean "in force now".** It needs a write at every effective date, that is, a
  scheduler. ADR 0001 rejected stored status for this reason.
- **Keep the seven conditions.** About 1 ms per query at 100,000 units was measured in M5. M6's
  absolute limits decide whether that matters.
