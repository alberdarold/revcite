# revcite-judge (add-on, pre-alpha)

Optional judges for revcite's review queue (ADR 0009). A judge orders the pending links and
suggests `likely-revision`, `likely-different` or `dont-know`. **It never links:** a reviewer, or
code the host writes, confirms or rejects.

It also has a **decision chain** that needs no reviewer (ADR 0010, ADR 0011): a local model first, a
cloud model only for pairs that stay unsure and only if you switch it on. So far the chain only
**records** what it would do.

revcite does not depend on this package. This package depends on revcite.

| Judge | Name | Needs |
|---|---|---|
| J0 | `QueueOrder`: today's order, oldest first | nothing |
| J1 | `LayerScore`: the stored layer scores | nothing |
| J2a | `LogisticJudge`: logistic regression on the stored evidence | `[classical]` |
| J2b | `BoostedJudge`: gradient-boosted trees on the same features | `[classical]` |
| J3 | `LocalModelJudge`: a local language model, through OpenVINO GenAI | `[openvino]` |

Classical judges are trained on reviewers' decisions (`Registry.link_labels()`) or on labelled
views, and see only content-free evidence. `views.text_view` adds bounded text excerpts for judges
that read text.

On unseen synthetic data J3 ordered the queue better than the trained judges, and 2 of its 1,476
`REVISION` answers were wrong. Its `DIFFERENT` answers are not safe: 68 were real revisions
([M7 report](../../bench/REPORT-M7.md)). In that run the model's confidence was always 100% because
of a bug in our OpenVINO backend. The bug is fixed.

```bash
revcite-judge rank --registry ./registry --judge j1 --out suggestions.jsonl
```

## The decision chain (record mode)

```toml
# revcite.toml
[decide]
mode  = "record"                        # "off" is the default; "auto" is refused for now
local = "openvino:/models/gemma-4-e4b"
# min_confidence = 0.99                 # off by default, see below

[decide.cloud]
enabled = false                         # off by default
model   = "vertex:gemini-3.5-flash-lite"
content = "excerpts"                    # or "evidence": no passages of the text
max_calls_per_run = 500

[provider.vertex]
project  = "my-project"
location = "europe-west8"
```

```python
from revcite_judge.chain import decide_links
from revcite_judge.settings import Settings

report = decide_links(registry, settings=Settings.from_toml("revcite.toml"), text_of=text_of)
print(report.counts)
```

`text_of(namespace, doc_id)` returns the text of the revision in force: revcite keeps no text.
`cloud=True` or `cloud=False` overrides the switch for one run, for example per collection.

```bash
revcite-judge check --config revcite.toml        # ask each model about one made-up pair
revcite-judge report --registry ./registry --pairs   # what would have been linked and closed
```

Read the `different` list of the report too: a wrong one leaves an outdated document in force.

**Parts of a series.** When both documents state which part they are and the parts differ, the pair
stays unsure (`part-numbers-differ`). No model is asked, so it is neither linked nor closed. The check
reads the title, the file name and the first 12 lines of the text.

| Covered | Not covered |
|---|---|
| part, pt., Teil, Parte, Partie, Deel, Część, Část, Partea | Scandinavian *Del* ("of the" in Italian and Spanish), Czech *List*, all other languages and scripts |
| volume, vol., Band, Bd., Volumen, Tomo, Tome, Tom, Volym | numbers before the word ("2nd part", "2. Teil") and as words ("Part Two") |
| sheet, sht., Blatt, Foglio, Feuille(t), Hoja, Folha, Blad, Arkusz | a part that only the document number shows (`SPEC-104-2`) |
| annex(e), Anlage, Allegato, Anexo, Bijlage, Bilag(a), Załącznik, Příloha | a text without line breaks, or a line that runs on after the number ("PART 1 GENERAL"): title and file name still count |
| appendix, Anhang, Appendice, Apéndice, Apêndice | sections and chapters |
| `2`, `02`, `2a`, `2.1`, `2-1`, `II` (to 39), `A`, `A1`, `A.1`, "2 of 5" | numbers above 999, and "Part No. 12": a component |

Left alone on purpose: references ("see Part 2"), documents with several parts ("Part 1 and 2"), and
quantities ("Volume 50 l"). Only the same kind is compared. `Part 2a` and `Part 2b` count as different
parts, so a file name that uses the letter as a revision stays unsure.

**Least confidence.** `min_confidence` in `[decide]` applies to the local model's `REVISION` answers, the
one in `[decide.cloud]` to the cloud model's. Below it a pair is unsure (`low-confidence`) and goes the way
of any other unsure pair. A model that gives no confidence then never links (`no-confidence`).

There is **no default**. A confidence is a model's own probability for its answer. Another model, another
compression of the same model or another prompt spreads it differently, so a number found with one says
nothing about the next. To find yours: run in record mode, look at pairs whose answer you know, and take a
value above the wrong `REVISION` answers. `Registry.link_decisions()` holds the confidences.

**Changed rules.** Each decision is stored under a name such as `chain/2:my-model@p2>=0.99`: the version of
the rules, the model, the prompt and the least confidence. When one of them changes, the pairs are asked
about again, in the cloud too, and `report` says if it still shows answers of an earlier setup.

| Provider | Extra | Slot |
|---|---|---|
| `openvino:<folder>` | `[openvino]` | local |
| `openai:<model>` with a `base_url` on this machine (llama.cpp, vLLM, Ollama) | `[openai]` | local |
| `openai:<model>` | `[openai]` | cloud |
| `vertex:<model>`, `gemini:<model>` | `[google]` | cloud |
| `anthropic:<model>` | `[anthropic]` | cloud |
| `FunctionModel(function, name=..., egress=...)`, sync or async | none | either |

**What leaves the machine.** Nothing while the cloud is off; no cloud client is made then. When it is
on, only pairs that stay unsure are sent: file names, titles, document numbers, revision labels, scores,
and at most 900 words of each document. `content = "evidence"` leaves the words out, but names and
titles can be confidential too. Each decision records whether text was sent and to which model.

**Failures** leave a pair unsure. If the local model fails, the pair is not sent to the cloud.

**Credentials** come from the vendor's own sign-in or an environment variable named with `api_key_env`.
They are refused in the settings file.

**Limits**

- The chain is measured on synthetic development data only, with one model, and the rules above were
  found on that data. On fresh data 1 of 362 links was still wrong, with a least confidence of 0.999
  ([report](../../bench/REPORT-M8-DEV.md)). Use it to look, not to rely on.
- **Known gap, accepted for now:** a reworded copy of a document that is filed as a document of its own, for
  example under the title "operating summary", can be linked as the new revision of the original. The confidence
  can be 0.9999, so no useful `min_confidence` stops it. It helps to give revcite the document
  numbers: if it knows both and they conflict, the local model alone never links the pair. How the model
  treats short summaries is not measured.
- A gateway on this machine that passes questions on looks local. Say `egress = true` for it.
- If your program turns on debug logging for a vendor's package, that package may log the text it sends.
- If the program dies between a cloud call and its record, the record of that one call is lost.
- Text inside a document can try to steer the model. The prompt marks it as data, which helps and
  guarantees nothing.
- Of the built-in providers, only OpenVINO returns a confidence. A function of your own can return one.

## Status

Pre-alpha and not on PyPI. Install it from a clone, with the extras you need:

```bash
pip install "revcite[qdrant]" "./addons/revcite-judge[openvino]"
```

Design: [ADR 0009](../../docs/adr/0009-judging-interface.md) (judges),
[ADR 0010](../../docs/adr/0010-automatic-decisions.md) (decisions without a person) and
[ADR 0011](../../docs/adr/0011-model-gate-and-egress.md) (models, and when text may leave the machine).
