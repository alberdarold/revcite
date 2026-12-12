# Benchmark report (M5)

- Generated: 2026-12-03 13:46 UTC from commit `60e79ca`.
- Seed 20261203, 200 documents; parameters fixed in [PREREGISTRATION.md](PREREGISTRATION.md) before this run.
- Environment: macOS-15.6-arm64-arm-64bit, Python 3.12.16, numpy 2.5.5, qdrant-client 1.20.0, Qdrant image sha256:688a2aad51c5d5321b475f797ba54d706c712988b80a20d4a56bc70b321f3649.
- Retrieval-level metrics only (no language model); k = 5.

## Verdict

| Criterion (pre-registered) | Result | Met |
|---|---|---|
| Pooled stale-answer rate at least 30% lower than B3 | 100.0% lower | yes |
| or pooled version-mixing rate at least 30% lower than B3 | 100.0% lower | yes |
| Filter latency overhead under 10% (p50 / p95, against the flag, largest size) | 34.4% / 29.3% | no |

**Decision: KILL.**

## Corpus

| Property | Value |
|---|---|
| documents | 200 |
| revisions | 802 |
| units | 9264 |
| future dated revisions | 87 |
| backdated revisions | 59 |
| renamed revisions | 19 |
| cosmetic revisions | 80 |
| withdrawn documents | 12 |
| documents with a pending revision | 10 |
| questions | 1496 |
| change questions | 200 |

## Results per scenario

### S1: Steady state, current questions (400 questions)

| System | Stale answers | Version mixing | Citation revision right | Value right | Stale, changed facts |
|---|---|---|---|---|---|
| B0 naive overwrite | 0.0% | 9.0% | 99.8% | 100.0% | 0.0% (156) |
| B1 wipe and re-index | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (156) |
| B2 keep all | 30.0% | 100.0% | 6.2% | 70.0% | 76.9% (156) |
| B3 latest-only flag | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (156) |
| R revcite | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (156) |
| R revcite (hint ignored) | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (156) |

### S2: Renamed files (identity drift), current questions (80 questions)

| System | Stale answers | Version mixing | Citation revision right | Value right | Stale, changed facts |
|---|---|---|---|---|---|
| B0 naive overwrite | 17.5% | 100.0% | 5.0% | 82.5% | 36.8% (38) |
| B1 wipe and re-index | 16.2% | 100.0% | 5.0% | 83.8% | 34.2% (38) |
| B2 keep all | 42.5% | 100.0% | 3.8% | 57.5% | 89.5% (38) |
| B3 latest-only flag | 16.2% | 100.0% | 5.0% | 83.8% | 34.2% (38) |
| R revcite | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (38) |
| R revcite (hint ignored) | 7.5% | 100.0% | 51.2% | 92.5% | 15.8% (38) |

### S5-future: A newer revision released but not yet in force, current questions (76 questions)

| System | Stale answers | Version mixing | Citation revision right | Value right | Stale, changed facts |
|---|---|---|---|---|---|
| B0 naive overwrite | 13.2% | 0.0% | 0.0% | 86.8% | 100.0% (10) |
| B1 wipe and re-index | 13.2% | 0.0% | 0.0% | 86.8% | 100.0% (10) |
| B2 keep all | 35.5% | 100.0% | 7.9% | 64.5% | 40.0% (10) |
| B3 latest-only flag | 13.2% | 0.0% | 0.0% | 86.8% | 100.0% (10) |
| R revcite | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (10) |
| R revcite (hint ignored) | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (10) |

### S5-backdated: Backdated revisions, questions about the backdated gap (80 questions)

| System | Stale answers | Version mixing | Citation revision right | Value right | Stale, changed facts |
|---|---|---|---|---|---|
| B0 naive overwrite | 50.0% | 25.0% | 8.8% | 37.5% | 50.0% (80) |
| B1 wipe and re-index | 50.0% | 7.5% | 8.8% | 37.5% | 50.0% (80) |
| B2 keep all | 52.5% | 100.0% | 28.7% | 47.5% | 52.5% (80) |
| B3 latest-only flag | 50.0% | 7.5% | 8.8% | 37.5% | 50.0% (80) |
| R revcite | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (80) |
| R revcite (hint ignored) | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (80) |

### S6-valid: As of a date, valid time (300 questions)

| System | Stale answers | Version mixing | Citation revision right | Value right | Stale, changed facts |
|---|---|---|---|---|---|
| B0 naive overwrite | 18.7% | 20.3% | 45.7% | 77.3% | 14.6% (82) |
| B1 wipe and re-index | 18.7% | 11.7% | 45.7% | 76.3% | 14.6% (82) |
| B2 keep all | 31.7% | 100.0% | 14.3% | 68.3% | 80.5% (82) |
| B3 latest-only flag | 18.7% | 11.7% | 45.7% | 76.3% | 14.6% (82) |
| R revcite | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (82) |
| R revcite (hint ignored) | 0.0% | 6.0% | 97.0% | 100.0% | 0.0% (82) |

### S6-recorded: As of a date, recorded time (300 questions)

| System | Stale answers | Version mixing | Citation revision right | Value right | Stale, changed facts |
|---|---|---|---|---|---|
| B0 naive overwrite | 16.7% | 20.0% | 45.3% | 79.3% | 8.1% (74) |
| B1 wipe and re-index | 16.7% | 11.3% | 45.7% | 79.3% | 8.1% (74) |
| B2 keep all | 34.0% | 100.0% | 15.0% | 66.0% | 89.2% (74) |
| B3 latest-only flag | 16.7% | 11.3% | 45.7% | 79.3% | 8.1% (74) |
| R revcite | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (74) |
| R revcite (hint ignored) | 0.3% | 6.3% | 97.0% | 99.7% | 1.4% (74) |

### S6-revision: A named revision (200 questions)

| System | Stale answers | Version mixing | Citation revision right | Value right | Stale, changed facts |
|---|---|---|---|---|---|
| B0 naive overwrite | 19.0% | 16.5% | 22.5% | 69.0% | 15.4% (39) |
| B1 wipe and re-index | 19.0% | 7.5% | 22.0% | 68.5% | 15.4% (39) |
| B2 keep all | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (39) |
| B3 latest-only flag | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (39) |
| R revcite | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (39) |
| R revcite (hint ignored) | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (39) |

### S8: Withdrawn documents (60 questions)

| System | Stale answers | Version mixing | Citation revision right | Value right | Stale, changed facts |
|---|---|---|---|---|---|
| B0 naive overwrite | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (0) |
| B1 wipe and re-index | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (0) |
| B2 keep all | 100.0% | 100.0% | 0.0% | 0.0% | 0.0% (0) |
| B3 latest-only flag | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (0) |
| R revcite | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (0) |
| R revcite (hint ignored) | 0.0% | 0.0% | 100.0% | 100.0% | 0.0% (0) |

### Pooled (all scenarios above)

| System | Questions | Stale answers | Version mixing | Citation revision right | Value right |
|---|---|---|---|---|---|
| B0 naive overwrite | 1496 | 13.9% | 19.4% | 52.7% | 82.2% |
| B1 wipe and re-index | 1496 | 13.8% | 11.4% | 52.7% | 82.0% |
| B2 keep all | 1496 | 32.1% | 86.6% | 23.1% | 67.9% |
| B3 latest-only flag | 1496 | 11.3% | 10.4% | 63.2% | 86.2% |
| R revcite | 1496 | 0.0% | 0.0% | 100.0% | 100.0% |
| R revcite (hint ignored) | 1496 | 0.5% | 7.8% | 96.2% | 99.5% |

## S7: change questions

Which facts changed between two consecutive revisions; precision and recall over all facts.

| System | Questions | Precision | Recall | Could not answer |
|---|---|---|---|---|
| B0 naive overwrite | 200 | 0.0% | 0.0% | 200 |
| B1 wipe and re-index | 200 | 0.0% | 0.0% | 200 |
| B2 keep all | 200 | 100.0% | 100.0% | 0 |
| B3 latest-only flag | 200 | 100.0% | 100.0% | 0 |
| R revcite | 200 | 99.1% | 100.0% | 0 |
| R revcite (hint ignored) | 200 | 99.1% | 98.6% | 4 |

## S3: a replace in flight

A probe after every store operation of the traced updates (and once more when the update has returned) asks what a current question could see of the document.

| System | Probes | one revision, complete | one revision, partial | zero | two or more revisions | Bad windows (longest, in probes) |
|---|---|---|---|---|---|---|
| B0 naive overwrite | 150 | 57.3% | 0.0% | 0.0% | 42.7% | 50 (3) |
| B1 wipe and re-index | 200 | 50.0% | 25.0% | 25.0% | 0.0% | 50 (2) |
| B2 keep all | 150 | 0.0% | 0.0% | 0.0% | 100.0% | 50 (3) |
| B3 latest-only flag | 200 | 50.0% | 0.0% | 0.0% | 50.0% | 50 (2) |
| R revcite | 250 | 100.0% | 0.0% | 0.0% | 0.0% | 0 (0) |
| R revcite (hint ignored) | 250 | 100.0% | 0.0% | 0.0% | 0.0% | 0 (0) |

## S4: an update that fails part-way

The store fails after half of the new revision's write calls. What does a current question see?

| System | Updates | previous revision, complete | new revision, complete | one revision, partial | zero | two or more revisions |
|---|---|---|---|---|---|---|
| B0 naive overwrite | 50 | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% |
| B1 wipe and re-index | 50 | 0.0% | 2.0% | 98.0% | 0.0% | 0.0% |
| B2 keep all | 50 | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% |
| B3 latest-only flag | 50 | 0.0% | 2.0% | 0.0% | 0.0% | 98.0% |
| R revcite | 50 | 100.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| R revcite (hint ignored) | 50 | 100.0% | 0.0% | 0.0% | 0.0% | 0.0% |

## Update cost (store operations per revision update)

| System | Write calls | Points written | Points updated | Points deleted | Payload KiB | Points kept |
|---|---|---|---|---|---|---|
| B0 naive overwrite | 2.0 | 11.6 | 0.0 | 0.2 | 2.4 | 2472 |
| B1 wipe and re-index | 3.0 | 11.6 | 0.0 | 8.5 | 2.4 | 2421 |
| B2 keep all | 2.0 | 11.6 | 0.0 | 0.0 | 2.4 | 9264 |
| B3 latest-only flag | 3.0 | 11.6 | 9.0 | 0.0 | 2.7 | 9264 |
| R revcite | 3.8 | 11.6 | 20.4 | 0.0 | 10.8 | 9264 |
| R revcite (hint ignored) | 3.7 | 11.6 | 20.1 | 0.0 | 10.8 | 9264 |

## Filter latency on a Qdrant server

Qdrant 1.20.3, single node in Docker, one gRPC connection for the whole run; host sockets in TIME_WAIT before and after: {'before': 68, 'after': 1}.

| Units | Filter | p50 ms | p95 ms | Queries |
|---|---|---|---|---|
| 10,000 | no filter | 0.93 | 1.46 | 900 |
| 10,000 | latest-only flag | 0.82 | 1.31 | 900 |
| 10,000 | revcite current | 1.13 | 1.77 | 900 |
| 10,000 | revcite as of a date | 1.17 | 1.80 | 900 |
| 100,000 | no filter | 2.77 | 3.41 | 900 |
| 100,000 | latest-only flag | 2.86 | 3.42 | 900 |
| 100,000 | revcite current | 3.85 | 4.42 | 900 |
| 100,000 | revcite as of a date | 4.11 | 4.66 | 900 |

Update wall time (one document, ten units, 10,000-unit collection):

| Method | p50 ms | p95 ms | Updates |
|---|---|---|---|
| latest-only flag | 9.40 | 10.52 | 30 |
| revcite safe replace | 5.17 | 6.82 | 30 |

## Storage per page per revision (page-image collections)

20 pages per revision, 1030 vectors x 128 dims per page, float32: 10.1 MiB of raw vectors per revision
revision 1: 20 points in the collection; disk +22.7 MiB (total 22.7 MiB)
revision 2: 40 points in the collection; disk +22.7 MiB (total 45.4 MiB)
revision 3: 60 points in the collection; disk +22.7 MiB (total 68.1 MiB)

## Deviations from the plan, threats to validity

See [PREREGISTRATION.md](PREREGISTRATION.md).


## Addendum, 3 December 2026: after the registered run (the verdict stands)

Everything above was generated by `bench/run.py` with the registered seed and parameters, at
`60e79ca`. What follows was found or measured afterwards. None of it changes the verdict.

### 1. A bug in `diff()`, and S7 re-run

- **The registered S7 result** shows revcite at 99.1% precision.
- **Cause:** a fact that had only moved was paired with an unrelated changed fact as "changed".
  - Moves were looked for only after units had been paired.
  - Templated sentences ("R-02: The … shall be … .") looked more than half alike, because whitespace
    counted.
- **Fix** (`414abc5`): moves are matched first; with texts, the most similar remaining pairs are
  paired across the revision; similarity ignores whitespace. A regression test fails on the old code.
- **S7 alone, re-run on the registered corpus with the fix:**

| System | Precision | Recall | Could not answer |
|---|---|---|---|
| R revcite | 100.0% | 100.0% | 0 |
| R revcite (hint ignored) | 100.0% | 98.6% | 4 |
| B2 keep all | 100.0% | 100.0% | 0 |

### 2. Why the latency criterion failed, and what would meet it (exploratory)

- **Registered:** +34.4% at p50 and +29.3% at p95 against the flag at 100,000 units, about 1 ms per
  query on this machine.
- **Where the cost comes from:** revcite's current filter evaluates seven conditions (state, recorded
  interval, valid start, and an OR over the scheduled end). The flag evaluates one.
- **Exploratory measurement:** `bench/explore_current_filter.py` on the same server, data, warm-up,
  rounds and repetitions as the registered run, at 100,000 units:

| Filter | p50 ms | p95 ms | Against the flag (p50 / p95) |
|---|---|---|---|
| latest-only flag | 3.15 | 3.65 | n/a |
| revcite current (seven conditions) | 4.02 | 4.56 | +27.7% / +25.0% |
| two-condition current (exploratory) | 3.06 | 3.55 | −3.0% / −2.7% |

- **What the two-condition design would take.** For the current and the recorded-time modes
  (r = v = t), a revision is visible during one interval of t under the frozen-past rule. revcite
  could keep that interval on every point as two fields, written by the same scheduled switch: no
  write is needed at T. The valid-time mode keeps the full predicate.
  - This needs an extension of ADR 0003, conformance tests and a new pre-registered run before
    anything about publication changes.
  - The run-to-run spread of the registered filter (+34.4% here, +27.7% in this measurement) also
    shows how noisy sub-millisecond comparisons are on this machine.

### 3. A comparison that favours revcite unfairly

- In "Update wall time", the flag's update filtered on `doc_id` and `gt_seq`, which had no payload
  index in that collection; revcite's filters use indexed fields.
- So the flag's 9.40 ms is pessimistic, and the comparison says nothing reliable. It is not part of
  the decision.

### 4. Not run

- **VersionQA-Software:** the licence allows it with attribution, but it needs a download, which
  waits for the owner's OK.
- **1,000,000 units for latency.**
- **Answer-level metrics.**
- **IDF drift.**
- **The LangChain baseline (B4).**
