# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The add-on's judges: features, J0, J1, J2a, J2b, text excerpts and the command line."""

from __future__ import annotations

import json
import random
from collections.abc import Mapping
from pathlib import Path

import pytest
from tests.test_links import NS, Host, _unsure_pair, spec

from revcite.deciding import Answer, LinkDecision, link_basis
from revcite.judging import LINK_FEATURES, LinkJudge, pair_view, rank_queue
from revcite_judge import FEATURE_NAMES, LayerScore, QueueOrder, vectorize
from revcite_judge.cli import main
from revcite_judge.views import excerpts, text_view


def _features(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = dict.fromkeys(LINK_FEATURES)
    base.update(overrides)
    return base


def _corpus(n: int, seed: int = 7) -> list[tuple[Mapping[str, object], bool]]:
    """Synthetic labelled evidence: revisions score high and share the number; look-alikes
    score high on text but often conflict on the number."""
    rng = random.Random(seed)
    out: list[tuple[Mapping[str, object], bool]] = []
    for i in range(n):
        revision = i % 2 == 0
        text = rng.uniform(0.6, 1.0) if revision else rng.uniform(0.3, 0.9)
        number = "agree" if revision or rng.random() < 0.1 else rng.choice(["conflict", "absent"])
        out.append(
            (
                _features(
                    text_score=text,
                    vector_score=rng.uniform(0.4, 1.0),
                    doc_number=number,
                    revision="newer" if revision else "incomparable",
                    level="flag",
                ),
                revision,
            )
        )
    return out


# -- features ---------------------------------------------------------------------------------
def test_vectorize_has_one_value_per_column() -> None:
    row = vectorize(_features(text_score=0.8, doc_number="agree", same_name=True, rule=None))
    assert len(row) == len(FEATURE_NAMES)
    columns = dict(zip(FEATURE_NAMES, row, strict=True))
    assert columns["text_score"] == 0.8
    assert columns["text_score_missing"] == 0.0
    assert columns["vector_score_missing"] == 1.0
    assert columns["same_name"] == 1.0
    assert columns["doc_number=agree"] == 1.0
    assert columns["rule=other"] == 1.0


def test_vectorize_clips_and_ignores_odd_values() -> None:
    columns = dict(
        zip(
            FEATURE_NAMES,
            vectorize({"text_score": 1.7, "jaccard": True, "revision": "weird"}),
            strict=True,
        )
    )
    assert columns["text_score"] == 1.0
    assert (columns["jaccard"], columns["jaccard_missing"]) == (0.0, 1.0)
    assert columns["revision=other"] == 1.0


# -- J0 and J1 --------------------------------------------------------------------------------
def test_queue_order_and_layer_score(host: Host) -> None:
    _unsure_pair(host)
    (link,) = host.registry.pending_links(NS)
    view = pair_view(host.registry, link)
    (j0,) = QueueOrder().judge([view])
    assert (j0.verdict, j0.score, j0.judge) == ("dont-know", 0.5, "j0-queue-order@1")
    (j1,) = LayerScore().judge([view])
    assert j1.verdict == "dont-know"
    known = [view.features[n] for n in ("text_score", "vector_score")]
    assert j1.score == pytest.approx(max(v for v in known if isinstance(v, float)))
    empty = view.__class__(view.link_id, NS, view.older, view.newer, _features())
    (none,) = LayerScore().judge([empty])
    assert (none.score, none.reason) == (0.0, "no layer score")


def test_judges_satisfy_the_protocol() -> None:
    judges: list[LinkJudge] = [QueueOrder(), LayerScore()]
    assert [j.name for j in judges] == ["j0-queue-order@1", "j1-layer-score@1"]


# -- J2 ---------------------------------------------------------------------------------------
def test_classical_judges_learn_and_suggest(host: Host) -> None:
    classical = pytest.importorskip("revcite_judge.classical")
    pytest.importorskip("sklearn")
    train, test = _corpus(400), _corpus(200, seed=8)
    for kind in (classical.LogisticJudge, classical.BoostedJudge):
        judge = kind(revision_at=0.9, different_at=0.1)
        judge.fit(train)
        probs = judge.probabilities([f for f, _ in test])
        positives = [p for p, (_, y) in zip(probs, test, strict=True) if y]
        negatives = [p for p, (_, y) in zip(probs, test, strict=True) if not y]
        assert sum(positives) / len(positives) > sum(negatives) / len(negatives) + 0.3
        assert judge.name.startswith(f"{judge.kind}@n400-p200")
    _unsure_pair(host)
    judge = classical.LogisticJudge()
    judge.fit(train)
    (suggestion,) = rank_queue(host.registry, judge)
    assert suggestion.verdict == "dont-know"
    assert 0.0 <= suggestion.score <= 1.0


def test_logistic_judge_round_trips_through_json() -> None:
    classical = pytest.importorskip("revcite_judge.classical")
    pytest.importorskip("sklearn")
    judge = classical.LogisticJudge(revision_at=0.95, different_at=0.05)
    judge.fit(_corpus(300))
    saved = classical.LogisticJudge.from_json(judge.to_json())
    sample = [f for f, _ in _corpus(50, seed=9)]
    assert saved.probabilities(sample) == pytest.approx(judge.probabilities(sample), abs=1e-9)
    assert saved.name == judge.name
    assert set(judge.weights()) == set(FEATURE_NAMES)
    assert judge.weights()["doc_number=agree"] > 0
    with pytest.raises(ValueError, match="feature columns"):
        classical.LogisticJudge.from_json(json.dumps({"kind": "other"}))


def test_classical_judges_are_checked() -> None:
    classical = pytest.importorskip("revcite_judge.classical")
    with pytest.raises(ValueError, match="below"):
        classical.LogisticJudge(revision_at=0.4, different_at=0.6)
    judge = classical.BoostedJudge()
    with pytest.raises(ValueError, match="fit"):
        judge.probabilities([_features()])
    with pytest.raises(ValueError, match="fit"):
        classical.LogisticJudge().weights()
    with pytest.raises(ValueError, match="fit"):
        classical.LogisticJudge().to_json()
    with pytest.raises(ValueError, match="both"):
        judge.fit([(_features(), True), (_features(), True)])


def test_classical_judges_train_on_reviewer_labels(host: Host) -> None:
    classical = pytest.importorskip("revcite_judge.classical")
    pytest.importorskip("sklearn")
    _unsure_pair(host)
    (link,) = host.registry.pending_links(NS)
    host.registry.reject_link(link.link_id, actor="reviewer")
    labels = host.registry.link_labels()
    pairs = classical.labelled(labels)
    assert pairs == [(labels[0].features, False)]
    with pytest.raises(ValueError, match="both"):
        classical.LogisticJudge().fit_labels(labels)


def test_a_reopened_pair_is_no_training_example(host: Host) -> None:
    """``reopen`` says that "different" was wrong or unproven, not that the pair is a revision."""
    classical = pytest.importorskip("revcite_judge.classical")
    _unsure_pair(host)
    (link,) = host.registry.pending_links(NS)
    basis = link_basis(host.registry, link)
    assert basis is not None
    host.registry.apply_decision(LinkDecision(link.link_id, Answer.DIFFERENT, "rule/1", basis))
    host.registry.reopen_link(link.link_id, actor="reviewer")
    labels = host.registry.link_labels()
    assert [label.decision for label in labels] == ["reopen"]
    assert classical.labelled(labels) == []


# -- text excerpts ----------------------------------------------------------------------------
def test_excerpts_keep_the_header_and_the_changes() -> None:
    same = [f"Paragraph {i} stays the same in both revisions." for i in range(30)]
    older = "SPEC-104 Rev A\n\n" + "\n\n".join([*same[:10], "Torque shall be 12 Nm.", *same[10:]])
    newer = "SPEC-104 Rev B\n\n" + "\n\n".join([*same[:10], "Torque shall be 14 Nm.", *same[10:]])
    old, new = excerpts(older, newer, header_words=4, budget_words=40)
    assert old[0].startswith("SPEC-104 Rev A")
    assert "Torque shall be 12 Nm." in old
    assert "Torque shall be 14 Nm." in new
    assert sum(len(p.split()) for p in new) <= 40
    assert excerpts("same text", "same text", header_words=2) == (("same text",), ("same text",))
    with pytest.raises(ValueError, match="header_words"):
        excerpts("a", "b", header_words=10, budget_words=5)


def test_text_view_adds_excerpts(host: Host) -> None:
    _unsure_pair(host)
    texts = {"pump.pdf": spec("pump"), "pump-housing.pdf": "a different text"}
    seen: list[tuple[str, str]] = []

    def text_of(namespace: str, doc_id: str) -> str:
        seen.append((namespace, doc_id))
        return texts[doc_id]

    judge = QueueOrder()
    view = text_view(host.registry, text_of, header_words=5, budget_words=20)
    (link,) = host.registry.pending_links(NS)
    built = view(link)
    assert built.newer.excerpts[0] == "a different text"
    assert sum(len(p.split()) for p in built.older.excerpts) <= 20
    assert set(seen) == {(NS, "pump.pdf"), (NS, "pump-housing.pdf")}
    assert len(rank_queue(host.registry, judge, view=view)) == 1


# -- command line -----------------------------------------------------------------------------
def test_the_command_line_ranks_the_queue(
    host: Host, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _unsure_pair(host)
    path = tmp_path / "registry"
    host.registry.close()
    out = tmp_path / "suggestions.jsonl"
    assert main(["rank", "--registry", str(path), "--judge", "j1", "--out", str(out)]) == 0
    (line,) = out.read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["judge"] == "j1-layer-score@1"
    assert main(["rank", "--registry", str(path), "--judge", "j0"]) == 0
    assert "j0-queue-order@1" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="--model"):
        main(["rank", "--registry", str(path), "--judge", "j2a"])


def test_the_command_line_uses_a_saved_model(host: Host, tmp_path: Path) -> None:
    classical = pytest.importorskip("revcite_judge.classical")
    pytest.importorskip("sklearn")
    _unsure_pair(host)
    path = tmp_path / "registry"
    host.registry.close()
    judge = classical.LogisticJudge()
    judge.fit(_corpus(200))
    model = tmp_path / "model.json"
    model.write_text(judge.to_json(), encoding="utf-8")
    out = tmp_path / "s.jsonl"
    args = ["rank", "--registry", str(path), "--judge", "j2a", "--model", str(model)]
    assert main([*args, "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["judge"].startswith("j2a-logistic@")
