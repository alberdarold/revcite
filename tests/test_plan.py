# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""plan() decisions and revision numbering."""

from __future__ import annotations

import io
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from revcite import (
    ConfirmationRequired,
    Decision,
    DuplicateLabel,
    LinkState,
    ManualClock,
    Outcome,
    PlanMismatch,
    Registry,
    StalePlan,
)
from revcite.hashing import content_id

from .conftest import SECOND, T0

CONTENTS = [b"alpha", b"beta", b"gamma", b"delta"]
DOCS = ["a.pdf", "b.pdf", "c.pdf"]
SPEC = " ".join(
    f"clause {i} the fastener torque for joint {i} shall be {i % 17} newton metres"
    for i in range(60)
)
INVOICE = " ".join(f"invoice {i} payment due {i * 3} euros for customer {i}" for i in range(60))


def _reference_decision(model: dict[str, list[bytes]], doc: str, data: bytes) -> Decision:
    versions = model.get(doc, [])
    if versions and versions[-1] == data:
        return Decision.IDENTICAL
    elsewhere = any(data in other for name, other in model.items() if name != doc)
    if elsewhere or data in versions[:-1]:
        return Decision.DUPLICATE_OF
    return Decision.NEW_REVISION if versions else Decision.NEW_DOCUMENT


@settings(max_examples=80, deadline=None)
@given(
    st.lists(
        st.tuples(st.sampled_from(DOCS), st.integers(0, len(CONTENTS) - 1)),
        min_size=1,
        max_size=10,
    ),
    st.sampled_from(DOCS),
    st.integers(0, len(CONTENTS) - 1),
)
def test_decisions_and_numbering_match_a_reference_model(
    history: list[tuple[str, int]], probe_doc: str, probe_content: int
) -> None:
    clock = ManualClock(T0)
    model: dict[str, list[bytes]] = {}
    with tempfile.TemporaryDirectory() as folder, Registry.open(Path(folder), clock=clock) as reg:
        for doc, index in history:
            clock.advance(SECOND)
            data = CONTENTS[index]
            plan = reg.plan("ns", doc, data)
            assert plan.decision == _reference_decision(model, doc, data)
            revision = reg.register(plan, data, confirm=True)
            if plan.decision != Decision.IDENTICAL:
                model.setdefault(doc, []).append(data)
            # Revision numbers start at 1 and grow by one per registration of that document.
            assert revision.seq == len(model[doc])
            assert [rev.seq for rev in reg.revisions("ns", doc)] == list(
                range(1, len(model[doc]) + 1)
            )
            current = reg.resolve("ns", doc)
            assert current is not None
            assert current.rev_id == content_id(model[doc][-1])
        clock.advance(SECOND)
        probe = reg.plan("ns", probe_doc, CONTENTS[probe_content])
        assert probe.decision == _reference_decision(model, probe_doc, CONTENTS[probe_content])
        assert reg.verify_log().ok


def test_identical_is_a_no_op(registry: Registry, clock: ManualClock) -> None:
    first = registry.register(registry.plan("ns", "a.pdf", b"v1"), b"v1")
    events = len(registry.log())
    clock.advance(SECOND)
    plan = registry.plan("ns", "a.pdf", b"v1")
    assert plan.decision == Decision.IDENTICAL
    assert registry.register(plan, b"v1") == first
    assert len(registry.log()) == events


def test_duplicates_need_confirmation(registry: Registry) -> None:
    registry.register(registry.plan("ns", "a.pdf", b"same"), b"same")
    plan = registry.plan("ns", "copy.pdf", b"same")
    assert plan.decision == Decision.DUPLICATE_OF
    assert plan.needs_confirmation
    assert [(m.doc_id, m.seq) for m in plan.duplicates] == [("a.pdf", 1)]
    with pytest.raises(ConfirmationRequired):
        registry.register(plan, b"same")
    assert registry.register(plan, b"same", confirm=True).seq == 1


def test_a_revert_is_reported_as_a_duplicate(registry: Registry, clock: ManualClock) -> None:
    registry.register(registry.plan("ns", "a.pdf", b"v1"), b"v1")
    clock.advance(SECOND)
    registry.register(registry.plan("ns", "a.pdf", b"v2"), b"v2")
    clock.advance(SECOND)
    plan = registry.plan("ns", "a.pdf", b"v1")
    assert plan.decision == Decision.DUPLICATE_OF
    assert plan.current_seq == 2
    assert [(m.doc_id, m.seq) for m in plan.duplicates] == [("a.pdf", 1)]


def test_duplicate_search_stays_in_the_namespace_by_default(registry: Registry) -> None:
    registry.register(registry.plan("tenant-a", "x.pdf", b"shared"), b"shared")
    assert registry.plan("tenant-b", "y.pdf", b"shared").decision == Decision.NEW_DOCUMENT
    wide = registry.plan("tenant-b", "y.pdf", b"shared", scope="registry")
    assert wide.decision == Decision.DUPLICATE_OF
    with pytest.raises(ValueError, match="scope"):
        registry.plan("tenant-b", "y.pdf", b"shared", scope="everywhere")  # type: ignore[arg-type]


def test_a_renamed_file_with_nearly_the_same_text_continues_the_document(
    registry: Registry, clock: ManualClock
) -> None:
    registry.register(registry.plan("ns", "Spec-RevA.pdf", b"A", text=SPEC), b"A", label="A")
    clock.advance(SECOND)
    edited = SPEC.replace("joint 30 shall", "joint 30 must")
    # Text alone reaches the text-only threshold (0.94 by default). By default the link stays
    # pending; a host that asks for automatic links gets one.
    suggested = registry.plan("ns", "Spec-RevB.pdf", b"B", text=edited)
    assert suggested.decision == Decision.UNSURE
    assert [link.state for link in suggested.links] == [LinkState.PENDING]
    plan = registry.plan("ns", "Spec-RevB.pdf", b"B", text=edited, auto_link=True)
    assert plan.decision == Decision.NEW_REVISION
    assert plan.auto_link is not None
    assert (plan.auto_link.target.doc_id, plan.auto_link.rule) == ("Spec-RevA.pdf", "content")
    registry.register(plan, b"B")
    assert registry.resolve("ns", "Spec-RevA.pdf") is None
    assert registry.resolve("ns", "Spec-RevB.pdf") is not None


def test_a_renamed_file_with_a_heavier_edit_is_flagged_for_review(
    registry: Registry, clock: ManualClock
) -> None:
    registry.register(registry.plan("ns", "Spec-RevA.pdf", b"A", text=SPEC), b"A", label="A")
    clock.advance(SECOND)
    edited = SPEC.replace("shall be 1 ", "shall be 99 ").replace("shall be 2 ", "shall be 98 ")
    edited = edited.replace("shall be 3 ", "shall be 97 ").replace("clause 1", "item 1")
    plan = registry.plan("ns", "Spec-RevB.pdf", b"B", text=edited)
    # The text is close but below the text-only threshold: the file is unsure.
    assert plan.decision == Decision.UNSURE
    assert plan.outcome == Outcome.UNSURE
    assert [(m.doc_id, m.seq, m.label) for m in plan.candidates] == [("Spec-RevA.pdf", 1, "A")]
    assert plan.candidates[0].similarity is not None
    assert plan.candidates[0].similarity >= 0.5
    assert [link.state for link in plan.links] == [LinkState.PENDING]
    assert plan.evidence is not None
    assert plan.evidence.layers == ("L3", "name")
    assert "middle-band" in plan.evidence.reasons
    assert plan.warnings
    # Registered as its own document, with a pending link; both stay in force.
    registry.register(plan, b"B")
    assert [link.older for link in registry.pending_links("ns")] == ["Spec-RevA.pdf"]
    assert registry.resolve("ns", "Spec-RevA.pdf") is not None
    assert registry.resolve("ns", "Spec-RevB.pdf") is not None
    # Unrelated text: a plain new document.
    assert registry.plan("ns", "inv.pdf", b"C", text=INVOICE).decision == Decision.NEW_DOCUMENT
    # Planned under the right id instead, it is a new revision with its similarity.
    under_id = registry.plan("ns", "Spec-RevA.pdf", b"B2", text=edited + " x")
    assert under_id.decision == Decision.NEW_REVISION
    assert under_id.similarity_to_current is not None
    assert under_id.similarity_to_current >= 0.5
    assert not under_id.warnings


def test_the_same_text_in_other_bytes_is_a_duplicate(registry: Registry) -> None:
    registry.register(registry.plan("ns", "a.pdf", b"export-1", text=SPEC), b"export-1")
    plan = registry.plan("ns", "a-copy.pdf", b"export-2", text=SPEC.upper())
    assert plan.decision == Decision.DUPLICATE_OF
    assert plan.outcome == Outcome.DUPLICATE
    assert [(m.doc_id, m.similarity) for m in plan.duplicates] == [("a.pdf", 1.0)]
    without = registry.plan("ns", "a-copy.pdf", b"export-2", text=SPEC, detect=False)
    assert without.decision == Decision.NEW_DOCUMENT


def test_very_different_text_warns(registry: Registry, clock: ManualClock) -> None:
    registry.register(registry.plan("ns", "spec.pdf", b"A", text=SPEC), b"A")
    clock.advance(SECOND)
    plan = registry.plan("ns", "spec.pdf", b"B", text=INVOICE)
    assert plan.decision == Decision.NEW_REVISION
    assert any("very different" in warning for warning in plan.warnings)


def test_stale_plan_is_refused(registry: Registry, clock: ManualClock) -> None:
    first = registry.plan("ns", "a.pdf", b"v1")
    second = registry.plan("ns", "a.pdf", b"v1-other")
    registry.register(first, b"v1")
    clock.advance(SECOND)
    with pytest.raises(StalePlan):
        registry.register(second, b"v1-other")


def test_different_bytes_are_refused(registry: Registry) -> None:
    plan = registry.plan("ns", "a.pdf", b"planned")
    with pytest.raises(PlanMismatch):
        registry.register(plan, b"something else")
    assert registry.document("ns", "a.pdf") is None


def test_labels_are_unique_per_document(registry: Registry, clock: ManualClock) -> None:
    registry.register(registry.plan("ns", "a.pdf", b"v1"), b"v1", label="Rev.A")
    clock.advance(SECOND)
    with pytest.raises(DuplicateLabel):
        registry.register(registry.plan("ns", "a.pdf", b"v2"), b"v2", label="Rev.A")
    registry.register(registry.plan("ns", "b.pdf", b"v1b"), b"v1b", label="Rev.A")


def test_sources_can_be_paths_and_streams(registry: Registry, tmp_path: Path) -> None:
    path = tmp_path / "Spec.pdf"
    path.write_bytes(b"%PDF-1.7")
    plan = registry.plan("ns", "spec", path)
    assert plan.mime == "application/pdf"
    assert plan.size == 8
    revision = registry.register(plan, io.BytesIO(b"%PDF-1.7"))
    assert registry.blobs.read(revision.rev_id or "") == b"%PDF-1.7"
    assert registry.plan("ns", "other", io.BytesIO(b"x")).mime is None
    assert registry.plan("ns", "other", b"x", mime="text/plain").mime == "text/plain"


def test_plan_to_dict_hides_internals(registry: Registry) -> None:
    data = registry.plan("ns", "a.pdf", b"v1", text=SPEC).to_dict()
    assert data["decision"] == "new_document"
    assert "signature" not in data
    assert "doc_key" not in data
