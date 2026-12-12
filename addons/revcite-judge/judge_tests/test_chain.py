# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The decision chain in record mode (M8.3), with scripted models."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import SECOND
from tests.test_deciding import VALUES, pending
from tests.test_links import NS, Host, spec

from revcite import Citation, Registry
from revcite.deciding import Answer, LinkBasis, LinkDecision, link_basis
from revcite_judge import chain, cli
from revcite_judge.chain import RunReport, decide_links
from revcite_judge.models import FunctionModel, Model, ModelError, Reply
from revcite_judge.settings import CloudSettings, Settings, SettingsError

A, B, C, D = (f"pump {rev}.pdf" for rev in "ABCD")
LOCAL = "chain/2:small@p2"
BOTH = "chain/2:small@p2+big@p2"


class Script:
    """A model that answers by the names of the two files, newer first. ``*`` is the default."""

    def __init__(
        self, answers: Mapping[tuple[str, str] | str, str | Exception], name: str = "small",
        egress: bool = False,
    ) -> None:  # fmt: skip
        self.answers, self.name, self.egress = dict(answers), name, egress
        self.asked: list[tuple[str, str]] = []
        self.questions: list[str] = []

    def ask(self, question: str) -> Reply:
        older, newer = re.findall(r"^- file: (.*)$", question, re.M)
        self.asked.append((newer, older))
        self.questions.append(question)
        answer = self.answers.get((newer, older), self.answers.get("*", "UNSURE"))
        if isinstance(answer, Exception):
            raise answer
        return Reply(answer, 0.9, 100, 2)


def small(**kwargs: Any) -> Script:
    return Script({"*": "REVISION"}, **kwargs)


def big(answers: Mapping[tuple[str, str] | str, str | Exception] | None = None) -> Script:
    return Script(answers or {"*": "REVISION"}, "big", egress=True)


TEXTS: dict[str, str] = {}


def add(host: Host, rev: str, code: str | None = "", number: str | None = "PMP-1") -> str:
    name = f"pump {rev}.pdf"
    TEXTS[name] = spec("pump", VALUES[rev])
    identifiers = {}
    if number:
        identifiers["doc_number"] = number
    if code is not None:
        identifiers["rev"] = code or rev
    host.add(name, TEXTS[name], auto_link=False, identifiers=identifiers)
    return name


def run(
    host: Host,
    local: Model | None,
    cloud: Model | None = None,
    *,
    text_of: Callable[[str, str], str] | None = None,
    on: bool | None = None,
    **more: Any,
) -> RunReport:
    settings = Settings(
        mode="record",
        local=local,
        cloud=CloudSettings(enabled=cloud is not None and on is None, model=cloud, **more),
    )
    return decide_links(
        host.registry,
        settings=settings,
        text_of=text_of or (lambda _ns, doc_id: TEXTS[doc_id]),
        namespace=NS,
        cloud=on,
    )


def outcomes(report: RunReport) -> dict[str, str]:
    """``{"BA": "link"}``: newer and older letter, outcome and reason."""
    return {
        p.newer[5] + p.older[5]: p.outcome + (f":{p.reason}" if p.reason else "")
        for p in report.pairs
    }


def untouched(host: Host) -> tuple[object, ...]:
    reg = host.registry
    return (
        reg._store.list_links(),
        reg._store.all_revisions(),
        reg.link_labels(),
        reg.pending_operations(),
        {key: dict(point) for key, point in host.store.points.items()},
    )


# -- record mode changes nothing but the record -----------------------------------------------


def test_a_chain_of_revisions_is_seen_as_one(host: Host) -> None:
    for rev in "ABC":
        add(host, rev)
    before = untouched(host)
    model = small()
    report = run(host, model)
    assert outcomes(report) == {"BA": "link", "CA": "chain", "CB": "link"}
    assert model.asked == [(B, A), (C, B)]  # C against A is pointless once B has replaced A
    assert untouched(host) == before
    assert host.current_docs() == {A, B, C}
    records = host.registry.link_decisions()
    assert [(r.decision.verdict, r.decision.decider, r.applied, r.actor) for r in records] == [
        (Answer.REVISION, LOCAL, False, "revcite-judge")
    ] * 2
    assert records[0].decision.confidence == 0.9
    assert not records[0].decision.egress
    assert host.registry.verify_log().problems == ()
    assert report.to_dict() == {
        "mode": "record",
        "counts": {"chain": 1, "link": 2},
        "local_calls": 2,
        "cloud_calls": 0,
        "cloud_input_tokens": 0,
        "cloud_output_tokens": 0,
        "errors": [],
    }


def test_the_second_run_asks_nothing_and_records_nothing(host: Host) -> None:
    for rev in "ABC":
        add(host, rev)
    first = run(host, small())
    head = host.registry.head()
    model = small()
    again = run(host, model)
    assert model.asked == []
    assert outcomes(again) == outcomes(first)
    assert host.registry.head() == head
    # A new file is compared with what the earlier decisions would have left in force.
    add(host, "D")
    assert outcomes(run(host, model))["DC"] == "link"
    assert model.asked == [(D, C)]


def test_a_changed_document_or_model_is_judged_again(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    run(host, small())
    TEXTS[B] = spec("pump", VALUES["C"])
    host.add(B, TEXTS[B], auto_link=False, identifiers={"doc_number": "PMP-1", "rev": "C"})
    model = small()
    run(host, model)
    assert len(model.asked) == 1
    other = small(name="other model")
    run(host, other)
    assert len(other.asked) == 1
    assert host.registry.link_decisions()[-1].decision.decider == "chain/2:other-model@p2"


@pytest.mark.parametrize("arrival", ["ABCD", "ACBD", "DCBA", "BADC", "CABD"])
@pytest.mark.parametrize("cloud_on", [False, True])
def test_the_record_shows_what_linking_would_do(host: Host, arrival: str, cloud_on: bool) -> None:
    """Really applying the recorded decisions, in order, is never refused and leaves pending
    exactly the pairs the run left unsure or blocked."""
    for rev in arrival:
        add(host, rev)
    reg = host.registry
    report = run(host, small(), big() if cloud_on else None)
    latest = {r.decision.link_id: r.decision for r in reg.link_decisions()}
    for pair in report.pairs:
        if pair.outcome in ("link", "close"):
            reg.apply_decision(latest[pair.link_id], [host.store], wait=False)
    host.clock.advance(10 * SECOND)
    left = {p.link_id for p in report.pairs if p.outcome in ("unsure", "blocked")}
    assert {link.link_id for link in reg.pending_links(NS)} == left
    assert host.current_docs() >= {D}
    assert reg.verify_log().problems == ()


def test_blocked_pairs_are_not_asked_about(host: Host) -> None:
    add(host, "C")
    add(host, "B")
    model = small()
    assert outcomes(run(host, model)) == {"BC": "blocked:older-code"}
    assert model.asked == []
    assert host.registry.link_decisions() == []


def test_different_closes_and_unsure_stays(host: Host) -> None:
    for rev in "ABC":
        add(host, rev)
    report = run(host, Script({(B, A): "DIFFERENT", (C, B): "UNSURE", (C, A): "perhaps"}))
    assert outcomes(report) == {"BA": "close", "CB": "unsure", "CA": "unsure:unreadable"}
    assert report.counts == {"close": 1, "unsure": 2, "unsure:unreadable": 1}
    assert outcomes(run(host, small())) == outcomes(report)  # also what could not be read


# -- doubts and the cloud ---------------------------------------------------------------------


def test_two_targets_are_a_doubt_the_cloud_can_settle(host: Host) -> None:
    """B was judged different from A, so both are in force when C resembles both."""
    for rev in "ABC":
        add(host, rev)
    local = Script({(B, A): "DIFFERENT", "*": "REVISION"})
    alone = run(host, local)
    assert outcomes(alone) == {
        "BA": "close",
        "CB": "unsure:two-targets",
        "CA": "unsure:two-targets",
    }
    cloud = big({(C, B): "DIFFERENT"})
    both = run(host, local, cloud)
    # Newest candidate first. Without B, A is the only target left, and no doubt remains.
    assert cloud.asked == [(C, B)]
    assert outcomes(both) == {"BA": "close", "CB": "close", "CA": "link"}
    by_pair = {r.decision.link_id: r.decision for r in host.registry.link_decisions()}
    assert by_pair[pending(host, C, B).link_id].decider == BOTH
    assert by_pair[pending(host, C, B).link_id].egress
    assert by_pair[pending(host, C, A).link_id].decider == LOCAL
    assert not by_pair[pending(host, C, A).link_id].egress
    assert (both.cloud_calls, both.cloud_input_tokens, both.cloud_output_tokens) == (1, 100, 2)


def test_what_another_model_said_is_no_second_target(host: Host) -> None:
    for rev in "ABC":
        add(host, rev)
    run(host, Script({(B, A): "DIFFERENT", (C, B): "DIFFERENT", (C, A): "REVISION"}))
    other = Script({(B, A): "DIFFERENT", (C, B): "REVISION", (C, A): "DIFFERENT"}, "other")
    assert outcomes(run(host, other)) == {"BA": "close", "CB": "link", "CA": "close"}


def test_an_existing_link_of_the_file_counts_as_a_target(host: Host) -> None:
    for rev in "ABC":
        add(host, rev)
    reg = host.registry
    reg.reject_link(pending(host, B, A).link_id)
    reg.confirm_link(pending(host, C, B).link_id, [host.store])
    host.clock.advance(SECOND)
    assert outcomes(run(host, small())) == {"CA": "unsure:two-targets"}


@pytest.mark.parametrize(
    ("number", "code", "text", "doubt"),
    [
        ("PMP-9", "", None, "number-conflict"),
        ("PMP-1", "2", None, "codes-not-comparable"),
        ("PMP-1", "", "X-1 X-1 X-1", "product-codes-differ"),
    ],
)
def test_doubts_stop_a_revision(
    host: Host, number: str, code: str, text: str | None, doubt: str
) -> None:
    add(host, "A")
    add(host, "B", code, number)
    if text is not None:
        TEXTS[A] += " " + text
        TEXTS[B] += " " + text.replace("X", "Z")
    assert outcomes(run(host, small())) == {"BA": f"unsure:{doubt}"}
    cloud = big()
    assert outcomes(run(host, small(), cloud)) == {"BA": "link"}  # the stronger model decides
    assert len(cloud.asked) == 1
    later = big()
    assert outcomes(run(host, small(), later)) == {"BA": "link"}
    assert outcomes(run(host, small(), later, on=False)) == {"BA": "link"}  # already known
    assert later.asked == []


def test_the_cloud_sees_only_pairs_that_stay_unsure(host: Host) -> None:
    for rev in "ABC":
        add(host, rev)
    cloud = big({"*": "UNSURE"})
    report = run(host, Script({(B, A): "REVISION", (C, B): "UNSURE"}), cloud)
    assert cloud.asked == [(C, B)]
    assert outcomes(report)["CB"] == "unsure"
    assert [r.decision.decider for r in host.registry.link_decisions()] == [LOCAL, LOCAL, BOTH]
    assert run(host, small(), cloud).cloud_calls == 0  # an unsure answer is not bought twice


def test_while_the_cloud_is_off_no_client_is_made(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(host, "A")
    add(host, "B")
    made: list[str] = []

    def build(spec: str, _options: object) -> Model:
        made.append(spec)
        if spec.startswith("vertex"):
            raise AssertionError("a cloud client was made")
        return Script({"*": "UNSURE"})

    monkeypatch.setattr("revcite_judge.settings.build", build)
    data = {
        "decide": {
            "mode": "record",
            "local": "openvino:/models/small",
            "cloud": {"enabled": False, "model": "vertex:big"},
        }
    }
    settings = Settings.from_mapping(data)
    text_of = {A: TEXTS[A], B: TEXTS[B]}

    def go(cloud: bool | None = None) -> RunReport:
        return decide_links(
            host.registry, settings=settings, text_of=lambda _, d: text_of[d], cloud=cloud
        )

    assert outcomes(go()) == {"BA": "unsure"}
    assert made == ["openvino:/models/small"]
    with pytest.raises(AssertionError, match="cloud client"):
        go(cloud=True)
    assert made == ["openvino:/models/small", "vertex:big"]  # the local answer was known


def test_evidence_only_sends_no_passage(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    local, cloud = Script({"*": "UNSURE"}), big()
    run(host, local, cloud, content="evidence")
    assert "shall be checked" in local.questions[0]
    assert "shall be checked" not in cloud.questions[0]
    assert "pump A.pdf" in cloud.questions[0]
    last = host.registry.link_decisions()[-1].decision
    assert (last.decider, last.egress) == ("chain/2:small@p2+big@p2-names", True)
    # Another setting is another question.
    full = big()
    run(host, local, full)
    assert len(full.asked) == 1


def test_a_host_without_a_local_model(host: Host) -> None:
    for rev in "ABC":
        add(host, rev)
    cloud = big()
    report = run(host, None, cloud)
    assert outcomes(report) == {"BA": "link", "CA": "chain", "CB": "link"}
    assert {r.decision.decider for r in host.registry.link_decisions()} == {"chain/2:none+big@p2"}
    assert run(host, None, cloud).cloud_calls == 0


# -- part numbers and the least confidence ----------------------------------------------------


def test_different_parts_are_never_linked_and_never_closed(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    texts = {A: "Pump - Part 1\n" + TEXTS[A], B: "Pump - Part 2\n" + TEXTS[B]}
    before = untouched(host)
    for answer in ("REVISION", "DIFFERENT"):
        local, cloud = Script({"*": answer}, f"says-{answer}"), big({"*": answer})
        report = run(host, local, cloud, text_of=lambda _ns, doc_id: texts[doc_id])
        assert outcomes(report) == {"BA": "unsure:part-numbers-differ"}
        # Known from the record: the second run does not need the text.
        assert outcomes(run(host, local, cloud, text_of=lambda *_: "")) == outcomes(report)
        assert local.asked + cloud.asked == []
    found = [r.decision for r in host.registry.link_decisions()]
    assert [(d.verdict, d.reason, d.confidence, d.egress, d.decider) for d in found] == [
        (Answer.UNSURE, "part-numbers-differ", None, False, f"chain/2:says-{answer}@p2")
        for answer in ("REVISION", "DIFFERENT")
    ]
    assert untouched(host) == before


def test_another_part_is_no_second_target(host: Host) -> None:
    """C says that it is part 2, as B does. A is part 1, so only B can be what C continues."""
    for rev in "ABC":
        add(host, rev)
    texts = {A: "Pump - Part 1\n" + TEXTS[A], B: "Pump - Part 2\n" + TEXTS[B],
             C: "Pump - Part 2\n" + TEXTS[C]}  # fmt: skip
    model = small()
    expected = {
        "BA": "unsure:part-numbers-differ",
        "CB": "link",
        "CA": "unsure:part-numbers-differ",
    }
    for _ in range(2):  # the second run knows it from the record
        assert outcomes(run(host, model, text_of=lambda _ns, d: texts[d])) == expected
    assert model.asked == [(C, B)]
    assert len(host.registry.link_decisions()) == 3


def test_part_numbers_also_count_without_a_local_model_or_text(host: Host) -> None:
    for part, rev in ((1, "A"), (2, "B")):
        name = f"pump part {part}.pdf"
        TEXTS[name] = spec("pump", VALUES[rev])
        host.add(name, TEXTS[name], auto_link=False, identifiers={"rev": rev})
    cloud = big()
    settings = Settings(
        mode="record", cloud=CloudSettings(enabled=True, model=cloud, content="evidence")
    )
    report = decide_links(host.registry, settings=settings)
    assert [(p.outcome, p.reason) for p in report.pairs] == [("unsure", "part-numbers-differ")]
    assert cloud.asked == []
    assert host.registry.link_decisions()[0].decision.decider == "chain/2:none"


def confident(confidence: float | None, answer: str = "REVISION", **kwargs: Any) -> Model:
    return FunctionModel(lambda _q: Reply(answer, confidence), **{"name": "small", **kwargs})


def decide(host: Host, **kwargs: Any) -> RunReport:
    settings = Settings(mode="record", **kwargs)
    return decide_links(host.registry, settings=settings, text_of=lambda _ns, doc: TEXTS[doc])


@pytest.mark.parametrize(
    ("confidence", "least", "outcome"),
    [
        (0.5, None, "link"),
        (None, None, "link"),  # nothing asked for, nothing missed
        (0.99, 0.99, "link"),
        (0.9899, 0.99, "unsure:low-confidence"),
        (None, 0.01, "unsure:no-confidence"),
        (float("nan"), 0.01, "unsure:no-confidence"),
        (1.5, 0.01, "unsure:no-confidence"),
    ],
)
def test_a_revision_needs_the_confidence_the_host_asks_for(
    host: Host, confidence: float | None, least: float | None, outcome: str
) -> None:
    add(host, "A")
    add(host, "B")
    model = confident(confidence, egress=False)
    for _ in range(2):  # the second run knows it from the record
        assert outcomes(decide(host, local=model, min_confidence=least)) == {"BA": outcome}
    assert len(host.registry.link_decisions()) == 1


def test_confidence_counts_for_revisions_only(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    model = confident(None, "DIFFERENT", egress=False)
    assert outcomes(decide(host, local=model, min_confidence=1.0)) == {"BA": "close"}


def test_a_pair_below_the_least_confidence_goes_to_the_cloud(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    local = confident(0.9, egress=False)
    for given, outcome in ((0.7, "unsure:low-confidence"), (None, "unsure:no-confidence"),
                           (0.8, "link")):  # fmt: skip
        cloud = confident(given, name=f"big-{given}")
        slot = CloudSettings(enabled=True, model=cloud, min_confidence=0.8)
        report = decide(host, local=local, cloud=slot, min_confidence=0.95)
        assert (outcomes(report), report.cloud_calls) == ({"BA": outcome}, 1)
    last = host.registry.link_decisions()[-1].decision
    assert last.decider == "chain/2:small@p2>=0.95+big-0.8@p2>=0.8"


def test_other_rules_or_another_least_confidence_judge_again(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An answer stored under other rules or another threshold is not taken for a new one."""
    add(host, "A")
    add(host, "B")
    model = small()  # confidence 0.9
    assert outcomes(decide(host, local=model)) == {"BA": "link"}
    assert outcomes(decide(host, local=model, min_confidence=0.95)) == {
        "BA": "unsure:low-confidence"
    }
    assert outcomes(decide(host, local=model, min_confidence=0.85)) == {"BA": "link"}
    assert len(model.asked) == 3
    assert outcomes(decide(host, local=model)) == {"BA": "link"}  # the first name again: known
    assert len(model.asked) == 3
    monkeypatch.setattr(chain, "CHAIN", "chain/next")
    decide(host, local=model)
    assert len(model.asked) == 4
    assert [r.decision.decider for r in host.registry.link_decisions()] == [
        "chain/2:small@p2",
        "chain/2:small@p2>=0.95",
        "chain/2:small@p2>=0.85",
        "chain/2:small@p2",  # recorded again, so that the last decision is the one that holds
        "chain/next:small@p2",
    ]


def test_the_longest_decider_name_fits(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    local, cloud = small(name="s" * 300), big()
    cloud.name = "b" * 300
    least = 0.012345678901234567
    slot = CloudSettings(enabled=True, model=cloud, content="evidence", min_confidence=least)
    assert outcomes(decide(host, local=Script({"*": "UNSURE"}, local.name), cloud=slot,
                           min_confidence=least)) == {"BA": "link"}  # fmt: skip
    assert len(host.registry.link_decisions()[-1].decision.decider) <= 200


# -- failures ---------------------------------------------------------------------------------


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    taken: list[float] = []
    monkeypatch.setattr(chain, "_sleep", taken.append)
    return taken


BUSY = ModelError("small: no answer (RateLimitError, HTTP 429)", transient=True)


def test_a_local_failure_is_never_sent_to_the_cloud(host: Host, pauses: list[float]) -> None:
    for rev in "AB":
        add(host, rev)
    cloud = big()
    report = run(host, Script({"*": BUSY}), cloud)
    assert outcomes(report) == {"BA": "unsure:local-failed"}
    assert cloud.asked == []
    assert (report.local_calls, pauses) == (3, [2.0, 4.0])
    assert report.errors == [str(BUSY)]
    assert host.registry.link_decisions() == []
    assert outcomes(run(host, small())) == {"BA": "link"}  # asked again in the next run


def test_a_failed_cloud_call_is_recorded_and_asked_again(host: Host, pauses: list[float]) -> None:
    add(host, "A")
    add(host, "B")
    local = Script({"*": "UNSURE"})
    for _ in range(2):
        report = run(host, local, big({"*": BUSY}))
        assert outcomes(report) == {"BA": "unsure:cloud-failed"}
        assert report.cloud_calls == 3
    assert len(pauses) == 4
    found = [r.decision for r in host.registry.link_decisions()]
    assert [(d.decider, d.reason, d.egress) for d in found] == [
        (LOCAL, "", False),
        (BOTH, "failed", True),  # text may have left the machine, so each run leaves a trace
        (BOTH, "failed", True),
    ]
    assert len(local.asked) == 1
    assert outcomes(run(host, local, big())) == {"BA": "link"}


def _many(host: Host, count: int) -> None:
    """Pairs that have nothing to do with each other."""
    for number in range(count):
        for rev, values in (("A", (12, 30, 5)), ("B", (13, 30, 5))):
            name = f"item{number} {rev}.pdf"
            TEXTS[name] = spec(f"item{number}", values)
            host.add(name, TEXTS[name], auto_link=False,
                     identifiers={"doc_number": f"IT-{number}", "rev": rev})  # fmt: skip


def test_a_model_that_keeps_failing_is_given_up(host: Host, pauses: list[float]) -> None:
    _many(host, 5)
    total = len(host.registry.pending_links(NS))
    assert total >= 5
    report = run(host, Script({"*": BUSY}))
    assert report.local_calls == 9  # three pairs, three tries each
    assert report.counts["unsure:local-failed"] == total
    assert len(pauses) == 6
    denied = ModelError("big: no answer (AuthenticationError, HTTP 401)", setup=True)
    cloud = big({"*": denied})
    report = run(host, Script({"*": "UNSURE"}), cloud)
    assert len(cloud.asked) == 1  # no second document is sent with a wrong key
    assert report.counts["unsure:cloud-failed"] == 1
    assert report.counts["unsure:cloud-not-asked"] == total - 1


def test_an_answer_ends_a_row_of_failures(host: Host) -> None:
    _many(host, 5)
    total = len(host.registry.pending_links(NS))
    calls: list[int] = []

    def every_third(_question: str) -> str:
        calls.append(1)
        if len(calls) % 3:
            raise ValueError
        return "UNSURE"

    run(host, FunctionModel(every_third, name="small", egress=False))
    assert len(calls) == total >= 5


def test_the_budget_counts_every_request(host: Host, pauses: list[float]) -> None:
    _many(host, 4)
    total = len(host.registry.pending_links(NS))
    local = Script({"*": "UNSURE"})
    cloud = big({"*": "DIFFERENT"})
    report = run(host, local, cloud, max_calls_per_run=2)
    assert (len(cloud.asked), report.cloud_calls) == (2, 2)
    assert report.counts["unsure:cloud-not-asked"] == total - 2
    assert report.errors == ["the calls of the cloud model are used up"]
    report = run(host, local, big({"*": BUSY}), max_calls_per_run=2)
    assert report.cloud_calls == 2
    assert run(host, local, big(), max_calls_per_run=0).cloud_calls == 0
    assert len(pauses) == 1


def test_errors_of_a_hosts_model_say_nothing_about_the_text(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    report = run(host, Script({"*": ValueError(TEXTS[A])}))
    assert report.errors == ["small: no answer (ValueError)"]


def test_a_model_that_cannot_be_made_leaves_everything_unsure(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    settings = Settings(mode="record", local="openvino:/does/not/exist/gemma")
    report = decide_links(host.registry, settings=settings, text_of=lambda _, d: TEXTS[d])
    assert outcomes(report) == {"BA": "unsure:local-failed"}
    assert len(report.errors) == 1
    assert host.registry.link_decisions() == []


@pytest.mark.parametrize("text", [None, "  "])
def test_without_a_text_nothing_is_asked(host: Host, text: str | None) -> None:
    add(host, "A")
    add(host, "B")

    def text_of(_namespace: str, doc_id: str) -> str:
        if text is None:
            raise KeyError(doc_id)
        return text

    model, cloud = small(), big()
    report = run(host, model, cloud, text_of=text_of)
    assert outcomes(report) == {"BA": "skipped:no-text"}
    assert (model.asked, cloud.asked) == ([], [])
    assert report.errors == ([] if text else ["text_of failed (KeyError)"])
    # Without text the product codes cannot be compared, so a known answer does not link either.
    run(host, model)
    run_again = run(host, model, text_of=text_of)
    assert outcomes(run_again) == {"BA": "unsure:no-text"}
    assert outcomes(run(host, model)) == {"BA": "link"}
    assert len(model.asked) == 1


# -- people and other processes ---------------------------------------------------------------


def test_a_pair_reopened_by_a_person_is_not_closed_again(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    local = Script({"*": "DIFFERENT"})
    run(host, local)
    reg = host.registry
    (record,) = reg.link_decisions()
    reg.apply_decision(record.decision)
    reg.reopen_link(record.decision.link_id, actor="reviewer-1")
    assert outcomes(run(host, local)) == {"BA": "unsure:reopened"}
    assert outcomes(run(host, local, big({"*": "DIFFERENT"}))) == {"BA": "unsure:reopened"}
    assert outcomes(run(host, local, big({"*": "DIFFERENT"}))) == {"BA": "unsure:reopened"}
    assert len(local.asked) == 1
    other = Script({"*": "REVISION"}, "other")
    assert outcomes(run(host, other)) == {"BA": "link"}


def test_a_pair_decided_during_the_run_is_left_alone(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    link = pending(host, B, A)

    def slow(_question: str) -> str:
        host.registry.reject_link(link.link_id, actor="reviewer-1")  # meanwhile
        return "REVISION"

    report = run(host, FunctionModel(slow, name="small", egress=False))
    assert outcomes(report) == {"BA": "skipped:changed"}
    assert host.registry.link_decisions() == []


@pytest.mark.parametrize("gone", [A, B])
def test_a_document_purged_during_the_run(host: Host, gone: str) -> None:
    add(host, "A")
    add(host, "B")

    def slow(_question: str) -> str:
        host.registry.purge(NS, gone, [host.store])
        return "REVISION"

    report = run(host, FunctionModel(slow, name="small", egress=False))
    assert [pair.outcome for pair in report.pairs] == ["skipped"]


def test_no_model_is_asked_inside_a_transaction(host: Host) -> None:
    """Another process can write while a model thinks."""
    add(host, "A")
    add(host, "B")

    def slow(_question: str) -> str:
        with Registry.open(host.registry.root, clock=host.clock) as second:
            second.record_decision(
                LinkDecision(pending(host, B, A).link_id, Answer.UNSURE, "x", LinkBasis(1, 1))
            )
        return "REVISION"

    model = FunctionModel(slow, name="small", egress=False)
    assert outcomes(run(host, model)) == {"BA": "link"}


# -- settings of a run ------------------------------------------------------------------------


def test_a_run_needs_a_model_and_the_text(host: Host) -> None:
    reg = host.registry
    assert decide_links(reg, settings=Settings()).pairs == []
    with pytest.raises(SettingsError, match="no model to ask"):
        decide_links(reg, settings=Settings(mode="record"))
    with pytest.raises(SettingsError, match="no cloud model"):
        decide_links(reg, settings=Settings(mode="record", local=small()), cloud=True)
    with pytest.raises(SettingsError, match="text_of"):
        decide_links(reg, settings=Settings(mode="record", local=small()))
    names_only = Settings(
        mode="record", cloud=CloudSettings(enabled=True, model=big(), content="evidence")
    )
    add(host, "A")
    add(host, "B")
    assert outcomes(decide_links(reg, settings=names_only)) == {"BA": "link"}


def test_a_long_or_odd_model_name_fits(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    run(host, small(name="modèle " + "x" * 300), big({"*": "UNSURE"}))
    (record,) = host.registry.link_decisions()
    assert re.fullmatch(r"chain/2:mod-le-x+-[0-9a-f]{8}@p2", record.decision.decider)


def test_disclosure_is_unchanged_by_a_recorded_run(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    cited = [Citation(NS, A, 1, None, None, None, None, host.clock.now_ms())]
    before = host.registry.disclose(cited)
    run(host, small())
    assert host.registry.disclose(cited) == before


# -- the command line -------------------------------------------------------------------------


def test_report_names_what_would_happen(host: Host, capsys: pytest.CaptureFixture[str]) -> None:
    for rev in "ABC":
        add(host, rev)
    run(host, Script({(B, A): "DIFFERENT", (C, B): "REVISION"}), big({"*": "UNSURE"}))
    args = ["report", "--registry", str(host.registry.root), "--namespace", NS]
    assert cli.main([*args, "--pairs"]) == 0
    text = capsys.readouterr().out
    assert "3 pairs judged, 3 of them still pending" in text
    assert "1 would be linked as new revisions\n  - pump C.pdf  <-  pump B.pdf" in text
    assert "1 would be closed as different documents\n  - pump B.pdf  <-  pump A.pdf" in text
    assert "1 decisions for which text left this machine" in text
    assert cli.main([*args, "--json"]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert {row["verdict"] for row in rows} == {"revision", "different", "unsure"}
    link = pending(host, B, A)
    basis = link_basis(host.registry, link)
    assert basis is not None
    host.registry.reject_link(link.link_id)
    assert cli.main(args) == 0
    assert "3 pairs judged, 2 of them still pending" in capsys.readouterr().out


def test_report_says_when_answers_come_from_another_setup(
    host: Host, capsys: pytest.CaptureFixture[str]
) -> None:
    for rev in "ABC":
        add(host, rev)
    args = ["report", "--registry", str(host.registry.root)]
    run(host, Script({(C, A): "DIFFERENT"}), big({"*": "UNSURE"}))
    assert cli.main(args) == 0
    assert "earlier setup" not in capsys.readouterr().out  # local and cloud are one setup
    decide(host, local=small(), min_confidence=0.8)  # C against A is now pointless: not asked
    assert cli.main(args) == 0
    assert "1 of them were judged by an earlier setup" in capsys.readouterr().out


def test_report_survives_a_purge(host: Host, capsys: pytest.CaptureFixture[str]) -> None:
    for rev in "ABC":
        add(host, rev)
    run(host, small())
    host.registry.purge(NS, B, [host.store])
    args = ["report", "--registry", str(host.registry.root), "--pairs"]
    assert cli.main(args) == 0
    assert "0 of them still pending" in capsys.readouterr().out


def test_check_asks_each_slot_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "revcite.toml"
    table = '[decide]\nmode = "record"\nlocal = "openvino:/m/gemma"\n[decide.cloud]\n'
    config.write_text(table + 'model = "vertex:x"\nenabled = false\n', encoding="utf-8")
    models: dict[str, Model] = {"openvino:/m/gemma": small(), "vertex:x": big()}
    monkeypatch.setattr("revcite_judge.settings.build", lambda spec, _options: models[spec])
    assert cli.main(["check", "--config", str(config)]) == 0
    text = capsys.readouterr().out
    assert "local: small: REVISION (REVISION expected)" in text
    assert "stays on this machine" in text
    assert "cloud: off, no client made" in text
    assert models["vertex:x"].asked == []  # type: ignore[attr-defined]

    config.write_text(table + 'model = "vertex:x"\nenabled = true\n', encoding="utf-8")
    models["openvino:/m/gemma"] = Script({"*": "hm"})
    assert cli.main(["check", "--config", str(config)]) == 1
    text = capsys.readouterr().out
    assert "no readable answer" in text
    assert "LEAVES this machine" in text
    models["vertex:x"] = big({"*": ModelError("vertex:x: no answer (X)")})
    assert cli.main(["check", "--config", str(config)]) == 1
    assert "cloud: FAILED, vertex:x: no answer (X)" in capsys.readouterr().out
    config.write_text('[decide]\nmode = "auto"\n', encoding="utf-8")
    assert cli.main(["check", "--config", str(config)]) == 1
    assert "not available yet" in capsys.readouterr().out
    config.write_text("[decide]\n", encoding="utf-8")
    assert cli.main(["check", "--config", str(config)]) == 0
    assert "local: not set" in capsys.readouterr().out
