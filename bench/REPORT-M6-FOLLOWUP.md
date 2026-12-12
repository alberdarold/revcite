# Follow-up run (M6): D4 with automatic links off

- Generated: 2026-12-03 23:47 UTC from commit `36b0342`. The plan was committed before this run: [PLAN-M6-FOLLOWUP.md](PLAN-M6-FOLLOWUP.md).
- **Post-hoc evidence.** Seed 20261204 is the registered test split, already run and analysed on 3 December 2026. Nothing was tuned: same data, same questions, same frozen thresholds (detector `detect-v1`). The only change is `auto_link=False`, revcite's default since the owner's review.
- Not run again: speed and F2. `auto_link` changes only the final decision, not the work measured.
- No language model: the measures are on the retrieved evidence, as in the registered run.

## 1. Reproduction of the registered run

Every registered detection and answer number of the 8 registered systems and filters, and the F1/F2 comparison, came out identical to `bench/results/m6-run.json`. The default change did not touch the registered systems.

## 2. The registered rules, applied to D4 with automatic links off

| Rule (pre-registered) | D4, registered | D4, automatic links off |
|---|---|---|
| 1. Automatic linking allowed | 2 false of 212 (0.9%): killed | 0 automatic links: not applicable |
| 2. Detection worth keeping (flagged at least 99%, silent misses at most 1%, auto-link recall at least 80% on small and medium edits) | 98.3%, 0.5%, 50.8%: fail | 98.3%, 0.5%, 0.0%: fail (auto-link recall is 0% by construction) |
| 3. End to end (undisclosed stale and mixing at most a third of D0's and D1's) | stale 0.0%, mixing 0.5%: pass | stale 0.0%, mixing 0.0%: pass |

## 3. Detection: files arriving under a new document id

| System | Filed by an automatic link | Filed by a known id | False links | Silent misses | Flagged recall | Unsure: files / revisions |
|---|---|---|---|---|---|---|
| D0 id only | 0 | 2 | 0 | 98.8% | 0.0% | 0.0% / 0.0% |
| D1 name hint (M5) | 106 | 2 | 0 | 72.9% | 25.9% | 0.0% / 0.0% |
| D4 layered | 210 | 2 | 2 | 0.5% | 98.3% | 38.1% / 50.1% |
| D4 layered, automatic links off | 0 | 2 | 0 | 0.5% | 98.3% | 53.7% / 98.3% |
| D5 oracle | 409 | 0 | 0 | 0.0% | 100.0% | 0.0% / 0.0% |

- **Filed by a known id:** the file's id was already used by an earlier file of the same batch, so it joined that document without any link. The registered tables count these files as automatic links too, so D4's 212 there are the sum of both columns. For D1 and D5 the first column holds the file-name hint's and the oracle's filings.

## 4. The review queue (unsure files, which nobody reviews in the benchmark)

Each unsure file is registered as its own document with pending links. The queue is counted at the end of the run, by the ground truth of each file.

| System | Queued files | Share of new-id files | Revisions | Copies | Look-alikes | First uploads | Share that are revisions | Pending links open |
|---|---|---|---|---|---|---|---|---|
| D2 text fingerprint only | 595 | 44.4% | 301 | 1 | 288 | 5 | 50.6% | 1179 |
| D3 layered, no vectors | 541 | 40.4% | 249 | 1 | 286 | 5 | 46.0% | 1025 |
| D4 layered | 510 | 38.1% | 205 | 0 | 300 | 5 | 40.2% | 945 |
| D4 layered, automatic links off | 720 | 53.7% | 402 | 11 | 302 | 5 | 55.8% | 1334 |

**What-if (arithmetic on the measured rates, not a measurement).** The test corpus is heavy on look-alike documents. If look-alikes made up a smaller share of the files arriving under a new id, with the other classes in their test proportions and every class at its measured queue rate:

| System | Look-alike share | Queued share of new-id files | Share of the queue that are revisions |
|---|---|---|---|
| D4 layered | 0.0% | 23.5% | 97.6% |
| D4 layered | 10.0% | 27.9% | 74.1% |
| D4 layered | 33.4% | 38.1% | 40.2% |
| D4 layered, automatic links off | 0.0% | 46.8% | 96.2% |
| D4 layered, automatic links off | 10.0% | 48.9% | 82.9% |
| D4 layered, automatic links off | 33.4% | 53.7% | 55.8% |

The last row of each system is the test's own share, so it repeats the measured queue. The rates would not stay fixed in reality: fewer siblings in force would also mean fewer close candidates.

## 5. Answers

Terms, as registered: **stale** means the first hit about the fact comes from another revision with another value; **mixing** means two or more revisions in the top 5; **disclosed** means a pending pair is among the hits, so the answer says that two versions may be involved; **undisclosed** counts stale or mixed answers without such a disclosure.

| System | Questions | Stale, all answers | Stale, undisclosed | Mixing, all answers | Mixing, undisclosed | Disclosed | Citation revision right | Value right |
|---|---|---|---|---|---|---|---|---|
| D0 id only | 1,717 | 6.6% | 6.6% | 43.0% | 43.0% | 0.0% | 70.1% | 48.2% |
| D1 name hint (M5) | 1,717 | 5.2% | 5.2% | 35.6% | 35.6% | 0.0% | 75.0% | 49.6% |
| D4 layered | 1,717 | 3.4% | 0.0% | 22.0% | 0.5% | 59.4% | 86.0% | 54.2% |
| D4 layered, automatic links off | 1,717 | 6.1% | 0.0% | 40.1% | 0.0% | 75.9% | 72.2% | 49.4% |
| D5 oracle | 1,717 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% | 57.4% |

### By family history (current questions)

- **Renamed in its history:** the family has at least one revision under a new name.
- **Look-alike group:** no rename, but sibling documents made from one template exist.
- **Plain:** neither.

| Family history | Questions | D0: stale / mixing | D4: stale / mixing / disclosed | D4, links off: stale / mixing / disclosed |
|---|---|---|---|---|
| renamed in its history | 441 | 20.9% / 99.5% | 12.2% / 55.8% / 65.1% | 20.9% / 99.8% / 100.0% |
| look-alike group | 690 | 1.4% / 4.3% | 0.1% / 0.0% / 60.7% | 0.1% / 0.0% / 64.1% |
| plain | 69 | 0.0% / 5.8% | 0.0% / 0.0% / 2.9% | 0.0% / 0.0% / 2.9% |

## 6. Secondary check on real text: VersionQA-Software

882 versions of 50 documents, each version under its own path (setup of the pre-registration, section 9). Detection outcomes of the later versions:

| System | Linked, right | Linked, wrong | Pending, right | Pending, other | New document | First versions not filed as new | Version mixing | Newest-version share of hits |
|---|---|---|---|---|---|---|---|---|
| D4 layered | 141 | 0 | 257 | 0 | 434 | 2 | 97.6% | 16.0% |
| D4 layered, automatic links off | 0 | 0 | 398 | 0 | 434 | 2 | 99.2% | 9.5% |

D4's numbers equal the registered secondary check (`bench/results/m6-versionqa.json`).

Run time: 461.2 s.
