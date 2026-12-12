# Benchmark report (M6): is a new file a revision?

- Generated: 2026-12-03 19:25 UTC from commit `12db47e`.
- Seed 20261204 (test split); parameters fixed in [PREREGISTRATION-M6.md](PREREGISTRATION-M6.md) before this run.
- Environment: macOS-15.6-arm64-arm-64bit, Python 3.12.16, numpy 2.5.5; detector `detect-v1`, fingerprint `oph-v1-w5-b128-l64x2`.
- No language model: evidence-level metrics only; embeddings from `bench/embedder.py` (hashed words and trigrams, not a trained model).

## Verdicts

| Rule (pre-registered) | Result | Pass |
|---|---|---|
| Auto-link allowed: false links at most 0.5% of auto-links, at least 400 hard negatives, Wilson upper bound at most 1.5% | 2 false of 212 (0.9%), upper bound 3.4%, 447 hard negatives | no |
| Detection worth keeping: flagged recall at least 99%, silent misses at most 1%, auto-link recall at least 80% on small and medium edits | flagged 98.3%, silent 0.5%, auto-link recall (small+medium) 50.8% | no |
| End to end: D4 stale and mixing rates each at most a third of D0's and D1's | stale D4 0.0%, D0 6.6%, D1 5.2%; mixing D4 0.5%, D0 43.0%, D1 35.6% | yes |
| Speed: every absolute limit holds | see the speed table | yes |
| F2 (two-field current filter): limits hold and current answers identical to F1 | identical on 1200 of 1200 current questions; speed pass | yes |

## Corpus

| Property | Value |
|---|---|
| families | 817 |
| files | 1911 |
| nights | 82 |
| kinds | {'first': 370, 'revision': 911, 'hard-negative': 447, 'duplicate-bytes': 67, 'reupload': 69, 'duplicate-text': 47} |
| edit buckets | {'medium': 245, 'small': 342, 'large': 137, 'tiny': 187} |
| renamed | 285 |
| label in name | 179 |
| noisy | 257 |
| pages first uploads | {'min': 5, 'max': 191, 'mean': 23.9} |
| batch sizes | {'min': 5, 'max': 40} |
| detection cases | {'first upload': 370, 'hard negative': 447, 'revision': 409, 'duplicate': 114} |
| hard negatives | 447 |

## Detection (files arriving under a new document id)

| System | Auto-links | False auto-links (Wilson 95%) | Auto-link precision | Auto-link recall | Silent misses | Flagged recall | Unsure (files / revisions) | Unsure precision |
|---|---|---|---|---|---|---|---|---|
| D0 id only | 2 | 0 (0.0% to 65.8%) | 100.0% | 0.0% | 98.8% | 0.0% | 0.0% / 0.0% | n/a |
| D1 name hint (M5) | 108 | 0 (0.0% to 3.4%) | 100.0% | 25.9% | 72.9% | 25.9% | 0.0% / 0.0% | n/a |
| D2 text fingerprint only | 112 | 0 (0.0% to 3.3%) | 100.0% | 24.4% | 0.7% | 98.0% | 44.4% / 73.6% | 50.8% |
| D3 layered, no vectors | 166 | 2 (0.3% to 4.3%) | 98.8% | 37.2% | 0.7% | 98.0% | 40.4% / 60.9% | 46.2% |
| D4 layered | 212 | 2 (0.3% to 3.4%) | 99.1% | 48.2% | 0.5% | 98.3% | 38.1% / 50.1% | 40.2% |
| D5 oracle | 409 | 0 (0.0% to 0.9%) | 100.0% | 100.0% | 0.0% | 100.0% | 0.0% / 0.0% | n/a |

### Revisions by edit size

| System | Group | Revisions | Auto-link recall | Silent misses | Flagged recall | False auto-links |
|---|---|---|---|---|---|---|
| D0 id only | large | 68 | 0.0% | 98.5% | 0.0% | 0 |
| D0 id only | medium | 103 | 0.0% | 97.1% | 0.0% | 0 |
| D0 id only | small | 159 | 0.0% | 100.0% | 0.0% | 0 |
| D0 id only | small+medium | 262 | 0.0% | 98.9% | 0.0% | 0 |
| D0 id only | tiny | 79 | 0.0% | 98.7% | 0.0% | 0 |
| D1 name hint (M5) | large | 68 | 23.5% | 75.0% | 23.5% | 0 |
| D1 name hint (M5) | medium | 103 | 29.1% | 68.0% | 29.1% | 0 |
| D1 name hint (M5) | small | 159 | 27.7% | 72.3% | 27.7% | 0 |
| D1 name hint (M5) | small+medium | 262 | 28.2% | 70.6% | 28.2% | 0 |
| D1 name hint (M5) | tiny | 79 | 20.3% | 78.5% | 20.3% | 0 |
| D2 text fingerprint only | large | 68 | 0.0% | 4.4% | 94.1% | 0 |
| D2 text fingerprint only | medium | 103 | 0.0% | 0.0% | 97.1% | 0 |
| D2 text fingerprint only | small | 159 | 31.4% | 0.0% | 100.0% | 0 |
| D2 text fingerprint only | small+medium | 262 | 19.1% | 0.0% | 98.9% | 0 |
| D2 text fingerprint only | tiny | 79 | 63.3% | 0.0% | 98.7% | 0 |
| D3 layered, no vectors | large | 68 | 0.0% | 4.4% | 94.1% | 0 |
| D3 layered, no vectors | medium | 103 | 33.0% | 0.0% | 97.1% | 0 |
| D3 layered, no vectors | small | 159 | 45.3% | 0.0% | 100.0% | 0 |
| D3 layered, no vectors | small+medium | 262 | 40.5% | 0.0% | 98.9% | 0 |
| D3 layered, no vectors | tiny | 79 | 58.2% | 0.0% | 98.7% | 0 |
| D4 layered | large | 68 | 0.0% | 2.9% | 95.6% | 0 |
| D4 layered | medium | 103 | 34.0% | 0.0% | 97.1% | 0 |
| D4 layered | small | 159 | 61.6% | 0.0% | 100.0% | 0 |
| D4 layered | small+medium | 262 | 50.8% | 0.0% | 98.9% | 0 |
| D4 layered | tiny | 79 | 81.0% | 0.0% | 98.7% | 0 |
| D5 oracle | large | 68 | 100.0% | 0.0% | 100.0% | 0 |
| D5 oracle | medium | 103 | 100.0% | 0.0% | 100.0% | 0 |
| D5 oracle | small | 159 | 100.0% | 0.0% | 100.0% | 0 |
| D5 oracle | small+medium | 262 | 100.0% | 0.0% | 100.0% | 0 |
| D5 oracle | tiny | 79 | 100.0% | 0.0% | 100.0% | 0 |

### Revisions by identifier condition

| System | Group | Revisions | Auto-link recall | Silent misses | Flagged recall | False auto-links |
|---|---|---|---|---|---|---|
| D0 id only | absent | 154 | 0.0% | 99.4% | 0.0% | 0 |
| D0 id only | conflicting | 39 | 0.0% | 97.4% | 0.0% | 0 |
| D0 id only | present | 216 | 0.0% | 98.6% | 0.0% | 0 |
| D1 name hint (M5) | absent | 154 | 15.6% | 83.8% | 15.6% | 0 |
| D1 name hint (M5) | conflicting | 39 | 17.9% | 79.5% | 17.9% | 0 |
| D1 name hint (M5) | present | 216 | 34.7% | 63.9% | 34.7% | 0 |
| D2 text fingerprint only | absent | 154 | 21.4% | 0.6% | 98.7% | 0 |
| D2 text fingerprint only | conflicting | 39 | 25.6% | 5.1% | 92.3% | 0 |
| D2 text fingerprint only | present | 216 | 26.4% | 0.0% | 98.6% | 0 |
| D3 layered, no vectors | absent | 154 | 22.1% | 0.6% | 98.7% | 0 |
| D3 layered, no vectors | conflicting | 39 | 0.0% | 5.1% | 92.3% | 0 |
| D3 layered, no vectors | present | 216 | 54.6% | 0.0% | 98.6% | 0 |
| D4 layered | absent | 154 | 33.8% | 0.6% | 98.7% | 0 |
| D4 layered | conflicting | 39 | 0.0% | 2.6% | 94.9% | 0 |
| D4 layered | present | 216 | 67.1% | 0.0% | 98.6% | 0 |
| D5 oracle | absent | 154 | 100.0% | 0.0% | 100.0% | 0 |
| D5 oracle | conflicting | 39 | 100.0% | 0.0% | 100.0% | 0 |
| D5 oracle | present | 216 | 100.0% | 0.0% | 100.0% | 0 |

### Revisions by how the name changed

| System | Group | Revisions | Auto-link recall | Silent misses | Flagged recall | False auto-links |
|---|---|---|---|---|---|---|
| D0 id only | label-in-name | 179 | 0.0% | 97.2% | 0.0% | 0 |
| D0 id only | renamed | 230 | 0.0% | 100.0% | 0.0% | 0 |
| D1 name hint (M5) | label-in-name | 179 | 59.2% | 38.0% | 59.2% | 0 |
| D1 name hint (M5) | renamed | 230 | 0.0% | 100.0% | 0.0% | 0 |
| D2 text fingerprint only | label-in-name | 179 | 25.1% | 0.6% | 96.6% | 0 |
| D2 text fingerprint only | renamed | 230 | 23.9% | 0.9% | 99.1% | 0 |
| D3 layered, no vectors | label-in-name | 179 | 39.7% | 0.6% | 96.6% | 0 |
| D3 layered, no vectors | renamed | 230 | 35.2% | 0.9% | 99.1% | 0 |
| D4 layered | label-in-name | 179 | 53.1% | 0.6% | 96.6% | 0 |
| D4 layered | renamed | 230 | 44.3% | 0.4% | 99.6% | 0 |
| D5 oracle | label-in-name | 179 | 100.0% | 0.0% | 100.0% | 0 |
| D5 oracle | renamed | 230 | 100.0% | 0.0% | 100.0% | 0 |

### Revisions by format noise

| System | Group | Revisions | Auto-link recall | Silent misses | Flagged recall | False auto-links |
|---|---|---|---|---|---|---|
| D0 id only | no | 297 | 0.0% | 98.7% | 0.0% | 0 |
| D0 id only | yes | 112 | 0.0% | 99.1% | 0.0% | 0 |
| D1 name hint (M5) | no | 297 | 24.6% | 74.1% | 24.6% | 0 |
| D1 name hint (M5) | yes | 112 | 29.5% | 69.6% | 29.5% | 0 |
| D2 text fingerprint only | no | 297 | 33.7% | 0.3% | 98.3% | 0 |
| D2 text fingerprint only | yes | 112 | 0.0% | 1.8% | 97.3% | 0 |
| D3 layered, no vectors | no | 297 | 48.5% | 0.3% | 98.3% | 0 |
| D3 layered, no vectors | yes | 112 | 7.1% | 1.8% | 97.3% | 0 |
| D4 layered | no | 297 | 51.5% | 0.3% | 98.3% | 0 |
| D4 layered | yes | 112 | 39.3% | 0.9% | 98.2% | 0 |
| D5 oracle | no | 297 | 100.0% | 0.0% | 100.0% | 0 |
| D5 oracle | yes | 112 | 100.0% | 0.0% | 100.0% | 0 |

### Confusion (truth -> outcome)

| System | Counts |
|---|---|
| D0 id only | duplicate -> duplicate: 59; duplicate -> new: 55; first upload -> duplicate: 5; first upload -> linked-right: 1; first upload -> new: 364; hard negative -> duplicate: 4; hard negative -> linked-right: 1; hard negative -> new: 442; revision -> duplicate: 5; revision -> new: 404 |
| D1 name hint (M5) | duplicate -> duplicate: 59; duplicate -> new: 55; first upload -> duplicate: 5; first upload -> linked-right: 1; first upload -> new: 364; hard negative -> duplicate: 4; hard negative -> linked-right: 1; hard negative -> new: 442; revision -> duplicate: 5; revision -> linked-right: 106; revision -> new: 298 |
| D2 text fingerprint only | duplicate -> duplicate: 103; duplicate -> linked-right: 10; duplicate -> unsure-right: 1; first upload -> duplicate: 5; first upload -> linked-right: 1; first upload -> new: 359; first upload -> unsure-wrong: 5; hard negative -> duplicate: 4; hard negative -> linked-right: 1; hard negative -> new: 154; hard negative -> unsure-right: 1; hard negative -> unsure-wrong: 287; revision -> duplicate: 5; revision -> linked-right: 100; revision -> new: 3; revision -> unsure-right: 301 |
| D3 layered, no vectors | duplicate -> duplicate: 103; duplicate -> linked-right: 10; duplicate -> unsure-right: 1; first upload -> duplicate: 5; first upload -> linked-right: 1; first upload -> new: 359; first upload -> unsure-wrong: 5; hard negative -> duplicate: 4; hard negative -> linked-right: 1; hard negative -> linked-wrong: 2; hard negative -> new: 154; hard negative -> unsure-right: 1; hard negative -> unsure-wrong: 285; revision -> duplicate: 5; revision -> linked-right: 152; revision -> new: 3; revision -> unsure-right: 249 |
| D4 layered | duplicate -> duplicate: 103; duplicate -> linked-right: 11; first upload -> duplicate: 5; first upload -> linked-right: 1; first upload -> new: 359; first upload -> unsure-wrong: 5; hard negative -> duplicate: 4; hard negative -> linked-right: 1; hard negative -> linked-wrong: 2; hard negative -> new: 140; hard negative -> unsure-right: 1; hard negative -> unsure-wrong: 299; revision -> duplicate: 5; revision -> linked-right: 197; revision -> new: 2; revision -> unsure-right: 205 |
| D5 oracle | duplicate -> duplicate: 114; first upload -> new: 370; hard negative -> new: 447; revision -> linked-right: 409 |

## End-to-end answers

A disclosed conflict is a question whose returned units include a document with a pending link; it is counted apart from stale answers and mixing (undisclosed columns), and it is not a correct answer either.

| System | Group | Questions | Stale (all) | Stale, undisclosed | Mixing (all) | Mixing, undisclosed | Disclosed conflict | Citation revision right | Value right | Answer hidden |
|---|---|---|---|---|---|---|---|---|---|---|
| D0 id only | pooled | 1717 | 6.6% | 6.6% | 43.0% | 43.0% | 0.0% | 70.1% | 48.2% | 45.2% |
| D0 id only | current | 1200 | 8.5% | 8.5% | 39.4% | 39.4% | 0.0% | 72.5% | 46.7% | 44.8% |
| D0 id only | current: look-alike group | 690 | 1.4% | 1.4% | 4.3% | 4.3% | 0.0% | 96.2% | 55.5% | 43.0% |
| D0 id only | current: plain | 69 | 0.0% | 0.0% | 5.8% | 5.8% | 0.0% | 97.1% | 52.2% | 47.8% |
| D0 id only | current: renamed in its history | 441 | 20.9% | 20.9% | 99.5% | 99.5% | 0.0% | 31.5% | 32.0% | 47.2% |
| D0 id only | valid | 517 | 2.3% | 2.3% | 51.5% | 51.5% | 0.0% | 64.4% | 51.6% | 46.0% |
| D0 id only | valid: look-alike group | 189 | 0.5% | 0.5% | 9.0% | 9.0% | 0.0% | 93.7% | 59.8% | 39.7% |
| D0 id only | valid: plain | 27 | 0.0% | 0.0% | 7.4% | 7.4% | 0.0% | 100.0% | 66.7% | 33.3% |
| D0 id only | valid: renamed in its history | 301 | 3.7% | 3.7% | 82.1% | 82.1% | 0.0% | 42.9% | 45.2% | 51.2% |
| D1 name hint (M5) | pooled | 1717 | 5.2% | 5.2% | 35.6% | 35.6% | 0.0% | 75.0% | 49.6% | 45.2% |
| D1 name hint (M5) | current | 1200 | 6.9% | 6.9% | 33.2% | 33.2% | 0.0% | 76.5% | 48.3% | 44.8% |
| D1 name hint (M5) | current: look-alike group | 690 | 1.4% | 1.4% | 4.3% | 4.3% | 0.0% | 96.2% | 55.5% | 43.0% |
| D1 name hint (M5) | current: plain | 69 | 0.0% | 0.0% | 5.8% | 5.8% | 0.0% | 97.1% | 52.2% | 47.8% |
| D1 name hint (M5) | current: renamed in its history | 441 | 16.6% | 16.6% | 82.8% | 82.8% | 0.0% | 42.4% | 36.5% | 46.9% |
| D1 name hint (M5) | valid | 517 | 1.4% | 1.4% | 41.0% | 41.0% | 0.0% | 71.6% | 52.4% | 46.2% |
| D1 name hint (M5) | valid: look-alike group | 189 | 0.5% | 0.5% | 9.0% | 9.0% | 0.0% | 93.7% | 59.8% | 39.7% |
| D1 name hint (M5) | valid: plain | 27 | 0.0% | 0.0% | 7.4% | 7.4% | 0.0% | 100.0% | 66.7% | 33.3% |
| D1 name hint (M5) | valid: renamed in its history | 301 | 2.0% | 2.0% | 64.1% | 64.1% | 0.0% | 55.1% | 46.5% | 51.5% |
| D2 text fingerprint only | pooled | 1717 | 5.0% | 0.1% | 31.5% | 0.6% | 66.7% | 79.7% | 51.5% | 43.5% |
| D2 text fingerprint only | current | 1200 | 6.4% | 0.1% | 29.2% | 0.5% | 65.5% | 81.1% | 50.7% | 42.9% |
| D2 text fingerprint only | current: look-alike group | 690 | 0.1% | 0.0% | 0.0% | 0.0% | 59.9% | 99.1% | 57.7% | 42.2% |
| D2 text fingerprint only | current: plain | 69 | 0.0% | 0.0% | 0.0% | 0.0% | 2.9% | 100.0% | 52.2% | 47.8% |
| D2 text fingerprint only | current: renamed in its history | 441 | 17.2% | 0.2% | 79.4% | 1.4% | 84.1% | 49.9% | 39.5% | 43.3% |
| D2 text fingerprint only | valid | 517 | 1.7% | 0.0% | 36.9% | 0.8% | 69.6% | 76.4% | 53.4% | 44.9% |
| D2 text fingerprint only | valid: look-alike group | 189 | 0.0% | 0.0% | 0.0% | 0.0% | 57.7% | 98.9% | 60.3% | 39.7% |
| D2 text fingerprint only | valid: plain | 27 | 0.0% | 0.0% | 0.0% | 0.0% | 3.7% | 100.0% | 66.7% | 33.3% |
| D2 text fingerprint only | valid: renamed in its history | 301 | 3.0% | 0.0% | 63.5% | 1.3% | 83.1% | 60.1% | 47.8% | 49.2% |
| D3 layered, no vectors | pooled | 1717 | 4.1% | 0.0% | 25.7% | 0.5% | 61.2% | 82.7% | 53.1% | 42.9% |
| D3 layered, no vectors | current | 1200 | 5.4% | 0.0% | 24.1% | 0.4% | 60.3% | 83.3% | 52.2% | 42.4% |
| D3 layered, no vectors | current: look-alike group | 690 | 0.1% | 0.0% | 0.0% | 0.0% | 58.1% | 98.8% | 57.7% | 42.2% |
| D3 layered, no vectors | current: plain | 69 | 0.0% | 0.0% | 0.0% | 0.0% | 2.9% | 100.0% | 52.2% | 47.8% |
| D3 layered, no vectors | current: renamed in its history | 441 | 14.5% | 0.0% | 65.5% | 1.1% | 72.8% | 56.5% | 43.5% | 42.0% |
| D3 layered, no vectors | valid | 517 | 1.0% | 0.0% | 29.6% | 0.6% | 63.2% | 81.2% | 55.1% | 43.9% |
| D3 layered, no vectors | valid: look-alike group | 189 | 0.0% | 0.0% | 0.0% | 0.0% | 57.1% | 98.9% | 60.3% | 39.7% |
| D3 layered, no vectors | valid: plain | 27 | 0.0% | 0.0% | 0.0% | 0.0% | 3.7% | 100.0% | 66.7% | 33.3% |
| D3 layered, no vectors | valid: renamed in its history | 301 | 1.7% | 0.0% | 50.8% | 1.0% | 72.4% | 68.4% | 50.8% | 47.5% |
| D4 layered | pooled | 1717 | 3.4% | 0.0% | 22.0% | 0.5% | 59.4% | 86.0% | 54.2% | 42.3% |
| D4 layered | current | 1200 | 4.6% | 0.0% | 20.5% | 0.5% | 59.0% | 86.5% | 53.7% | 41.8% |
| D4 layered | current: look-alike group | 690 | 0.1% | 0.0% | 0.0% | 0.0% | 60.7% | 98.8% | 57.7% | 42.2% |
| D4 layered | current: plain | 69 | 0.0% | 0.0% | 0.0% | 0.0% | 2.9% | 100.0% | 52.2% | 47.8% |
| D4 layered | current: renamed in its history | 441 | 12.2% | 0.0% | 55.8% | 1.4% | 65.1% | 65.1% | 47.6% | 40.1% |
| D4 layered | valid | 517 | 0.8% | 0.0% | 25.5% | 0.4% | 60.3% | 84.9% | 55.5% | 43.7% |
| D4 layered | valid: look-alike group | 189 | 0.0% | 0.0% | 0.0% | 0.0% | 59.3% | 98.9% | 60.3% | 39.7% |
| D4 layered | valid: plain | 27 | 0.0% | 0.0% | 0.0% | 0.0% | 3.7% | 100.0% | 66.7% | 33.3% |
| D4 layered | valid: renamed in its history | 301 | 1.3% | 0.0% | 43.9% | 0.7% | 66.1% | 74.8% | 51.5% | 47.2% |
| D5 oracle | pooled | 1717 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% | 57.4% | 42.6% |
| D5 oracle | current | 1200 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% | 57.5% | 42.5% |
| D5 oracle | current: look-alike group | 690 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% | 57.8% | 42.2% |
| D5 oracle | current: plain | 69 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% | 52.2% | 47.8% |
| D5 oracle | current: renamed in its history | 441 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% | 57.8% | 42.2% |
| D5 oracle | valid | 517 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% | 57.1% | 42.9% |
| D5 oracle | valid: look-alike group | 189 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% | 60.3% | 39.7% |
| D5 oracle | valid: plain | 27 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% | 66.7% | 33.3% |
| D5 oracle | valid: renamed in its history | 301 | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 100.0% | 54.2% | 45.8% |
| F0 latest-only flag | pooled | 1717 | 7.4% | 7.4% | 46.5% | 46.5% | 0.0% | 66.0% | 46.9% | 45.7% |
| F0 latest-only flag | current | 1200 | 8.6% | 8.6% | 39.5% | 39.5% | 0.0% | 72.3% | 46.7% | 44.8% |
| F0 latest-only flag | current: look-alike group | 690 | 1.6% | 1.6% | 4.5% | 4.5% | 0.0% | 95.8% | 55.5% | 42.9% |
| F0 latest-only flag | current: plain | 69 | 0.0% | 0.0% | 5.8% | 5.8% | 0.0% | 97.1% | 52.2% | 47.8% |
| F0 latest-only flag | current: renamed in its history | 441 | 20.9% | 20.9% | 99.5% | 99.5% | 0.0% | 31.7% | 32.0% | 47.2% |
| F0 latest-only flag | valid | 517 | 4.6% | 4.6% | 62.9% | 62.9% | 0.0% | 51.3% | 47.6% | 47.8% |
| F0 latest-only flag | valid: look-alike group | 189 | 3.2% | 3.2% | 11.6% | 11.6% | 0.0% | 75.7% | 56.6% | 40.2% |
| F0 latest-only flag | valid: plain | 27 | 3.7% | 3.7% | 11.1% | 11.1% | 0.0% | 70.4% | 51.9% | 44.4% |
| F0 latest-only flag | valid: renamed in its history | 301 | 5.6% | 5.6% | 99.7% | 99.7% | 0.0% | 34.2% | 41.5% | 52.8% |
| D4 layered, fast current filter (F2) | pooled | 1200 | 4.6% | 0.0% | 20.5% | 0.5% | 59.0% | 86.5% | 53.7% | 41.8% |
| D4 layered, fast current filter (F2) | current | 1200 | 4.6% | 0.0% | 20.5% | 0.5% | 59.0% | 86.5% | 53.7% | 41.8% |
| D4 layered, fast current filter (F2) | current: look-alike group | 690 | 0.1% | 0.0% | 0.0% | 0.0% | 60.7% | 98.8% | 57.7% | 42.2% |
| D4 layered, fast current filter (F2) | current: plain | 69 | 0.0% | 0.0% | 0.0% | 0.0% | 2.9% | 100.0% | 52.2% | 47.8% |
| D4 layered, fast current filter (F2) | current: renamed in its history | 441 | 12.2% | 0.0% | 55.8% | 1.4% | 65.1% | 65.1% | 47.6% | 40.1% |

## Speed (Qdrant server)

Qdrant 1.20.3, single node in Docker on this Mac, one gRPC client for the whole run; live documents of 3 pages; 20 planned documents per setting; filters on 100,000 units, 30 warm-up queries and 300 interleaved rounds, 5 repetitions (medians of p50 and p95).

| Measurement | Value | Limit | Samples | Pass |
|---|---|---|---|---|
| detection per page, 20 pages, 1000 live documents | median 1.40 / p95 1.66 ms | 10 / 25 ms | 20 | yes |
| probe round trips, 20 pages, 1000 live | max 1 | 4 | 20 | yes |
| detection per page, 200 pages, 1000 live documents | median 0.35 / p95 0.36 ms | 10 / 25 ms | 20 | yes |
| probe round trips, 200 pages, 1000 live | max 1 | 4 | 20 | yes |
| detection per page, 20 pages, 10000 live documents | median 4.81 / p95 6.13 ms | 10 / 25 ms | 20 | yes |
| probe round trips, 20 pages, 10000 live | max 1 | 4 | 20 | yes |
| detection per page, 200 pages, 10000 live documents | median 0.46 / p95 0.51 ms | 10 / 25 ms | 20 | yes |
| plan() for 200 pages, 10,000 live documents | p95 102.6 ms | 500 ms | 20 | yes |
| probe round trips, 200 pages, 10000 live | max 1 | 4 | 20 | yes |
| added filter latency, 100,000 units, F0 latest-only flag | -0.10 / -0.19 ms | +3 / +10 ms | 1500 | yes |
| added filter latency, 100,000 units, F1 revcite current (full) | -0.27 / -0.43 ms | +3 / +10 ms | 1500 | yes |
| added filter latency, 100,000 units, F2 revcite current (two fields) | -0.18 / -0.30 ms | +3 / +10 ms | 1500 | yes |

- memory: registry file 138.9 MB for 10000 documents (13.9 kB each, including the WAL-free main file only); a fingerprint is 128 x 8 bytes plus 32 lookup rows
- time wait: {'before': 2, 'after': 1}

## Thresholds used (frozen before the run)

```json
{
  "D2": {
    "text_low": 0.37,
    "text_high": 0.62,
    "text_only_high": 0.94,
    "vector_low": 0.18,
    "vector_high": 0.91,
    "identifier_text_floor": 0.76,
    "identifier_vector_floor": 0.63,
    "close_margin": 0.1,
    "cutoff": 0.95
  },
  "D3": {
    "text_low": 0.37,
    "text_high": 0.62,
    "text_only_high": 0.94,
    "vector_low": 0.18,
    "vector_high": 0.91,
    "identifier_text_floor": 0.76,
    "identifier_vector_floor": 0.63,
    "close_margin": 0.1,
    "cutoff": 0.95
  },
  "D4": {
    "text_low": 0.37,
    "text_high": 0.62,
    "text_only_high": 0.94,
    "vector_low": 0.18,
    "vector_high": 0.91,
    "identifier_text_floor": 0.76,
    "identifier_vector_floor": 0.63,
    "close_margin": 0.1,
    "cutoff": 0.95
  }
}
```

Run time 358.7 s; 139512 distinct chunk embeddings; 1237 probe calls by D4.

## Addendum, 3 December 2026: after the registered run (the verdicts stand)

Everything above was generated by `bench/m6_run.py` with the registered seed and parameters at
`12db47e`, with the speed measurements of `bench/m6_speed.py` from the same commit. What follows
was found or measured afterwards. None of it changes a verdict. The replay behind sections 1, 2 and
6 is `bench/m6_analyse.py`: the same seed, code and settings, so the same outcomes.

### 1. The two false automatic links

- **Both are siblings that kept their template's document number by mistake.** The generator gives
  5% of siblings this hazard. The identifier rule linked them: the numbers agreed, and the shared
  content was above the calibrated floors.

  | Link | Text | Vectors |
  |---|---|---|
  | First | 0.79 | 0.66 |
  | Second | 0.87 | 0.83 |
  | Calibrated floor | 0.76 | 0.63 |
  | Highest of the 5 calibration pairs | 0.74 | 0.61 |

- Siblings share 70 to 95% of their text, so content alone cannot tell a copied number from a
  small revision.
- **The Wilson criterion could not have passed with 212 automatic links,** even with none false:
  the upper bound at 0 of 212 is 1.8%. Passing needs at least 253 automatic links with no false
  one. The point estimate also failed: 0.9% against 0.5%.

### 2. Flagged recall, and a harness artifact

- **14 detection cases came out as duplicates:** 5 of the 409 revisions, plus 9 first uploads and
  hard negatives.
  - Cause: a re-upload of the same file under the same name arrived in the same night and was
    registered first, so the original became `identical`.
  - Copies (bytes or text) had been moved to later nights before the registration; re-uploads had
    not.
  - This affects every system alike.
- **Excluding those 5 revisions,** D4's flagged recall is 402 of 404 (99.5%). The detection rule
  still fails, on auto-link recall: 50.8% against 80% on small and medium edits.
- **The two silent misses** are large rewrites (47% and 51% of the words); one has format noise.

### 3. What limits auto-link recall

- **D4's auto-link recall:**

  | Group | Recall |
  |---|---|
  | Readable, equal document numbers | 67.1% |
  | Absent numbers | 33.8% |
  | Conflicting numbers (never linked, by design) | 0% |
  | Tiny edits | 81.0% |
  | Small edits | 61.6% |
  | Medium edits | 34.0% |
  | Large edits | 0% |

- **The thresholds are high.** The content rule needs text containment of at least 0.62 and vector
  coverage of at least 0.91 at a cosine of 0.95. The identifier rule needs text of at least 0.76 or
  vectors of at least 0.63.
- **Why.** Calibration put them this high because siblings from one template, and siblings with
  copied numbers, reach similar scores.
- **The consequence.** With the lexical embedder, medium and large revisions without a readable
  number cannot be told from siblings by content, so they go to the review queue instead.

### 4. The review queue nobody reviews

- **510 files went to the queue:** 38.1% of the detection cases. 40.2% of them are true revisions,
  and 299 are hard negatives.
- **Disclosure becomes the norm.** With nobody reviewing, 59.4% of all answers disclose a pending
  pair (60.7% for documents in look-alike groups).
- **D4's raw rates,** stale 3.4% and mixing 22.0%, are what those answers show besides the
  disclosure.

### 5. Retrieval misses, for every system

- In about 42% of questions the fact-bearing chunk is not in the top 5, for every system,
  the oracle included (D5: 42.6%).
- The cause is the lexical embedder on long documents, not versioning. Stale and mixing rates count
  only what was returned.

### 6. Three batches whose order was unknown

- In three of the 1,340 detection cases, a family's first and second revisions arrived in one
  night, without readable revision codes, and the first had no time hint. The order inside the group
  was unknown.
  - **Twice the two files had the same id.** revcite registered both under it, with a warning, in
    the wrong order: the older revision ended up in force.
  - **Once they had different ids.** The link stayed pending, as designed.

### 7. Speed notes

- **The filters' cost did not reproduce.** All three filters were faster than no filter on this
  collection, because a filter narrows the search. M5's 34% overhead of F1 over the flag did not
  reproduce (F1 2.94 ms against F0 3.11 ms at the median). Sub-millisecond differences vary between
  runs on this machine.
- **A slip in the speed output.** Its memory line says "32 lookup rows"; the calibrated fingerprint
  stores 64 per revision. The registry file was 138.9 MB for 10,000 three-page documents (13.9 kB
  each).

### 8. Conformance on the server

- **First attempt:** after the run, the server conformance suite failed with disconnects. Its
  harness used a REST client, which opens a connection per request; that exhausts Docker Desktop's
  port forwarding, as in M4.
- **After the fix** (one gRPC client per test, `7f89156`): all 41 server tests passed, including the
  connection-reuse test.

### 9. Secondary check on real text: VersionQA-Software

- **Data:** Hugging Face `VersionRAG/VersionQA-Software`, revision `6b76a11a`. Questions and
  chunking under CC BY 4.0; metrics only; the data is not redistributed.
- **Setup:** 882 versions of 50 documents; every version under its own path, one version rank per
  night.

| System | Later versions of documentation (273): linked right / pending right / new | Later versions of changelogs (559): linked / pending / new | Version mixing (869 questions) | Hits from the newest version |
|---|---|---|---|---|
| D0 | 0 / 0 / 273 | 0 / 0 / 559 | 99.2% | 9.5% |
| D2 | 129 / 139 / 5 | 1 / 124 / 434 | 94.4% | 18.9% |
| D3 | 129 / 139 / 5 | 1 / 124 / 434 | 94.4% | 18.9% |
| D4 | 140 / 128 / 5 | 1 / 129 / 429 | 97.6% | 16.0% |

- **No version was linked to the wrong document.** 1 to 2 first versions were flagged with a
  pending link to another document.
- **Changelog versions are distinct texts,** so staying separate is the expected result for them.
- **Version mixing stays high,** because pending pairs and all changelog versions stay in force.
  This check has no gold versions, so it measures no stale answers.

## Addendum 2, 4 December 2026: after the owner's review (the verdicts stand)

The owner reviewed M6. These notes answer the review; none of them changes a registered number or
verdict.

### 10. The automatic-link bar needed at least 253 links

- **With 212 automatic links, even zero false links gives a Wilson upper bound of 1.8%,** above
  the 1.5% limit. At least 253 links without a false one are needed. The point estimate (0.9%,
  limit 0.5%) fails on its own, so the verdict stands.
- **The chance of passing the same bar,** by the number of automatic links in a test and a system's
  true false-link rate (binomial arithmetic, not a measurement):

| Automatic links in the test | Most false links allowed | True rate 0.1% | True rate 0.3% | True rate 0.9% |
|---|---|---|---|---|
| 212 | none passes | 0% | 0% | 0% |
| 253 | 0 | 78% | 47% | 10% |
| 600 | 3 | 100% | 89% | 21% |
| 1,500 | 7 | 100% | 91% | 4% |

### 11. Two kinds of filing in the "automatic links" column

- **The column counts every file filed into an existing document:** by an automatic link, or by a
  known id. A known id means an earlier file of the same night used the id; the file then joins
  that document without any link.
- **D0's 2 and 2 of D4's 212 are of the second kind.** D4 made 210 automatic links; 2 false of 210
  is 0.95%. The follow-up report counts the two kinds apart.

### 12. All answers and undisclosed answers

Rule 3 counts only undisclosed answers. Over all answers:

| System | Stale | Mixing |
|---|---|---|
| D0 id only | 6.6% | 43.0% |
| D1 name hint (M5) | 5.2% | 35.6% |
| D4 layered | 3.4% | 22.0% |

Detection roughly halves stale and mixed answers. The rest is disclosed, not prevented.

### 13. Where the queue and the disclosures come from

- **D4's queue:** 510 files, of which 205 revisions, 300 look-alike documents and 5 first uploads.
- **The corpus is heavy on look-alikes.** They are 447 of the 1,340 files under a new id (33%),
  and 690 of the 1,200 current questions (57.5%) come from families in a look-alike group.
- **In those families no revision was renamed,** so every pending pair there links two different
  documents. Still, 60.7% of their answers carry a disclosure; D0 is stale in 1.4% and mixed in
  4.3% of them.
- **In families with a renamed revision** (441 current questions), D4 discloses 65.1%, against
  D0's 20.9% stale and 99.5% mixed.
- **Arithmetic, not a measurement:** at a 10% look-alike share, with every class at its measured
  queue rate, D4's queue would hold 27.9% of the files, 74.1% of them revisions. The follow-up
  report has the table.

### 14. Automatic links off: the follow-up run

- **revcite's default became `auto_link=False`** (`ce5dc4f`). The registered systems pass
  `auto_link=True` explicitly.
- **A follow-up run measured D4 with links off** on this test split:
  [REPORT-M6-FOLLOWUP.md](REPORT-M6-FOLLOWUP.md), plan
  [PLAN-M6-FOLLOWUP.md](PLAN-M6-FOLLOWUP.md) committed alone before the run (`36b0342`). It is
  post-hoc: nothing tuned, and every registered number reproduced exactly.
- **Results with links off:**
  - queue: 720 files (53.7% of the files under a new id), 55.8% of them revisions;
  - over all answers: 6.1% stale and 40.1% mixed;
  - undisclosed: 0.0% and 0.0%;
  - 75.9% of answers carry a disclosure;
  - citation revision right: 72.2%.
- **Rule 3, applied unchanged, passes.** Rule 2 fails by construction.
- **On VersionQA:** 0 links, 398 pending, 434 separate; version mixing 99.2%, as D0.

### 15. A rule to try in M7

- **Both false links had revision codes that cannot be compared** (`bench/results/m6-analysis.json`:
  identifier rule, revision relation "incomparable").
- **The rule:** link automatically only when the new revision code is clearly newer.
- **What it needs:** fresh test data, since this split has been seen, and enough automatic links
  for section 10.
