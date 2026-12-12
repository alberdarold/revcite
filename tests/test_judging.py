# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The judging interface (ADR 0009): views of pending links, suggestions, ranking the queue."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest

from revcite import LinkState
from revcite.judging import (
    LINK_FEATURES,
    LinkJudge,
    PairView,
    Suggestion,
    link_features,
    pair_view,
    rank_queue,
)

from .test_links import NS, Host, _unsure_pair, host, spec

__all__ = ["host"]  # the fixture, re-used from test_links


@dataclass
class FixedJudge:
    """A stub judge: a fixed score per newer document id; records the batches it saw."""

    scores: dict[str, float]
    name: str = "fixed@1"
    batches: list[list[PairView]] = field(default_factory=list)

    def judge(self, views: Sequence[PairView]) -> list[Suggestion]:
        self.batches.append(list(views))
        return [
            Suggestion(v.link_id, "dont-know", self.scores.get(v.newer.doc_id, 0.5), "", self.name)
            for v in reversed(views)
        ]


def _two_pending(host: Host) -> None:
    """Two pending links: pump-housing.pdf -> pump.pdf, and valve-body.pdf -> valve.pdf."""
    _unsure_pair(host)
    host.add("valve.pdf", spec("valve"), label="2")
    half = " ".join(spec("valve").split()[:150])
    other = " ".join(f"the fan {i} belt shall be replaced after {i * 9} days" for i in range(18))
    text = f"{half} {other}"
    plan = host.plan("valve-body.pdf", text)
    host.ingest(plan, text)
    assert len(host.registry.pending_links(NS)) == 2


def test_a_view_shows_both_documents_and_the_evidence(host: Host) -> None:
    _unsure_pair(host)
    (link,) = host.registry.pending_links(NS)
    view = pair_view(host.registry, link)
    assert (view.link_id, view.namespace) == (link.link_id, NS)
    assert (view.older.doc_id, view.older.label) == ("pump.pdf", "Rev.B")
    assert (view.newer.doc_id, view.newer.label) == ("pump-housing.pdf", None)
    assert view.older.excerpts == view.newer.excerpts == ()
    assert tuple(view.features) == LINK_FEATURES
    assert isinstance(view.features["text_score"], float)
    assert view.reasons
    added = view.with_excerpts(older=["old header"], newer=("new header", "changed clause"))
    assert added.older.excerpts == ("old header",)
    assert added.newer.excerpts == ("new header", "changed clause")
    assert view.older.excerpts == ()


def test_features_match_the_reviewers_labels(host: Host) -> None:
    _unsure_pair(host)
    (link,) = host.registry.pending_links(NS)
    features = link_features(link)
    host.registry.reject_link(link.link_id, actor="reviewer")
    (label,) = host.registry.link_labels()
    assert {name: label.features[name] for name in LINK_FEATURES} == features


def test_features_of_a_link_without_evidence_are_empty(host: Host) -> None:
    _unsure_pair(host)
    (link,) = host.registry.pending_links(NS)
    bare = type(link)(**{**_fields(link), "evidence": None})
    assert link_features(bare) == dict.fromkeys(LINK_FEATURES)
    view = pair_view(host.registry, bare)
    assert view.reasons == ()


def test_a_view_needs_both_documents(host: Host) -> None:
    _unsure_pair(host)
    (link,) = host.registry.pending_links(NS)
    with pytest.raises(ValueError, match="live"):
        pair_view(host.registry, type(link)(**{**_fields(link), "older": None}))
    with pytest.raises(ValueError, match="no live document"):
        pair_view(host.registry, type(link)(**{**_fields(link), "older": "gone.pdf"}))


def test_the_queue_is_ordered_by_score_and_nothing_changes(host: Host) -> None:
    _two_pending(host)
    before = [(link.link_id, link.state) for link in host.registry.pending_links(NS)]
    judge = FixedJudge({"pump-housing.pdf": 0.2, "valve-body.pdf": 0.9})
    ranked = rank_queue(host.registry, judge, batch_size=1)
    assert [s.score for s in ranked] == [0.9, 0.2]
    assert len(judge.batches) == 2
    after = [(link.link_id, link.state) for link in host.registry.pending_links(NS)]
    assert after == before
    assert all(state == LinkState.PENDING for _, state in after)


def test_ties_keep_the_queue_order(host: Host) -> None:
    _two_pending(host)
    queue = [link.link_id for link in host.registry.pending_links(NS)]
    ranked = rank_queue(host.registry, FixedJudge({}), namespace=NS)
    assert [s.link_id for s in ranked] == queue


def test_a_custom_view_adds_excerpts(host: Host) -> None:
    _unsure_pair(host)
    judge = FixedJudge({})

    def view(link: Any) -> PairView:
        return pair_view(host.registry, link).with_excerpts(older=["a"], newer=["b"])

    rank_queue(host.registry, judge, view=view)
    (batch,) = judge.batches
    assert (batch[0].older.excerpts, batch[0].newer.excerpts) == (("a",), ("b",))


def test_an_empty_queue_calls_no_judge(host: Host) -> None:
    host.add("pump.pdf", spec("pump"))
    judge = FixedJudge({})
    assert rank_queue(host.registry, judge) == []
    assert judge.batches == []


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        ("missing", "no answer"),
        ("twice", "twice"),
        ("stranger", "not given"),
    ],
)
def test_a_judge_must_answer_each_link_once(host: Host, answer: str, message: str) -> None:
    _unsure_pair(host)

    class Faulty:
        name = "faulty@1"

        def judge(self, views: Sequence[PairView]) -> list[Suggestion]:
            one = Suggestion(views[0].link_id, "dont-know", 0.5, "", self.name)
            return {
                "missing": [],
                "twice": [one, one],
                "stranger": [Suggestion("other", "dont-know", 0.5, "", self.name)],
            }[answer]

    with pytest.raises(ValueError, match=message):
        rank_queue(host.registry, Faulty())


def test_batch_size_must_be_positive(host: Host) -> None:
    with pytest.raises(ValueError, match="batch_size"):
        rank_queue(host.registry, FixedJudge({}), batch_size=0)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"verdict": "maybe"}, "verdict"),
        ({"score": 1.5}, "between 0 and 1"),
        ({"score": -0.1}, "between 0 and 1"),
        ({"score": math.nan}, "finite"),
        ({"score": True}, "finite"),
        ({"judge": ""}, "empty"),
        ({"link_id": ""}, "empty"),
    ],
)
def test_suggestions_are_checked(kwargs: dict[str, Any], message: str) -> None:
    base: dict[str, Any] = {
        "link_id": "l1",
        "verdict": "likely-revision",
        "score": 0.7,
        "reason": "same number, newer revision code",
        "judge": "j@1",
    }
    with pytest.raises(ValueError, match=message):
        Suggestion(**{**base, **kwargs})
    assert Suggestion(**base).to_dict() == base


def test_the_stub_satisfies_the_protocol() -> None:
    judge: LinkJudge = FixedJudge({})
    assert judge.name == "fixed@1"


def _fields(link: Any) -> dict[str, Any]:
    names = (
        "link_id",
        "namespace",
        "newer",
        "older",
        "state",
        "created_at",
        "decided_at",
        "decided_by",
        "reason",
        "detector",
        "evidence",
        "older_seq",
        "newer_key",
        "older_key",
    )
    return {name: getattr(link, name) for name in names}
