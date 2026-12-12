# Plan: testing the two new rules on fresh development data

- Date: 12 December 2026, written before seeds 45 and 46 were generated or run. Status: **seed 45 done, `p3`
  tried and not used, `p2` accepted and the rules frozen, seed 46 not run.** Nothing here is a registered test, and nothing here can justify automatic links. That is M8.4.

## What is tested

The decision chain `chain/2` with prompt `p2` and the local 4B model chosen in M7, in record mode.

| Rule | State before seed 45 |
|---|---|
| Both documents state a part number and the parts differ: unsure, no model is asked | as in `part_numbers_differ()` |
| Least confidence of a `REVISION` | 0.999, for this model only |

Both were found on seed 41, so the numbers of seed 41 prove nothing about them.

## Steps

1. **Seed 45, to check and adjust.** One run without a least confidence, so that every answer is logged.
   Then replays of that log with 0.99, 0.995, 0.999 and 0.9995.
2. The least confidence stays 0.999 unless seed 45 shows a wrong link at or above it. Any other change of a
   rule must also make sense for documents that our generator does not make.
3. **Freeze.** The table below is filled in and committed.
4. **Seed 46, once.** No change after it, whatever comes out.

| Frozen before seed 46 | Value |
|---|---|
| Commit | `3e89e32` in the private history from before the first release. The decision code published in 0.1.0 is the same |
| Rules | `chain/2` with prompt `p2` |
| Model | `gemma-4-E4B-it-int4-ov`, as in M7 |
| Least confidence | 0.999 |
| Known gap, accepted | reworded copies of a document, see the end of this page |

## What is reported

Wrong links, right links lost to the two rules, pairs wrongly closed, and unsure pairs. Each by kind of pair,
with 95% Wilson intervals. A count of zero is reported with its interval too.

## What one seed cannot show

A seed gives about 350 links. With none wrong, the interval still reaches 1.1%. The limit of 0.5% needs at
least 765 links with none wrong. Links of one document family are not independent either, so the intervals are
somewhat too narrow.

The data is synthetic and in English. All its series say "Part N", so the other words and languages are
covered by unit tests only.

## Commands

```bash
python bench/m8_dev_run.py --seed 45 --model <folder> --log answers-45.jsonl --out m8-dev-45.json
python bench/m8_dev_run.py --seed 45 --replay <model name> --min-confidence 0.999 \
    --log answers-45.jsonl --out m8-dev-45-0.999.json
```

A replay can meet a question that the log does not answer, because other rules leave other documents in
force. It counts as unsure, and `questions_not_in_log` says how many there were. For seed 46 the real model
runs with the frozen least confidence, so there are none.

## Result of seed 45 (added the same day, after the run)

At 0.999: 1 wrong link of 362, with a confidence of 0.99987, and 13 of 374 right links lost. The condition of
step 2 is therefore met: a wrong link above the threshold. A higher threshold is no answer, because 0.9999
would lose 148 of the 374 right links. The wrong link joins a document and its summary. Details:
[`REPORT-M8-DEV.md`](REPORT-M8-DEV.md).

## Prompt `p3` on seeds 41 and 45 (written before the run)

The owner agreed to a new prompt. `p3` is `p2` with one addition to the examples of `DIFFERENT`: "a summary,
extract or short version next to the full document, whichever of the two came first". Nothing else changes. The
full queue of both seeds is asked again, because any change of wording can change any answer.

`p3` replaces `p2` if, over both seeds together at a least confidence of 0.999:

- there are fewer wrong links than with `p2` (1);
- no more than 5% of the right links of `p2` are missing, whatever the reason;
- at most 1% of the pairs closed as different are real revisions.

Both seeds have been looked at, so a good result here is still no proof. One wording is tried. If it fails, that is
the result, and nothing is tuned further without asking.

**Result: `p3` fails the first condition and is not used.** At 0.999 it made 2 wrong links of 713, and `p2` 1 of
703. The other two conditions are met: 25 of 702 right links are missing (3.6%), and no real revision is among
the 505 closed pairs. The chain stays with `p2`.

## Decision: `p2` with a known gap (12 December 2026)

The owner accepts `p2` with a least confidence of 0.999 for this model. The condition of step 2 was met, so this is
a decision against a further change, not a sign that the rules are good enough.

- **The gap:** a reworded copy of a document that is filed as a document of its own can be linked as its new
  revision, with a confidence above any useful threshold. In our data these pairs are called summaries. They
  are not short: they are 85% to 100% as long as the original. Over both seeds this is 1 wrong link of 703.
- **No more tuning:** no other prompt, and no rule for the word "summary" in a title.
- **Seed 46 and M8.4 keep these pairs** and count them as wrong links. The limit of 0.5% stays.
