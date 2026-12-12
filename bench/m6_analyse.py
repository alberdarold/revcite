# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Post-hoc analysis of the registered M6 run (addendum material; it changes no verdict).

Replays D4 on the test split (the same seed, code and settings as the registered run, so the
same outcomes) and explains the cases behind the verdicts:

- every false automatic link, with its rule and scores;
- detection cases with an outcome that does not fit their kind (a revision reported as a duplicate,
  a first upload filed in its own family), and whether a re-upload of the same file was registered
  before it in the same night;
- revisions missed silently.

Usage: ``python bench/m6_analyse.py`` (writes ``bench/results/m6-analysis.json``).
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import m6_data
import m6_eval
from m6_configs import CONFIGS
from m6_run import TEST_SEED
from m6_systems import Layered, Run

HERE = Path(__file__).resolve().parent


def main() -> None:
    corpus = m6_data.generate(TEST_SEED)
    layered = Layered(corpus, CONFIGS["D4"])
    run = Run(corpus, [layered])
    run.ingest()
    cases = m6_eval.cases(corpus)
    by_id = {spec.file_id: spec for spec in corpus.files}
    reuploads = {(spec.family, spec.seq): spec for spec in corpus.files if spec.kind == "reupload"}
    out: dict[str, Any] = {"false_links": [], "odd": [], "silent": []}
    for case in cases:
        result = m6_eval.classify(case, layered)
        outcome = layered.outcomes[case.spec.file_id]
        spec = case.spec
        row: dict[str, Any] = {
            "file": spec.file_id,
            "kind": spec.kind,
            "group": spec.group_kind,
            "bucket": spec.bucket,
            "result": result,
            "decision": outcome.decision,
            "reasons": list(outcome.reasons),
        }
        if result == "linked-wrong":
            linked = layered.family_of_doc.get(outcome.linked_to or "")
            target = corpus.families.get(linked or -1)
            row["linked_family_kind"] = target.group_kind if target else None
            row["same_group"] = target is not None and target.group == spec.group
            row["number"] = spec.number
            row["linked_number"] = target.number if target else None
            row["candidates"] = [
                {
                    k: c.get(k)
                    for k in (
                        "level",
                        "rule",
                        "text_score",
                        "vector_score",
                        "doc_number",
                        "revision",
                        "same_name",
                    )
                }
                for c in outcome.candidates
            ]
            out["false_links"].append(row)
        elif (case.truth == "revision" and result == "duplicate") or (
            case.truth in ("first upload", "hard negative")
            and result in ("linked-right", "unsure-right", "duplicate")
        ):
            again = reuploads.get((spec.family, spec.seq))
            row["reupload_same_night"] = again is not None and again.night == spec.night
            out["odd"].append(row)
        elif case.truth == "revision" and result == "new":
            row["edit_fraction"] = spec.edit_fraction
            row["noise"] = spec.noise is not None
            out["silent"].append(row)
    out["odd_summary"] = Counter(
        (row["kind"], row["result"], row.get("reupload_same_night")) for row in out["odd"]
    ).most_common()
    out["odd_summary"] = [[list(key), count] for key, count in out["odd_summary"]]
    written = HERE / "results" / "m6-analysis.json"
    written.write_text(json.dumps(out, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"false_links": out["false_links"], "odd_summary": out["odd_summary"],
                      "silent": out["silent"]}, indent=1, default=str)[:6000])  # fmt: skip
    layered.close()
    del by_id


if __name__ == "__main__":
    main()
