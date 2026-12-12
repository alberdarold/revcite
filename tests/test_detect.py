# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The detection rules of ADR 0007, one by one, on hand-made evidence (no registry)."""

from __future__ import annotations

from dataclasses import replace

from revcite.detect import NEVER, Candidate, DetectorConfig, decide

CONFIG = DetectorConfig(
    text_low=0.3,
    text_high=0.8,
    text_only_high=NEVER,
    vector_low=0.3,
    vector_high=0.8,
    identifier_text_floor=0.2,
    identifier_vector_floor=0.2,
    close_margin=0.1,
)


def candidate(name: str = "d", **fields: object) -> Candidate:
    base = Candidate(doc_key=f"key-{name}", namespace="ns", doc_id=name, seq=1, label="A")
    return replace(base, **fields)  # type: ignore[arg-type]


def strong(name: str = "d", **fields: object) -> Candidate:
    """Content evidence that meets the content rule."""
    values: dict[str, object] = {
        "new_in_old": 0.95,
        "old_in_new": 0.95,
        "coverage_new": 0.95,
        "coverage_old": 0.95,
        "vector_calibrated": True,
    }
    values.update(fields)
    return candidate(name, **values)


def test_nothing_close_is_a_new_document() -> None:
    weak = candidate(new_in_old=0.1, old_in_new=0.1)
    verdict = decide([weak], CONFIG, auto_link=True)
    assert (verdict.decision, verdict.pending, verdict.evidence) == ("new_document", (), ())


def test_content_rule_links_one_clear_candidate() -> None:
    verdict = decide([strong()], CONFIG, auto_link=True)
    assert (verdict.decision, verdict.rule) == ("new_revision", "content")
    assert verdict.layers == ("L3", "L4")
    assert verdict.evidence[0].level == "auto"


def test_a_file_name_alone_never_links() -> None:
    verdict = decide([candidate(same_name=True)], CONFIG, auto_link=True)
    assert verdict.decision == "unsure"
    assert verdict.reasons == ("name-only",)
    # ...and a similar name does not lower any threshold.
    middle = candidate(same_name=True, new_in_old=0.7, old_in_new=0.7, coverage_new=0.7,
                       coverage_old=0.7, vector_calibrated=True)  # fmt: skip
    assert decide([middle], CONFIG, auto_link=True).decision == "unsure"


def test_a_conflicting_identifier_forces_unsure() -> None:
    verdict = decide([strong(doc_number="conflict")], CONFIG, auto_link=True)
    assert verdict.decision == "unsure"
    assert "identifier-conflict" in verdict.reasons


def test_a_second_close_candidate_forces_unsure() -> None:
    verdict = decide(
        [strong("d"), strong("e", coverage_new=0.88, coverage_old=0.9)], CONFIG, auto_link=True
    )
    assert verdict.decision == "unsure"
    assert verdict.reasons == ("close-candidates",)
    assert [c.doc_id for c in verdict.pending] == ["d", "e"]
    # A distant second candidate does not block the link.
    far = decide(
        [strong("d"), strong("e", coverage_new=0.5, coverage_old=0.5)], CONFIG, auto_link=True
    )
    assert far.decision == "new_revision"


def test_identifier_rule_needs_a_content_floor() -> None:
    agree = candidate(doc_number="agree", revision="newer", new_in_old=0.25, old_in_new=0.3)
    verdict = decide([agree], CONFIG, auto_link=True)
    assert (verdict.decision, verdict.rule) == ("new_revision", "identifier")
    bare = candidate(doc_number="agree", new_in_old=0.05, old_in_new=0.05)
    verdict = decide([bare], CONFIG, auto_link=True)
    assert verdict.decision == "unsure"
    assert verdict.reasons == ("identifier-without-content",)


def test_identifier_rule_ignores_siblings_with_other_numbers() -> None:
    sibling = strong("sibling", doc_number="conflict")
    verdict = decide([candidate(doc_number="agree", new_in_old=0.9, old_in_new=0.9), sibling],
                     CONFIG, auto_link=True)  # fmt: skip
    assert (verdict.decision, verdict.best and verdict.best.doc_id) == ("new_revision", "d")
    # Two documents with the same number compete.
    twin = candidate("twin", doc_number="agree", new_in_old=0.5, old_in_new=0.5)
    verdict = decide([candidate(doc_number="agree", new_in_old=0.9, old_in_new=0.9), twin],
                     CONFIG, auto_link=True)  # fmt: skip
    assert verdict.reasons == ("close-candidates",)


def test_revision_code_conflicts() -> None:
    older = decide([candidate(doc_number="agree", revision="older", new_in_old=0.9,
                              old_in_new=0.9)], CONFIG, auto_link=True)  # fmt: skip
    assert older.decision == "unsure"
    assert "older-revision-code" in older.reasons
    same = decide([candidate(doc_number="agree", revision="same",
                             same_revision_other_content=True, new_in_old=0.9,
                             old_in_new=0.9)], CONFIG, auto_link=True)  # fmt: skip
    assert "same-revision-code" in same.reasons


def test_source_id_links_whatever_the_content() -> None:
    verdict = decide([candidate(source_id=True, doc_number="conflict")], CONFIG, auto_link=True)
    assert (verdict.decision, verdict.rule) == ("new_revision", "source_id")
    assert verdict.layers == ("L1", "L2")
    two = decide(
        [candidate("a", source_id=True), candidate("b", source_id=True)], CONFIG, auto_link=True
    )
    assert two.decision == "unsure"


def test_uncalibrated_vectors_only_flag() -> None:
    verdict = decide([strong(vector_calibrated=False)], CONFIG, auto_link=True)
    assert verdict.decision == "unsure"
    assert "vectors-uncalibrated" in verdict.reasons
    text_only = replace(CONFIG, text_only_high=0.9)
    alone = candidate(new_in_old=0.95, old_in_new=0.95)
    assert decide([alone], text_only, auto_link=True).rule == "content"
    assert decide([alone], CONFIG, auto_link=True).decision == "unsure"


def test_automatic_links_are_off_by_default() -> None:
    # M6's pre-registered benchmark killed automatic linking: a would-be link stays pending
    # unless the host asks for automatic links.
    verdict = decide([strong()], CONFIG)
    assert (verdict.decision, verdict.rule, verdict.reasons) == ("unsure", None, ("auto-link-off",))
    assert [c.doc_id for c in verdict.pending] == ["d"]


def test_switches_for_auto_links() -> None:
    assert decide([strong()], CONFIG, auto_link=False).reasons == ("auto-link-off",)
    assert decide([strong()], CONFIG, unordered={"key-d"}, auto_link=True).reasons == (
        "batch-order-unknown",
    )
    busy = decide([strong(busy=True)], CONFIG, auto_link=True)
    assert busy.decision == "unsure"
    assert "candidate-busy" in busy.reasons


def test_xmp_only_flags() -> None:
    verdict = decide([candidate(xmp=True)], CONFIG, auto_link=True)
    assert verdict.decision == "unsure"
    assert verdict.reasons == ("xmp-only",)
    assert verdict.layers == ("L2",)


def test_candidates_are_capped() -> None:
    many = [candidate(f"d{i}", same_name=True) for i in range(9)]
    verdict = decide(many, replace(CONFIG, max_candidates=3), auto_link=True)
    assert len(verdict.pending) == 3
    assert len(verdict.evidence) == 9


def test_a_short_file_is_not_absorbed_into_a_long_one() -> None:
    """Two-way coverage: every sampled chunk of a short excerpt matches the long document, but the
    excerpt covers only a fifth of it, so the vector score is the smaller of the two."""
    excerpt = strong(coverage_new=1.0, coverage_old=0.2, new_in_old=1.0, old_in_new=0.2)
    assert excerpt.vector_score == 0.2
    verdict = decide([excerpt], CONFIG, auto_link=True)
    assert verdict.decision != "new_revision"
    longer = strong(coverage_new=0.2, coverage_old=1.0, new_in_old=0.2, old_in_new=1.0)
    assert decide([longer], CONFIG, auto_link=True).decision != "new_revision"


def test_an_unknown_order_is_recorded_for_every_pair() -> None:
    """Also when no rule for an automatic link is met, or several candidates compete (M8, F6)."""
    middle = decide([candidate(same_name=True)], CONFIG, unordered={"key-d"})
    assert middle.reasons == ("name-only", "batch-order-unknown")
    assert middle.evidence[0].order == "unknown"
    rivals = decide([strong("a"), strong("b")], CONFIG, unordered={"key-b"}, auto_link=True)
    assert rivals.reasons == ("close-candidates", "batch-order-unknown")
    assert [(c.doc_id, c.order) for c in rivals.evidence] == [("a", "known"), ("b", "unknown")]
    known = decide([candidate(same_name=True)], CONFIG, unordered={"key-other"})
    assert (known.reasons, known.evidence[0].order) == (("name-only",), "known")
