# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Decisions about links made without a person (M8, ADR 0010)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from revcite import (
    Citation,
    DecisionRefused,
    HistoryConflict,
    Link,
    LinkOrigin,
    LinkState,
    ManualClock,
    Registry,
    ReplaceInProgress,
    StaleDecision,
    SwitchAborted,
    SwitchIncomplete,
    filters,
)
from revcite.adapters import MemoryAdapter
from revcite.clock import from_ms
from revcite.deciding import Answer, LinkBasis, LinkDecision, blockers, doubts, link_basis

from .conftest import DAY, SECOND, T0
from .test_links import CONFIG, NS, Host, _Crash, _crash_at, _edit, _no_hook, host, spec

__all__ = ["host"]

DECIDER = "chain/1:small-model@p2"
VALUES = {"A": (12, 30, 5), "B": (13, 30, 5), "C": (13, 31, 6), "D": (14, 31, 6)}


def add(host: Host, rev: str, *, code: str | None = "", name: str = "pump",
        number: str | None = "PMP-1", label: str | None = None) -> str:  # fmt: skip
    """Register one revision of a document under a file name of its own. ``code=None``: no code
    in the text."""
    doc_id = f"{name} {rev}.pdf"
    identifiers = {}
    if number is not None:
        identifiers["doc_number"] = number
    if code is not None:
        identifiers["rev"] = code or rev
    host.add(doc_id, spec(name, VALUES[rev]), label=label, auto_link=False,
             identifiers=identifiers)  # fmt: skip
    return doc_id


def pending(host: Host, newer: str, older: str) -> Link:
    (link,) = [
        link
        for link in host.registry.pending_links(NS)
        if (link.newer, link.older) == (newer, older)
    ]
    return link


def decide(host: Host, link: Link, verdict: Answer = Answer.REVISION, **changes: object
           ) -> LinkDecision:  # fmt: skip
    basis = changes.pop("basis", None) or link_basis(host.registry, link)
    assert isinstance(basis, LinkBasis)
    return LinkDecision(link.link_id, verdict, DECIDER, basis, **changes)  # type: ignore[arg-type]


def pair(host: Host) -> Link:
    add(host, "A")
    add(host, "B")
    (link,) = host.registry.pending_links(NS)
    return link


def state(host: Host) -> tuple[object, ...]:
    """Everything a refused decision must leave alone."""
    return (
        host.registry.head(),
        host.registry._store.list_links(),
        host.registry._store.all_revisions(),
        host.registry.link_decisions(),
        host.registry.pending_operations(),
        {key: dict(point) for key, point in host.store.points.items()},
    )


# -- applying -----------------------------------------------------------------------------------


def test_a_revision_answer_links_without_a_person(host: Host) -> None:
    link = pair(host)
    assert (blockers(host.registry, link), doubts(host.registry, link)) == ((), ())
    decision = decide(host, link, confidence=0.93, reason="same-scope", egress=True)
    done = host.registry.apply_decision(decision, [host.store], actor="nightly")
    assert (done.state, done.origin, done.decided_by, done.older_seq) == (
        LinkState.AUTO,
        LinkOrigin.MODEL,
        DECIDER,
        1,
    )
    assert host.current_docs() == {"pump B.pdf"}
    (record,) = host.registry.link_decisions(link.link_id)
    assert (record.decision, record.actor, record.applied) == (decision, "nightly", True)
    assert host.registry.link_labels() == []  # a model's answer is not a reviewer's label
    events = {e.type: e for e in host.registry.log()}
    assert events["link.decided"].body["egress"] is True
    assert events["link.auto"].actor == "nightly"
    assert events["link.auto"].body["decider"] == DECIDER
    assert "link.confirmed" not in events
    assert host.registry.verify_log().problems == ()
    # The older document's id now leads to the newer document, as after any link.
    assert host.registry.check(Citation(NS, "pump A.pdf", 1, None, None, None, None, T0)
                               ).current_doc_id == "pump B.pdf"  # fmt: skip


def test_a_different_answer_closes_the_pair_and_can_be_reopened(host: Host) -> None:
    link = pair(host)
    cited = [Citation(NS, "pump A.pdf", 1, None, None, None, None, T0)]
    assert host.registry.disclose(cited).flagged
    closed = host.registry.apply_decision(decide(host, link, Answer.DIFFERENT), actor="nightly")
    assert (closed.state, closed.origin, closed.decided_by, closed.reason) == (
        LinkState.REJECTED,
        LinkOrigin.MODEL,
        DECIDER,
        "different",
    )
    assert host.current_docs() == {"pump A.pdf", "pump B.pdf"}
    assert host.registry.link_labels() == []
    assert not host.registry.disclose(cited).flagged  # silent, which is why there is a way back
    assert host.registry.verify_log().problems == ()

    again = host.registry.reopen_link(link.link_id, actor="reviewer-1")
    assert again == link
    assert host.registry.disclose(cited).flagged
    (label,) = host.registry.link_labels()
    assert (label.decision, label.actor) == ("reopen", "reviewer-1")
    assert [record.applied for record in host.registry.link_decisions()] == [True]
    assert host.registry.verify_log().problems == ()
    with pytest.raises(ValueError, match="can be reopened"):
        host.registry.reopen_link(link.link_id)
    host.registry.confirm_link(link.link_id, [host.store], actor="reviewer-1")
    assert host.current_docs() == {"pump B.pdf"}


def test_only_a_deciders_different_can_be_reopened(host: Host) -> None:
    link = pair(host)
    host.registry.reject_link(link.link_id, actor="reviewer-1", reason="different")
    with pytest.raises(ValueError, match="can be reopened"):
        host.registry.reopen_link(link.link_id)
    with pytest.raises(ValueError, match="no link"):
        host.registry.reopen_link("nope")


def test_unsure_and_recorded_decisions_change_nothing(host: Host) -> None:
    link = pair(host)
    reg = host.registry
    assert reg.apply_decision(decide(host, link, Answer.UNSURE)) == link
    record = reg.record_decision(decide(host, link, reason="tried"), actor="nightly")
    assert not record.applied
    assert reg.link(link.link_id) == link
    assert host.current_docs() == {"pump A.pdf", "pump B.pdf"}
    assert [r.decision.verdict for r in reg.link_decisions(namespace=NS)] == [
        Answer.UNSURE,
        Answer.REVISION,
    ]
    assert reg.link_decisions(namespace="other") == []
    assert reg.link_decisions()[1] == record
    assert record.to_dict()["verdict"] == "revision"
    assert reg.link_labels() == []
    assert reg.verify_log().problems == ()
    with pytest.raises(ValueError, match="does not exist"):
        reg.record_decision(decide(host, link, basis=LinkBasis(1, 9)))
    with pytest.raises(ValueError, match="no link"):
        reg.record_decision(LinkDecision("nope", Answer.UNSURE, DECIDER, LinkBasis(1, 1)))


def test_a_decision_is_checked() -> None:
    basis = LinkBasis(1, 1)
    assert LinkDecision("l", "revision", "d", basis).verdict is Answer.REVISION  # type: ignore[arg-type]
    bad: list[dict[str, object]] = [
        {"verdict": "maybe"},
        {"link_id": ""},
        {"decider": ""},
        {"decider": "two words"},
        {"decider": "x" * 201},
        {"reason": "The title says Rev B"},
        {"confidence": 1.2},
        {"confidence": float("nan")},
        {"confidence": True},
    ]
    good = {"link_id": "l", "verdict": Answer.UNSURE, "decider": "d", "basis": basis}
    for change in bad:
        with pytest.raises(ValueError):  # noqa: PT011
            LinkDecision(**{**good, **change})  # type: ignore[arg-type]


# -- what no decider can override ---------------------------------------------------------------


def refused(host: Host, link: Link, *expected: str) -> None:
    """The pair is blocked, and an attempt to link it changes nothing at all."""
    assert blockers(host.registry, link) == expected
    before = state(host)
    with pytest.raises(DecisionRefused, match=expected[0]) as caught:
        host.registry.apply_decision(decide(host, link, confidence=1.0), [host.store])
    assert caught.value.blockers == expected
    assert state(host) == before


def test_a_late_older_revision_never_replaces_the_current_one(host: Host) -> None:
    add(host, "C")
    add(host, "B")
    refused(host, pending(host, "pump B.pdf", "pump C.pdf"), "older-code")


def test_a_late_older_revision_is_also_seen_by_its_label(host: Host) -> None:
    """No code in the text, but the host labelled both revisions."""
    add(host, "C", code=None, number=None, label="Rev. C")
    add(host, "B", code=None, number=None, label="Rev. B")
    refused(host, pending(host, "pump B.pdf", "pump C.pdf"), "older-code")


def test_an_older_label_counts_when_the_codes_cannot_be_compared(host: Host) -> None:
    add(host, "C", code="3", label="C")
    add(host, "B", code="B", label="B")
    link = pending(host, "pump B.pdf", "pump C.pdf")
    assert doubts(host.registry, link) == ("codes-not-comparable",)
    refused(host, link, "older-code")


def test_the_same_code_is_refused(host: Host) -> None:
    add(host, "A", code="A")
    add(host, "B", code="A")
    refused(host, pending(host, "pump B.pdf", "pump A.pdf"), "same-code")


def test_a_link_made_before_the_older_document_moved_on_is_refused(host: Host) -> None:
    """Rev B arrives while Rev A is in force: newer, says the stored evidence. Then Rev C is filed
    under the older document's own id. Linking Rev B now would hide Rev C."""
    link = pair(host)
    host.add("pump A.pdf", spec("pump", VALUES["C"]), auto_link=False,
             identifiers={"doc_number": "PMP-1", "rev": "C"})  # fmt: skip
    assert link.evidence is not None
    assert link.evidence["candidate"]["revision"] == "newer"  # type: ignore[index]
    refused(host, link, "older-code")


def test_without_codes_the_arrival_of_the_present_revisions_decides(host: Host) -> None:
    add(host, "A", code=None)
    add(host, "B", code=None)
    (link,) = host.registry.pending_links(NS)
    assert blockers(host.registry, link) == ()
    host.add("pump A.pdf", spec("pump", VALUES["C"]), auto_link=False)
    refused(host, link, "order-unknown")


@pytest.mark.parametrize("code", [None, "B"])
def test_an_unknown_batch_order_is_refused_unless_the_code_is_newer(
    host: Host, code: str | None
) -> None:
    link = pair(host) if code else None
    if link is None:
        add(host, "A", code=None)
        add(host, "B", code=None)
        (link,) = host.registry.pending_links(NS)
    _edit_order(host)
    link = host.registry.link(link.link_id)
    if code is None:
        refused(host, link, "order-unknown")
    else:
        assert blockers(host.registry, link) == ()
        host.registry.apply_decision(decide(host, link), [host.store])
        assert host.current_docs() == {"pump B.pdf"}


def _edit_order(host: Host) -> None:
    _edit(host, "UPDATE links SET evidence = replace(evidence, '\"known\"', '\"unknown\"')")


def test_a_link_from_before_the_order_was_recorded_counts_as_unknown(host: Host) -> None:
    add(host, "A", code=None)
    add(host, "B", code=None)
    _edit(host, "UPDATE links SET evidence = replace(evidence, '\"order\"', '\"old\"')")
    (link,) = host.registry.pending_links(NS)
    refused(host, link, "order-unknown")


@pytest.mark.parametrize("gone", ["pump A.pdf", "pump B.pdf"])
def test_a_document_no_longer_in_force_is_refused(host: Host, gone: str) -> None:
    link = pair(host)
    decision = decide(host, link)
    host.registry.withdraw(NS, gone, [host.store])
    host.clock.advance(SECOND)
    assert blockers(host.registry, link) == ("not-in-force",)
    assert link_basis(host.registry, link) is None
    before = state(host)
    with pytest.raises(DecisionRefused, match="not-in-force"):
        host.registry.apply_decision(decision, [host.store])
    with pytest.raises(StaleDecision):
        host.registry.apply_decision(
            LinkDecision(link.link_id, Answer.DIFFERENT, DECIDER, decision.basis)
        )
    assert state(host) == before


def test_a_newer_document_about_to_be_withdrawn_is_refused(host: Host) -> None:
    """The withdrawal is recorded but takes effect a moment later. Linking now would leave no
    document in force at all."""
    link = pair(host)
    decision = decide(host, link)
    host.registry.withdraw(NS, "pump B.pdf", [host.store], wait=False)
    with pytest.raises(DecisionRefused, match="not-in-force"):
        host.registry.apply_decision(decision, [host.store])
    host.clock.advance(5 * SECOND)
    assert host.current_docs() == {"pump A.pdf"}


def test_an_older_document_with_a_scheduled_revision_is_left_alone(host: Host) -> None:
    link = pair(host)
    plan = host.plan("pump A.pdf", spec("pump", VALUES["D"]))
    host.ingest(plan, spec("pump", VALUES["D"]), valid_from=host.clock.now_ms() + DAY)
    before = state(host)
    with pytest.raises(HistoryConflict, match="scheduled"):
        host.registry.apply_decision(decide(host, link), [host.store])
    assert state(host) == before


@pytest.mark.parametrize("changed", ["pump A.pdf", "pump B.pdf"])
@pytest.mark.parametrize("verdict", [Answer.REVISION, Answer.DIFFERENT])
def test_a_document_changed_after_judging_makes_the_decision_stale(
    host: Host, changed: str, verdict: Answer
) -> None:
    link = pair(host)
    decision = decide(host, link, verdict)
    host.add(changed, spec("pump", VALUES["D"]), auto_link=False,
             identifiers={"doc_number": "PMP-1", "rev": "A" if changed == "pump A.pdf" else "D"}
             )  # fmt: skip
    before = state(host)
    with pytest.raises(StaleDecision):
        host.registry.apply_decision(decision, [host.store])
    assert state(host) == before


def test_a_decided_link_cannot_be_decided_again(host: Host) -> None:
    link = pair(host)
    decision = decide(host, link)
    host.registry.reject_link(link.link_id, actor="reviewer-1")
    before = state(host)
    for verdict in Answer:
        with pytest.raises(StaleDecision, match="no longer pending"):
            host.registry.apply_decision(
                LinkDecision(link.link_id, verdict, DECIDER, decision.basis), [host.store]
            )
    assert state(host) == before


def test_the_stores_must_be_given(host: Host) -> None:
    link = pair(host)
    before = state(host)
    with pytest.raises(ValueError, match="pass the stores"):
        host.registry.apply_decision(decide(host, link))
    assert state(host) == before


# -- doubts -------------------------------------------------------------------------------------


def test_doubts_name_what_a_stronger_decider_should_see(host: Host) -> None:
    add(host, "A", code="A")
    add(host, "B", code="2", number="PMP-9")
    (link,) = host.registry.pending_links(NS)
    assert doubts(host.registry, link) == ("number-conflict", "codes-not-comparable")
    assert blockers(host.registry, link) == ()


def test_two_documents_in_force_both_judged_a_revision_are_a_doubt(host: Host) -> None:
    add(host, "A")
    add(host, "B")
    add(host, "C")
    to_a, to_b = (
        pending(host, "pump C.pdf", "pump A.pdf"),
        pending(host, "pump C.pdf", "pump B.pdf"),
    )
    reg = host.registry
    reg.record_decision(decide(host, to_a))
    assert (doubts(reg, to_a), doubts(reg, to_b)) == ((), ("two-targets",))
    reg.record_decision(decide(host, to_b))
    assert doubts(reg, to_a) == ("two-targets",)
    reg.record_decision(decide(host, to_a, Answer.DIFFERENT))  # the latest decision counts
    assert doubts(reg, to_b) == ()
    # A decision about contents that have changed since says nothing about today's.
    reg.record_decision(decide(host, to_a))
    assert doubts(reg, to_b) == ("two-targets",)
    host.add("pump A.pdf", spec("pump", VALUES["A"], extra=" Reissued."), auto_link=False,
             identifiers={"doc_number": "PMP-1", "rev": "A"})  # fmt: skip
    assert doubts(reg, to_b) == ()
    # Once C continues B, A is a second target although nothing is pending between C and B.
    reg.apply_decision(decide(host, to_b), [host.store])
    assert doubts(reg, to_a) == ("two-targets",)


# -- chains -------------------------------------------------------------------------------------


def test_three_revisions_become_one_chain_with_nothing_left_pending(host: Host) -> None:
    for rev in "ABC":
        add(host, rev)
    reg = host.registry
    assert len(reg.pending_links(NS)) == 3
    to_a = pending(host, "pump C.pdf", "pump A.pdf")
    reg.apply_decision(decide(host, pending(host, "pump B.pdf", "pump A.pdf")), [host.store],
                       actor="nightly", wait=False)  # fmt: skip
    closed = reg.link(to_a.link_id)
    assert (closed.state, closed.reason, closed.origin) == (
        LinkState.REJECTED,
        "chain",
        LinkOrigin.MODEL,
    )
    reg.apply_decision(decide(host, pending(host, "pump C.pdf", "pump B.pdf")), [host.store],
                       wait=False)  # fmt: skip
    host.clock.advance(5 * SECOND)
    assert reg.pending_links(NS) == []
    assert host.current_docs() == {"pump C.pdf"}
    assert reg.verify_log().problems == ()
    with pytest.raises(ValueError, match="can be reopened"):
        reg.reopen_link(to_a.link_id)


@pytest.mark.parametrize(
    ("arrival", "in_force", "left"),
    [
        ("ABCD", "D", set()),
        # Rev B arrives late: it replaces nothing, and D might continue B or C, so both stay.
        ("ACBD", "BCD", {"BC", "DB", "DC"}),
    ],
)
def test_the_example_in_the_readme(host: Host, arrival: str, in_force: str, left: set[str]) -> None:
    """A night batch and a decider that always says "revision". The result must not depend on the
    order of the links of one file, which is random."""
    for rev in arrival:
        add(host, rev)
    reg = host.registry
    decisions = []
    for link in reg.pending_links(NS):
        basis = link_basis(reg, link)
        if basis is None or blockers(reg, link):
            continue
        decisions.append(LinkDecision(link.link_id, Answer.REVISION, DECIDER, basis))
        reg.record_decision(decisions[-1])
    for decision in decisions:
        link = reg.link(decision.link_id)
        if link.state == "pending" and not blockers(reg, link) and not doubts(reg, link):
            reg.apply_decision(decision, [host.store], wait=False)
    host.clock.advance(5 * SECOND)
    assert host.current_docs() == {f"pump {rev}.pdf" for rev in in_force}
    assert {f"{link.newer}{link.older}" for link in reg.pending_links(NS)} == {
        f"pump {pair[0]}.pdfpump {pair[1]}.pdf" for pair in left
    }
    assert reg.verify_log().problems == ()


def test_undoing_a_link_brings_the_links_it_closed_back(host: Host) -> None:
    for rev in "ABC":
        add(host, rev)
    reg = host.registry
    before = reg.pending_links(NS)
    to_b = pending(host, "pump B.pdf", "pump A.pdf")
    reg.apply_decision(decide(host, to_b), [host.store])
    host.clock.advance(SECOND)
    reg.undo_link(to_b.link_id, [host.store], actor="reviewer-1")
    host.clock.advance(SECOND)
    assert reg.pending_links(NS) == [link for link in before if link != to_b]
    assert [(label.decision, label.actor) for label in reg.link_labels()] == [
        ("undo", "reviewer-1")
    ]
    assert reg.verify_log().problems == ()


def test_undo_works_after_the_newer_document_moved_on(host: Host) -> None:
    """Both documents are in force again, the newer one with its latest revision."""
    link = pair(host)
    host.registry.apply_decision(decide(host, link), [host.store])
    host.clock.advance(SECOND)
    host.add("pump B.pdf", spec("pump", VALUES["C"]), auto_link=False,
             identifiers={"doc_number": "PMP-1", "rev": "C"})  # fmt: skip
    host.registry.undo_link(link.link_id, [host.store], actor="reviewer-1")
    host.clock.advance(SECOND)
    assert host.current_docs() == {"pump A.pdf", "pump B.pdf"}
    current = host.registry.resolve(NS, "pump B.pdf")
    assert current is not None
    assert current.seq == 2
    assert host.registry.verify_log().problems == ()


def test_a_person_confirming_a_link_closes_no_other_link(host: Host) -> None:
    """With no decider revcite behaves as before."""
    for rev in "ABC":
        add(host, rev)
    reg = host.registry
    reg.confirm_link(pending(host, "pump B.pdf", "pump A.pdf").link_id, [host.store])
    assert len(reg.pending_links(NS)) == 2


# -- undo, purge and verification -----------------------------------------------------------------


@settings(max_examples=10, deadline=None)
@given(st.integers(0, 3), st.integers(2, 400), st.booleans())
def test_apply_then_undo_equals_never_linked(which: int, hours: int, chained: bool) -> None:
    """The existing undo property, for links a decider made, at random times and with a third
    document that the link had closed a pending link to."""
    import tempfile

    with tempfile.TemporaryDirectory() as folder:
        one, two = ManualClock(T0), ManualClock(T0)
        with (
            Registry.open(Path(folder) / "a", clock=one, detector=CONFIG) as a_reg,
            Registry.open(Path(folder) / "b", clock=two, detector=CONFIG) as b_reg,
        ):
            linked, plain = Host(a_reg, one), Host(b_reg, two)
            for each in (linked, plain):
                for rev in "ABC" if chained else "AB":
                    add(each, rev)
            links = a_reg.pending_links(NS)
            link = links[which % len(links)]
            if chained and (link.newer, link.older) == ("pump C.pdf", "pump A.pdf"):
                assert doubts(a_reg, link) == ()
            a_reg.apply_decision(decide(linked, link), [linked.store])
            applied_at = one.now_ms()
            one.advance(hours * 3_600 * SECOND)
            a_reg.undo_link(link.link_id, [linked.store], actor="reviewer-1")
            one.advance(SECOND)
            two.set(one.now_ms())
            now = one.now_ms()
            assert linked.current_docs() == plain.current_docs()
            for t in (T0 + 1, applied_at, now - SECOND, now, now + 10 * DAY):
                assert linked.visible_texts(filters.visible(now, t)) == plain.visible_texts(
                    filters.visible(now, t)
                )
                assert linked.visible_texts(filters.in_force_now(max(t, now))) == (
                    plain.visible_texts(filters.in_force_now(max(t, now)))
                )
            assert {(x.newer, x.older) for x in a_reg.pending_links(NS)} == {
                (x.newer, x.older) for x in b_reg.pending_links(NS)
            } - {(link.newer, link.older)}
            assert a_reg.verify_log().problems == ()


@pytest.mark.parametrize("purged", ["pump A.pdf", "pump B.pdf"])
def test_purge_leaves_no_decision_behind(host: Host, purged: str) -> None:
    link = pair(host)
    reg = host.registry
    reg.record_decision(decide(host, link, Answer.UNSURE, reason="near-copy"))
    reg.apply_decision(decide(host, link), [host.store])
    host.clock.advance(SECOND)
    reg.purge(NS, purged, [host.store])
    assert reg.link_decisions() == []
    with sqlite3.connect(reg.root / "registry.sqlite") as conn:
        assert conn.execute("SELECT count(*) FROM link_decisions").fetchone() == (0,)
        dump = "\n".join(conn.iterdump())
    conn.close()
    assert purged not in dump
    assert reg.verify_log().problems == ()


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE link_decisions SET verdict = 'different'",
        "UPDATE link_decisions SET decider = 'someone-else'",
        "UPDATE link_decisions SET applied = 0",
        "UPDATE link_decisions SET egress = 1",
        "UPDATE link_decisions SET decision_id = 'x'",
        "DELETE FROM link_decisions",
        "UPDATE links SET decided_by = 'reviewer-1', origin = 'person'",
        "UPDATE links SET state = 'pending', older_seq = NULL",
        "UPDATE links SET state = 'confirmed'",
    ],
)
def test_a_decision_edited_by_hand_is_found(host: Host, sql: str) -> None:
    host.registry.apply_decision(decide(host, pair(host)), [host.store])
    assert host.registry.verify_log().ok
    _edit(host, sql)
    assert not host.registry.verify_log().ok


# -- disclosure -----------------------------------------------------------------------------------


def test_an_automatic_link_is_disclosed_apart(host: Host) -> None:
    link = pair(host)
    reg = host.registry
    cited = [
        Citation(NS, name, 1, None, None, None, None, T0) for name in ("pump A.pdf", "pump B.pdf")
    ]
    assert reg.disclose(cited).automatic == ()
    assert reg.disclose(cited).automatic_text() is None
    reg.apply_decision(decide(host, link), [host.store])
    found = reg.disclose(cited)
    assert (found.flagged, found.text()) == (False, None)
    (old, (to_new,)), (new, (to_old,)) = found.automatic
    assert (old.doc_id, to_new.other.doc_id, to_new.other_is_newer) == (
        "pump A.pdf",
        "pump B.pdf",
        True,
    )
    assert (new.doc_id, to_old.other.doc_id, to_old.other_is_newer) == (
        "pump B.pdf",
        "pump A.pdf",
        False,
    )
    assert to_new.decided_by == DECIDER
    assert found.automatic_text() == (
        "pump B.pdf (revision 1) was marked automatically as the newer version of "
        "pump A.pdf (revision 1)."
    )
    # Nothing to name once the other document is gone.
    host.clock.advance(SECOND)
    reg.withdraw(NS, "pump B.pdf", [host.store])
    assert [c.doc_id for c, _ in reg.disclose(cited).automatic] == ["pump B.pdf"]
    host.clock.advance(SECOND)
    reg.purge(NS, "pump A.pdf", [host.store])
    assert reg.disclose(cited).automatic == ()


# -- crashes, failures and concurrency -------------------------------------------------------------


def _recovered(host: Host, link: Link) -> None:
    """After recover(): the link is made, by the decider, and everything agrees."""
    done = host.registry.link(link.link_id)
    assert (done.state, done.origin, done.decided_by) == (
        LinkState.AUTO,
        LinkOrigin.MODEL,
        DECIDER,
    )
    (record,) = host.registry.link_decisions()
    assert (record.applied, record.actor) == (True, "nightly")
    (event,) = [e for e in host.registry.log() if e.type == "link.auto"]
    assert (event.actor, event.body["decider"]) == ("nightly", DECIDER)
    assert host.registry.link_labels() == []
    host.clock.advance(5 * SECOND)
    assert host.current_docs() == {"pump B.pdf"}
    assert host.registry.pending_operations() == []
    assert host.registry.verify_log().problems == ()


def _crash_in_append(host: Host, monkeypatch: pytest.MonkeyPatch, type_: str) -> None:
    """The process dies inside the transaction that writes this event."""
    real: Callable[..., object] = Registry._append

    def append(self: Registry, at: int, actor: str | None, kind: str, *rest: object) -> object:
        if kind == type_:
            raise _Crash(kind)
        return real(self, at, actor, kind, *rest)

    monkeypatch.setattr(Registry, "_append", append)


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("step", ["link:1:text", "link:applied"])
def test_a_crash_while_linking_keeps_the_decider(host: Host, step: str, late: bool) -> None:
    link = pair(host)
    _crash_at(host, step)
    with pytest.raises(_Crash):
        host.registry.apply_decision(decide(host, link), [host.store], actor="nightly")
    host.registry._hook = _no_hook
    assert host.registry.link(link.link_id).state == LinkState.PENDING
    assert host.registry.verify_log().problems == ()
    if late:
        host.clock.advance(DAY)
    assert host.registry.recover([host.store], actor="somebody-else").ok
    _recovered(host, link)
    head = host.registry.head()
    assert host.registry.recover([host.store]).operations == ()
    assert host.registry.head() == head


def test_a_crash_in_the_last_transaction_is_finished(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = pair(host)
    _crash_in_append(host, monkeypatch, "link.auto")
    with pytest.raises(_Crash):
        host.registry.apply_decision(decide(host, link), [host.store], actor="nightly")
    monkeypatch.undo()
    assert host.registry.verify_log().problems == ()
    assert host.registry.recover([host.store]).ok
    _recovered(host, link)


@pytest.mark.parametrize("event", ["link.decided", "rev.linked"])
def test_a_crash_in_the_first_transaction_leaves_nothing(
    host: Host, monkeypatch: pytest.MonkeyPatch, event: str
) -> None:
    link = pair(host)
    decision = decide(host, link)
    before = state(host)
    _crash_in_append(host, monkeypatch, event)
    with pytest.raises(_Crash):
        host.registry.apply_decision(decision, [host.store], actor="nightly")
    monkeypatch.undo()
    assert state(host) == before


class _Failing(MemoryAdapter):
    """A store that fails on chosen writes."""

    fail: tuple[int, ...] = ()
    writes = 0

    def set_fields(self, where: filters.Expr, fields: object) -> None:
        self.writes += 1
        if self.writes in self.fail:
            raise OSError("store down")
        super().set_fields(where, fields)  # type: ignore[arg-type]


def test_a_store_failure_leaves_the_pair_pending(host: Host) -> None:
    link = pair(host)
    broken = _Failing("text")
    broken.points, broken.fail = host.store.points, (1,)
    with pytest.raises(SwitchAborted):
        host.registry.apply_decision(decide(host, link), [broken], actor="nightly")
    assert host.registry.link(link.link_id) == link
    assert [record.applied for record in host.registry.link_decisions()] == [False]
    assert host.current_docs() == {"pump A.pdf", "pump B.pdf"}
    assert host.registry.verify_log().problems == ()
    # Nothing stands in the way of another attempt.
    host.registry.apply_decision(decide(host, link), [host.store], actor="nightly")
    assert [record.applied for record in host.registry.link_decisions()] == [False, True]


def test_an_undo_that_fails_too_is_finished_by_recover(host: Host) -> None:
    link = pair(host)
    broken = _Failing("text")
    broken.points, broken.fail = host.store.points, (1, 2)
    with pytest.raises(SwitchIncomplete):
        host.registry.apply_decision(decide(host, link), [broken], actor="nightly")
    report = host.registry.recover([host.store])
    assert [op for _, op in report.operations_undone] == ["link"]
    assert host.registry.link(link.link_id) == link
    assert host.current_docs() == {"pump A.pdf", "pump B.pdf"}
    assert host.registry.verify_log().problems == ()


def test_nobody_overrules_a_decision_on_its_way_to_the_stores(host: Host) -> None:
    """The link still says pending after a crash. Rejecting it, closing it or purging the newer
    document then would be overruled when recover() finishes the switch."""
    link = pair(host)
    reg = host.registry
    other = decide(host, link, Answer.DIFFERENT)
    _crash_at(host, "link:applied")
    with pytest.raises(_Crash):
        reg.apply_decision(decide(host, link), [host.store], actor="nightly")
    reg._hook = _no_hook
    before = state(host)
    attempts: list[Callable[[], object]] = [
        lambda: reg.reject_link(link.link_id, actor="reviewer-1"),
        lambda: reg.apply_decision(other),
        lambda: reg.record_decision(other),
        lambda: reg.confirm_link(link.link_id, [host.store]),
        lambda: reg.purge(NS, "pump B.pdf", [host.store]),
        lambda: reg.purge(NS, "pump A.pdf", [host.store]),
    ]
    for attempt in attempts:
        with pytest.raises(ReplaceInProgress, match="recover"):
            attempt()
    assert state(host) == before
    assert reg.recover([host.store]).ok
    _recovered(host, link)


def test_the_facts_are_checked_in_the_transaction_that_starts_the_switch(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another process files a new revision after this one read the link, before it writes."""
    link = pair(host)
    decision = decide(host, link)
    real = Registry._start_op
    with Registry.open(host.registry.root, clock=host.clock, detector=CONFIG) as second:
        other = Host(second, host.clock, host.store)
        other.probe = host.probe

        def start(self: Registry, *args: object, **kwargs: object) -> object:
            monkeypatch.undo()
            other.add("pump A.pdf", spec("pump", VALUES["D"]), auto_link=False)
            return real(self, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(Registry, "_start_op", start)
        with pytest.raises(StaleDecision):
            host.registry.apply_decision(decision, [host.store])
    assert host.current_docs() == {"pump A.pdf", "pump B.pdf"}
    assert host.registry.verify_log().problems == ()


def test_documents_without_a_store_link_too(registry: Registry, clock: ManualClock) -> None:
    for name, values in (("a.pdf", VALUES["A"]), ("b.pdf", VALUES["B"])):
        plan = registry.plan(NS, name, name.encode(), text=spec("pump", values), source_id="s1",
                             config=CONFIG)  # fmt: skip
        registry.register(plan, name.encode(), valid_from=from_ms(clock.now_ms()))
        clock.advance(SECOND)
    (link,) = registry.pending_links(NS)
    basis = link_basis(registry, link)
    assert basis is not None
    registry.apply_decision(LinkDecision(link.link_id, Answer.REVISION, "rule/1", basis))
    assert registry.resolve(NS, "a.pdf") is None
    assert registry.resolve(NS, "b.pdf") is not None
    assert registry.verify_log().problems == ()
