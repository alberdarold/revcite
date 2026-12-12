# Benchmark report (M7): can a small local model judge the review queue?

- Run: 11 December 2026, from commit `f3fded9`, the commit that holds
  [PREREGISTRATION-M7.md](PREREGISTRATION-M7.md) on its own. Nothing in the code, model, prompt,
  seeds, sizes, bars or rules changed between the registration and this run.
- Command: `python bench/m7_test.py --registered --models <workdir>/models --device GPU`.
- Test seed 20261211 (never used before this run); judges J2a/J2b trained on the calibration split,
  seed 20261212. Data size 3× the M6 defaults.
- Model `gemma-4-E4B-it-int4-ov` (OpenVINO GenAI 2026.5.1, Intel Core Ultra integrated GPU),
  prompt `p1`, greedy decoding.
- Raw results (not committed): `bench/results/m7-test.json`, `m7-test-links.jsonl` (one line per
  link), `REPORT-M7.md` (the harness's own table).

## Verdict

**GO**, by the registered rules: every bar passed. The add-on may show J3's "likely revision"
suggestions and order the review queue with J3. **A GO does not turn on automatic linking**: a
reviewer still confirms every link.

| Bar | Rule | Measured | Pass |
|---|---|---|---|
| Usefulness | gain in effort to 90% recall over J2b ≥ 0.0088, 95% interval excludes 0 | gain **0.0252** (95% CI 0.0173 to 0.0343) | yes |
| Sample | suggestions ≥ 253 | **1,476** | yes |
| Safety | Wilson upper bound of false ≤ 1.5% and false ≤ J2b's at the same count | **2** false of 1,476, upper bound **0.49%**; J2b at the same count: 71 | yes |
| Stress | J3 false on copied-number siblings ≤ J2b's (≥ 0.5) | **1** of 57; J2b 2 | yes |
| Stability | agreement over five runs on 300 links ≥ 97.1% | **97.33%** | yes (narrow) |
| Cost | hours for the whole queue ≤ 8 | **2.37 h** (2.05 s per link, p95 2.29 s) | yes |

## Review effort

Share of the queue a reviewer must read, in the system's order, to find a given share of the true
revisions (lower is better). 4,158 links, 1,626 of them revisions.

| System | 50% | 70% | 90% | 100% |
|---|---|---|---|---|
| J1 max(text, vector) | 0.234 | 0.487 | 0.742 | 0.991 |
| J2a logistic regression | 0.196 | 0.276 | 0.388 | 0.612 |
| J2b gradient boosting (reference) | 0.196 | 0.275 | 0.378 | 0.642 |
| **J3 local model** | 0.196 | 0.274 | **0.353** | 0.997 |

Paired family-cluster bootstrap (2,000 resamples), J3 minus J2b at 90%: −0.034 to −0.017. Phase A
(calibration) had predicted −0.033 to −0.015.

## What the model said

| Answer | Links | Of them true revisions |
|---|---|---|
| REVISION | 1,477 | 1,475 |
| DIFFERENT | 2,462 | 68 |
| UNSURE | 219 | 83 |

- **Suggestions are 1,476, not 1,477**: one REVISION answer changed in the stability runs, and the
  registered rule drops links whose answer is not stable.
- **The two false suggestions** are one copied-number sibling (a different document that kept its
  template's number) and one part of a series (Part 1 / Part 2).
- **68 revisions were called DIFFERENT**: 23 medium, 17 large, 16 small and 9 tiny edits, plus 3 of
  the 4 links labelled revision without an edit size (copies or re-uploads of a first version). This is why
  J3 needs almost the whole queue to reach 100% recall (0.997) where J2b needs 0.642: "different"
  is not safe to act on. As registered, the add-on has **no "likely different" rule**: a DIFFERENT
  answer only moves a link down the queue, it never removes it.

## Running the registered test: one interruption

The first start (14:21 local time) was killed by the operating system's out-of-memory killer
at 16:18, after 1,755 of 4,158 links, when another service on the same machine needed far more
memory than usual. It wrote no results and no measure was computed from its partial log, which is
kept apart. Section 7 of the pre-registration allows a restart after a crash that stops the run
before it writes results when no number changes. The restart ran the same commit with the same
command. Only the launch changed: the process was marked as the first to be killed if memory ran
out again (`oom_score_adj` 1000), and its output was unbuffered. There is no code diff. The second
start, at 18:59, ran to the end at 22:42 with no memory event.

## Correction after the run

The OpenVINO backend did not ask the library for log-probabilities, so every answer was logged with a
confidence of 1.0. The bug was found on 12 December 2026 and is fixed in the code. J3's score is built
from the answer and its confidence, so in this run it had only three values (revision, unsure,
different), and links with the same value kept the queue's order. The numbers above are correct for the
version that ran. The fixed version can order links within each group differently, and has not been
measured on this test.

## Limits

The threats stated before the run hold (pre-registration section 8): the data are synthetic and the
verdict holds for this generator only; times are for one shared machine; greedy decoding is not
fully repeatable (the stability bar passed by 0.2 points); the model was chosen among three on
development data; review effort is computed from the order, not timed with people.
