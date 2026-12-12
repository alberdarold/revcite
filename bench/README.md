# Benchmarks

Each benchmark was pre-registered: the plan and the pass/fail rules were committed before the
run, and the results are reported against those rules, including the ones that failed. The data is
synthetic and the answer measures are on the retrieved passages (no language model writes answers).

| Question | Result | Rule met |
|---|---|---|
| Fewer stale or mixed answers than a "latest only" flag? | 1,496 questions over 200 documents: stale answers 11.3% → 0.0%, answers mixing two revisions 10.4% → 0.0% | yes |
| Renamed files caught? | 98.3% flagged for review, 0.5% slip through unnoticed (98.8% with the document id alone); the targets were 99% flagged and 80% of small and medium edits linked automatically (reached: 50.8%) | no |
| Query latency close to the flag? | first run: +1 ms per query (3.85 ms against 2.86 ms at 100,000 chunks), above a 10% limit; the later run did not reproduce it | no |
| Can a small local model help with the review queue? | its "revision" suggestions were wrong 2 times in 1,476; finding 90% of the revisions means reading 35% of the queue | yes |
| Absolute speed limits (detection, planning, filter)? | all met; in the later run no filter was slower than no filter at all (limit +3 ms) | yes |

- **Answer quality** ([report](REPORT.md)).
  revcite's 0.0% assumes renamed files are linked to the document they revise. With that link
  missing, its pooled rates were 0.5% stale and 7.8% mixed, still below the flag's.
- **The review queue needs someone to work it.** By default a renamed file only becomes a pending
  link. If nobody confirms it, both documents stay in force: in the M6 follow-up, with many renamed
  files and an unworked queue, 6.1% of answers were stale and 40.1% mixed two revisions, close to
  having no detection (6.6% and 43.0%). The difference is that every one of them was flagged as
  possibly involving two versions ([follow-up](REPORT-M6-FOLLOWUP.md)).
- **Latency.** The default "in force now" filter checks seven conditions. In the later run on a
  different corpus, every filter, this one included, was slightly faster than no filter at all;
  the differences are below a millisecond and vary between runs. A two-field version
  ([ADR 0008](../docs/adr/0008-in-force-now-filter.md))
  gave the same answers on 1,200 of 1,200 questions and is available as `filter(fast=True)`; it is
  not the default.
- **Automatic linking of renamed files** made 2 wrong links in 212 (0.9%), above a 0.5% limit, so
  it is off by default ([report](REPORT-M6.md)).
- **The local-model judge** (Gemma 4 E4B on an integrated GPU, add-on
  [`revcite-judge`](../addons/revcite-judge)) suggests
  and never links. Its gain over a simple trained classifier is real but small: 35% of the queue
  against 38%. Its "different" answers are not safe to act on: 68 of 2,462 were real revisions
  ([report](REPORT-M7.md)).

- **Letting a model decide** is in 0.1.0 as a trial only: the add-on records what it would link and
  changes nothing. On development data 1 of the 703 links it would have made was wrong (95% interval 0.03% to
  0.80%; our limit is 0.5%), with a threshold found on part of that data. It has one known gap: a reworded copy
  filed as its own document. This was not a pre-registered test
  ([report](REPORT-M8-DEV.md)).

## Plans and reports

| Topic | Plan, fixed before the run | Report |
|---|---|---|
| Answers, filters and latency | [PREREGISTRATION.md](PREREGISTRATION.md) | [REPORT.md](REPORT.md) |
| Revision detection | [PREREGISTRATION-M6.md](PREREGISTRATION-M6.md) | [REPORT-M6.md](REPORT-M6.md) |
| A review queue that nobody works (run after the verdict) | [PLAN-M6-FOLLOWUP.md](PLAN-M6-FOLLOWUP.md) | [REPORT-M6-FOLLOWUP.md](REPORT-M6-FOLLOWUP.md) |
| Local-model judge | [PREREGISTRATION-M7.md](PREREGISTRATION-M7.md) | [REPORT-M7.md](REPORT-M7.md) |
| Letting a model decide (development data, no registered test yet) | [PLAN-M8-RULES.md](PLAN-M8-RULES.md) | [REPORT-M8-DEV.md](REPORT-M8-DEV.md) |

How to run them is in [CONTRIBUTING.md](../CONTRIBUTING.md#set-up-and-check).
