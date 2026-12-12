# Plan of the M6 follow-up run: D4 with automatic links off

- Written on 4 December 2026, before the run, after the owner's review of M6.
- Committed alone, like the pre-registration (`bench/PREREGISTRATION-M6.md`).
- Code: library at `ce5dc4f` (automatic links off by default), harness at `e6cbed9`
  (`bench/m6_followup.py`).

## Why

The owner's review of M6 found four things the summary did not make obvious. One of them can only
be answered by running something: **the recommended setting, automatic links off, was
never benchmarked.** The registered system D4 linked 212 files automatically; nobody measured what
happens to the answers when those links stay pending too.

## Status of the evidence

- **Post-hoc.** The run uses the registered test split (seed 20261204). That split was run and
  analysed on 3 December, so this is not a fresh test.
- **Nothing is tuned.** The data, the questions, the detector (`detect-v1`) and its frozen
  thresholds stay as registered. The only change is `auto_link=False`.
- **Same split on purpose.** The new system then differs from the registered D4 in that one
  setting only.

## What runs

1. **The registered systems** (D0 to D5, F0, and D4's F2 pass), exactly as registered. They pass
   `auto_link=True` explicitly since `ce5dc4f`. Every detection and answer number must equal
   `bench/results/m6-run.json`. Any difference is reported first, and makes the follow-up numbers
   suspect.
2. **"D4, automatic links off":** D4's frozen configuration with `auto_link=False`.
3. **VersionQA-Software** (setup of section 9 of the pre-registration): D4 (it must equal
   `bench/results/m6-versionqa.json`) and D4 with automatic links off.

Speed and F2 are not run again: `auto_link` changes only the final decision, not the work that was
measured.

## What is reported

The definitions of section 5 of the pre-registration, unchanged, for D0, D1, D4, D4 with links
off, and D5:

- **Detection.** Files filed by an automatic link and by a known id are counted apart. The
  registered column "automatic links" counts both.
- **The review queue,** at the end of the run: unsure files by ground truth (revision, copy,
  look-alike, first upload), the share that are revisions, and the pending links still open.
- **Answers:** stale and mixing over all answers and over undisclosed answers, the disclosure
  rate, citation revision right and value right. Pooled, and by family history (renamed in its
  history, look-alike group, plain).
- **Rules 1 to 3 of section 6, applied unchanged to D4 with links off.** By construction, rule 1
  does not apply (no automatic links), and rule 2 fails (auto-link recall 0%). Rule 3 is computed.

## Expectations, written before the run (not decision rules)

- **The queue grows by about the 210 files D4 linked automatically,** from 510 files (38% of the
  1,340 files arriving under a new id) to about 720 (54%). D4's 212 "automatic links" include 2
  files filed by a known id, as D0's 2 do. The share of queued files that are revisions rises from
  40% to about 56% (197 of those links were revisions).
- **Undisclosed stale and mixing stay close to D4's** (0.0% and 0.5%).
- **Stale and mixing over all answers rise from D4's 3.4% and 22.0% towards D0's 6.6% and
  43.0%,** because the older revisions stay in force. **Disclosures rise above D4's 59%.**

## Arithmetic, not a measurement

The queue's size and composition if look-alike documents made up 0% or 10% of the files arriving
under a new id, instead of the test's 33%. The other classes keep their test proportions, and
every class keeps its measured queue rate. This shows how much of the queue comes from the test
data's mix. It is not a prediction for a real customer.

## What this run cannot change

- **The registered verdicts stand.** Nothing here turns automatic linking back on.
- **If rule 3 fails for D4 with links off,** the report says that "automatic links off" does not
  meet the registered end-to-end bar.
- **The result is in the generated `bench/REPORT-M6-FOLLOWUP.md`.** A dated addendum to
  `bench/REPORT-M6.md` links to it. No registered number changes.

## Development before this plan

- **One development run, on seed 3 (small corpus),** debugged the script. Its results were looked
  at.
- **The test split and VersionQA were not run with links off before this commit.**
