# Pre-registration of the M7 test run: does a local model judge help the review queue?

- Written and committed on 11 December 2026 in its own commit, after Phase A on the calibration
  split and before any run on the test split. The commit hash goes into the report.
- It fixes: the data, the splits, the model and prompt, the systems, the metrics, the bars and
  how they were derived, and the decision rules.
- Nothing here changes after the run. Any later change gets its own dated addendum, and the
  registered verdict stands.
- Design: [ADR 0009](../docs/adr/0009-judging-interface.md) (a judge suggests, never links; revcite
  core stays model-free; the judges live in the add-on `addons/revcite-judge/`).

## 1. The question

M6 killed automatic linking (2 false links in 212) and turned it off by default. With links off,
every candidate pair waits in the review queue: 3,821 links on the calibration split at three times
M6's size, of which 38% join two revisions of one document. M7 asks whether a small local language
model, run overnight on a small Intel machine, can **order that queue** so a reviewer finds the
revisions sooner, and **suggest "likely revision"** on pairs safely enough to show the suggestion.
It never links, and never hides a link.

## 2. The registered run

One command, run once on the machine that ran Phase A (Intel Core Ultra iGPU, OpenVINO GenAI
2026.5.1), with the code as committed with this file, from a fresh copy of the repository:

```
python bench/m7_test.py --registered --models <workdir>/models \
    --out results/m7-test.json --log results/m7-test-links.jsonl --report results/REPORT-M7.md
```

- **Test split:** seed **20261211**, three times M6's size (`m7_phase_a.scaled(3)`), automatic
  links off. Never generated before this run.
- **Calibration split:** seed **20261212**, same size. Used for Phase A and, in this run, only to
  train the classical judges.
- Development seeds 41–48 were used for building and for the model choice; 43 and 44 serve the dry
  run (`--dry-run`).
- The harness refuses `--small`, `--fake` and `--links` with `--registered`: every pending link of
  the test split is judged.

## 3. The data

The generator is M6's (`bench/m6_data.py`, unchanged since the M6 registration) at three times its
size; the queue is what revcite's layered detection with automatic links off leaves pending
(`bench/m7_pilot.py::build_queue`). Each pending link is labelled from the generator's truth
(`bench/m7_select.py::truth_of`):

- **revision**: both files belong to one document family (sub-kinds by edit size: tiny, small,
  medium, large);
- **look-alike**: different documents of one group (siblings, series, paraphrase); siblings that
  share a copied document number form the **stress set** (`look-alike/siblings/copied-number`;
  71 links on the calibration split);
- **unrelated**: anything else.

## 4. Systems (all frozen)

| Id | System | Frozen as |
|---|---|---|
| J1 | Best layer score: max(text score, vector score) | `bench/m7_test.py::best_layer` |
| J2a | Logistic regression on the 15 evidence columns (supervised Fellegi–Sunter) | `LogisticJudge`, trained on the whole calibration split |
| **J2b** | Gradient-boosted trees on the same columns: **the reference** (better on Phase A, effort to 90% 0.372 against 0.382) | `BoostedJudge`, trained on the whole calibration split |
| **J3** | **Gemma 4 E4B**, `OpenVINO/gemma-4-E4B-it-int4-ov`, int4, prompt version **`p1`**, greedy decoding, one link at a time on the GPU | chosen on development seeds by the rule fixed before that run (plan, section 9a) |

- **J3's suggestion rule:** "likely revision" when the model's answer word is `REVISION`. On the
  calibration split this is exactly the set above its score threshold of 1.0 (1,325 links, 0 false).
  J3 makes no "likely different" suggestion: on the calibration split it called 63 revisions
  "different" (4.3%), so no threshold meets the ceiling.
- **Ordering:** each system orders the queue by its score, highest first; ties keep the queue order.
- J4 (stacking J3 with J2b) is not registered: on Phase A it ordered exactly as J3 and made more
  false suggestions (12 against 0). J0 (queue order) is reported only in the plan.

## 5. Metrics

- **Review effort to recall r**: the share of the queue a reviewer reads, in a system's order, to
  find r of all revisions in it (r = 50%, 70%, 90%, 100%). Lower is better. The primary metric is
  effort to **90%**.
- **Gain**: J2b's effort to 90% minus J3's (positive: J3 is better). **Paired family-cluster
  bootstrap**, 2,000 resamples of the newer document's family, seed 20261211, 95% percentile
  interval (`bench/m7_select.py::bootstrap`).
- **Suggestions**: links J3 marks "likely revision", after the stability rule; **false**: those
  that are not revisions; 95% **Wilson** upper bound of the false share.
- **Reference at the same number**: false links among J2b's highest-scored links, as many as J3's
  suggestions.
- **Stress set**: false suggestions among the copied-number siblings; for J2b, those with a
  probability of at least 0.5 (as in Phase A).
- **Stability**: 300 links (drawn with seed 20261212) judged five times in all; agreement is the
  share with the same answer every time. A link whose answer flips counts as `dont-know`: it is
  removed from J3's suggestions.
- **Cost**: J3's mean seconds per link times the number of test links, in hours.

## 6. Decision rules and bars

The bars were derived from Phase A by the rules in the plan (section 8), fixed before Phase A ran.
Phase A's numbers are in the plan, section 9b.

| Bar | Rule | Level | From Phase A |
|---|---|---|---|
| **Usefulness** | gain ≥ level **and** the gain's 95% interval excludes zero | **0.0088** | half-width of the paired interval (J3 vs J2b: −0.033 to −0.015) |
| **Sample** | suggestions ≥ level | **253** | fewest links whose Wilson upper bound with none false is ≤ 1.5% (Phase A predicted 1,325) |
| **Safety** | sample met, Wilson upper bound of false ≤ level, **and** false ≤ the reference's at the same number | **1.5%** | M6's automatic-link ceiling (Phase A: 0 false in 1,325, upper 0.29%) |
| **Stress** | J3's false on the stress set ≤ J2b's on the test stress set | relative | Phase A: J3 0, J2b 3 |
| **Stability** | agreement ≥ level | **97.1%** | Phase A's Wilson lower bound (297 of 300) |
| **Cost** | hours for the whole test queue ≤ level | **8 h** | absolute (one night) |

**Verdict** (`bench/m7_test.py::decide`):

- **KILL** if usefulness or cost fails: J3 is not worth running; the add-on keeps J2b as its
  default judge.
- **GO** if usefulness and cost pass **and** safety, stress and stability pass: the add-on may show
  J3's "likely revision" suggestions and order the queue with J3.
- **ORDER-ONLY** otherwise: J3 may order the queue, but its suggestions are not shown. If the
  sample bar failed, the report says the safety bar could not be certified.

A GO never turns on automatic linking: a reviewer still confirms every link.

## 7. What counts as a change after the registration

Any change to the code that runs (`bench/m7_test.py` and what it imports, the add-on, revcite's
source), the model files, the prompt, the seeds, the sizes, the bars or the rules. Fixing a crash
that stops the run before it writes results is allowed only if it changes no number; it is
reported with its diff. Re-running after seeing any test number is not allowed; a second run would
only be reported as an addendum, beside the registered one.

## 8. Threats to validity, stated before the run

- **Synthetic data.** The corpus is generated; real document sets may have other kinds of
  look-alikes. The verdict holds for this generator only.
- **One machine, one runtime.** Times are for one Intel Core Ultra iGPU with OpenVINO GenAI
  2026.5.1, shared with other services; other hardware will differ.
- **Greedy decoding is not fully repeatable.** The stability bar measures this on 300 links, not
  on every link.
- **One model chosen among three** on development data; the test seed was never used in that
  choice.
- **No real reviewers.** Review effort is computed from the order, not timed with people.

## 9. Development before this registration

- Plan: written 10 December 2026 (revision 2), with the bar-setting rules.
- Step 4 timing pilot and step 5 model choice on development seed 41 (Qwen3.5-4B, Gemma 4 E4B,
  Qwen3.5-9B): Gemma chosen and frozen (effort to 90% 0.412 against J2b's 0.435).
- Step 6 Phase A on the calibration split: the bars in section 6.
- The test harness `bench/m7_test.py` was committed before this file and checked only with
  `--dry-run` on development seeds and a fake model.
