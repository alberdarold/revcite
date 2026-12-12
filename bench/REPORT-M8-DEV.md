# The decision chain on development data (M8)

- Date: 12 December 2026. **This is development data, not a registered test.** It cannot justify links without
  a person, and `mode = "auto"` is refused. The plan and the criteria: [PLAN-M8-RULES.md](PLAN-M8-RULES.md).
- Setup: synthetic documents in English (`m6_data.py`, seeds 41 and 45), `chain/2` of `revcite-judge`, prompt
  `p2`, the local model Gemma 4 E4B (int4, OpenVINO) on an integrated GPU, record mode. Intervals are 95%
  Wilson intervals.

## Result

**The 0.5% limit for wrong links is not shown to be met.** With a least confidence of 0.999, 1 of the 703 links
the chain would have made was wrong: 0.14%, interval 0.03% to 0.80%. The rules and the threshold were found on
seed 41, so its numbers are flattering. Seed 45 is the fresh one.

| | Seed 41: before the rules | Seed 41: with them | Seed 45: with them |
|---|---|---|---|
| Pending pairs | 1,266 | 1,266 | 1,501 |
| Would be linked | 367 | 341 | 362 |
| **Wrong links** | **15** (2.5% to 6.6%) | 0 (0% to 1.1%) | **1** (0.05% to 1.6%) |
| Right links lost to the threshold | | 11 of 352 | 13 of 374 |
| Would be closed as different | 242 | 235 | 268 |
| Of these, real revisions | 0 | 0 | 0 |
| Left unsure | 162 | 209 | 303 |

The two rules: documents that state different part numbers of a series stay unsure, and a `REVISION` below the
least confidence is unsure. Of the first 15 wrong links, 11 joined two parts of one series.

Seed 45 by threshold:

| Least confidence | None | 0.99 | 0.995 | 0.999 | 0.9995 |
|---|---|---|---|---|---|
| Wrong links | 6 of 380 | 3 of 377 | 2 of 375 | 1 of 362 | 1 of 339 |
| Right links lost, of 374 | 0 | 0 | 1 | 13 | 36 |

The columns with 0.99 or more, and seed 41 with the rules, replay the stored answers of one real run. A replay can meet
questions without a stored answer. They count as unsure: 9 on seed 41 and 21 on seed 45, at 0.999.

## Known gap

A reworded copy of a document that is filed as a document of its own can be linked as the new revision of the
original. In this data such pairs are titled "operating summary", but they are 85% to 100% as long as the
original. The one wrong link is of this kind, with a confidence of 0.99987, so no useful threshold stops it. If revcite
knows both document numbers and they conflict, the local model alone never links the pair.

A prompt that names summaries (`p3`) was tried against criteria written down before the run. It made 2 wrong
links of 713 and is not used.

## Not tested

- Real documents, other languages, short summaries, amendments, and text that tries to steer the model.
- Any other local model, and any cloud model. The least confidence of 0.999 belongs to this model only.
- Seed 46, reserved for one run with everything frozen.
- The pre-registered test of decisions. Showing 0.5% needs at least 765 links with none wrong.
