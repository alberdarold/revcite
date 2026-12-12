# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Revision detection in the registry (ADR 0007): links, the review queue, undo and purge."""

from __future__ import annotations

import hashlib
import json
import random
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from revcite import (
    Citation,
    Decision,
    DetectorConfig,
    LinkState,
    Locator,
    ManualClock,
    MemoryProbe,
    Outcome,
    Plan,
    Registry,
    StalePlan,
    SwitchAborted,
    filters,
)
from revcite.adapters import MemoryAdapter
from revcite.clock import from_ms
from revcite.detect import NEVER
from revcite.hashing import content_id
from revcite.units import DOC

from .conftest import DAY, SECOND, T0

NS = "specs"
MODEL = "test-model"
CONFIG = DetectorConfig(
    text_low=0.3,
    text_high=0.8,
    text_only_high=NEVER,
    vector_low=0.3,
    vector_high=0.8,
    identifier_text_floor=0.2,
    identifier_vector_floor=0.2,
    cutoff=0.9,
    embedding_model=MODEL,
)
WORDS = re.compile(r"[a-z0-9]+")


_COMMON = frozenset(
    [
        "the",
        "of",
        "a",
        "an",
        "and",
        "to",
        "for",
        "in",
        "shall",
        "be",
        "is",
        "are",
        "before",
        "after",
        "against",
        "step",
        "procedure",
        "drawing",
        "checked",
        "requirement",
        "torque",
        "newton",
        "metres",
        "records",
        "test",
        "kept",
        "years",
    ]
)


def embed(text: str, dims: int = 256) -> list[float]:
    """A test embedding: hashed bag of the less common words."""
    vector = [0.0] * dims
    for word in WORDS.findall(text.lower()):
        if word in _COMMON:
            continue
        digest = hashlib.blake2b(word.encode(), digest_size=4).digest()
        vector[int.from_bytes(digest, "big") % dims] += 1.0
    return vector


_VOCABULARY = [
    "housing",
    "flange",
    "seal",
    "gasket",
    "coating",
    "weld",
    "primer",
    "bearing",
    "shaft",
    "impeller",
    "casing",
    "nozzle",
    "filter",
    "sensor",
    "relay",
    "cable",
    "panel",
    "beam",
    "plate",
    "rivet",
    "spring",
    "lever",
    "gear",
    "clutch",
    "brake",
    "piston",
    "cylinder",
    "valve",
    "seat",
    "stem",
    "bonnet",
    "diaphragm",
    "manifold",
    "bracket",
    "hinge",
    "latch",
    "frame",
    "cover",
    "guard",
    "pulley",
    "belt",
]


def spec(name: str, values: tuple[int, ...] = (12, 30, 5), extra: str = "") -> str:
    """A specification of about 300 words. Each ``name`` draws its own words and numbers, so
    different names give different documents; other ``values`` give a small revision."""
    rng = random.Random(name)
    parts = rng.sample(_VOCABULARY, 18)
    clauses = [
        f"The {parts[i]} of the {name} shall be checked against drawing {rng.randint(100, 999)} "
        f"before step {rng.randint(1, 99)} of the {parts[i + 9]} procedure."
        for i in range(9)
    ]
    clauses += [
        f"Requirement {i}: the {parts[i]} torque of the {name} shall be {value} newton metres."
        for i, value in enumerate(values)
    ]
    clauses += [
        f"Records of the {parts[17 - n]} test shall be kept for {rng.randint(2, 30)} years."
        for n in range(6)
    ]
    return " ".join(clauses) + extra


@dataclass
class Host:
    """A registry, an in-memory store and a probe over it, used like a host would."""

    registry: Registry
    clock: ManualClock
    store: MemoryAdapter = field(default_factory=lambda: MemoryAdapter("text"))
    probe: MemoryProbe = field(init=False)

    def __post_init__(self) -> None:
        self.probe = MemoryProbe(self.store.points, name="text", model=MODEL)

    def plan(self, doc_id: str, text: str, data: bytes | None = None, **kwargs: object) -> Plan:
        """Plan as a host that asked for automatic links, unless ``auto_link`` says otherwise.

        Most tests here exercise links; the library's default (off) has its own test.
        """
        chunks = _chunks(text)
        kwargs.setdefault("auto_link", True)
        return self.registry.plan(
            NS,
            doc_id,
            data if data is not None else text.encode(),
            text=text,
            vectors=[embed(chunk) for chunk in chunks],
            probe=self.probe,
            config=CONFIG,
            **kwargs,  # type: ignore[arg-type]
        )

    def ingest(self, plan: Plan, text: str, data: bytes | None = None, label: str | None = None,
               valid_from: int | None = None) -> None:  # fmt: skip
        txn = self.registry.begin(
            plan,
            data if data is not None else text.encode(),
            [self.store],
            label=label,
            confirm=plan.needs_confirmation,
            valid_from=None if valid_from is None else from_ms(valid_from),
        )
        for index, chunk in enumerate(_chunks(text)):
            payload = txn.unit_payload(Locator(chunk=index), unit_hash=content_id(chunk.encode()))
            self.store.write(payload.unit_id, {"text": chunk, **payload.fields})
            self.probe.add(payload.unit_id, embed(chunk))
        txn.commit()
        self.clock.advance(SECOND)

    def add(self, doc_id: str, text: str, label: str | None = None, **kwargs: object) -> Plan:
        plan = self.plan(doc_id, text, None, **kwargs)
        self.ingest(plan, text, label=label)
        return plan

    def store_key(self, doc_id: str) -> str:
        document = self.registry.document(NS, doc_id)
        assert document is not None
        return document.doc_key

    def visible_texts(self, where: filters.Expr) -> set[str]:
        return {str(point["text"]) for point in self.store.scan(where, ["text"])}

    def current_docs(self) -> set[str]:
        now = self.registry.now()
        keys = {str(p[DOC]) for p in self.store.scan(filters.visible(now, now), [DOC])}
        return {
            doc.doc_id or "" for doc in self.registry._store.all_documents() if doc.doc_key in keys
        }


def _chunks(text: str, size: int = 40) -> list[str]:
    words = text.split()
    return [" ".join(words[i : i + size]) for i in range(0, len(words), size)]


@pytest.fixture
def host(tmp_path: Path, clock: ManualClock) -> Iterator[Host]:
    with Registry.open(tmp_path / "registry", clock=clock, detector=CONFIG) as reg:
        yield Host(reg, clock)


def _no_hook(step: str) -> None:
    del step


# -- automatic links --------------------------------------------------------------------------


def test_a_source_id_links_a_renamed_file(host: Host) -> None:
    host.add("pump.pdf", spec("pump"), label="A", source_id="drive:1")
    plan = host.plan("pump (renamed).pdf", spec("pump", (14, 30, 5)), source_id="drive:1")
    assert (plan.decision, plan.outcome) == (Decision.NEW_REVISION, Outcome.NEW_REVISION)
    assert plan.auto_link is not None
    assert (plan.auto_link.target.doc_id, plan.auto_link.rule) == ("pump.pdf", "source_id")
    assert plan.evidence is not None
    assert plan.evidence.layers[0] == "L1"
    assert "continues specs/pump.pdf" in plan.warnings[0]
    host.ingest(plan, spec("pump", (14, 30, 5)), label="B")
    assert host.current_docs() == {"pump (renamed).pdf"}
    assert host.registry.resolve(NS, "pump.pdf") is None
    (link,) = host.registry.links(NS, "pump.pdf")
    assert (link.state, link.newer, link.older, link.older_seq) == (
        LinkState.AUTO,
        "pump (renamed).pdf",
        "pump.pdf",
        1,
    )
    # A citation of the old document reports the revision in force in the new one.
    old = Citation(NS, "pump.pdf", 1, None, "A", None, None, T0)
    check = host.registry.check(old)
    assert (check.status.value, check.current_doc_id, check.current_label) == (
        "superseded",
        "pump (renamed).pdf",
        "B",
    )
    assert host.registry.verify_log().ok


def test_the_identifier_rule_needs_some_shared_content(host: Host) -> None:
    host.add("a.pdf", spec("valve"), identifiers={"doc_number": "VLV-SPC-0001", "rev": "A"})
    edited = spec("valve", (40, 41, 42)) + " A new clause about the coating thickness."
    plan = host.plan("Valve spec issue B.pdf", edited, identifiers={"doc_number": "vlv spc 0001",
                                                                    "rev": "B"})  # fmt: skip
    assert plan.auto_link is not None
    assert plan.auto_link.rule == "identifier"
    # The same number on unrelated content is only flagged.
    invoice = " ".join(f"invoice {i} payment due {i * 3} euros for customer {i}" for i in range(40))
    other = host.plan("x.pdf", invoice, identifiers={"doc_number": "VLV-SPC-0001"})
    assert other.decision == Decision.UNSURE
    assert other.evidence is not None
    assert "identifier-without-content" in other.evidence.reasons


def test_the_content_rule_needs_vectors_calibrated_for_the_model(host: Host) -> None:
    host.add("motor.pdf", spec("motor"))
    edited = spec("motor", (12, 31, 5))
    plan = host.plan("Motor rev B.pdf", edited)
    assert plan.auto_link is not None
    assert plan.auto_link.rule == "content"
    stranger = MemoryProbe(host.store.points, name="text", model="another-model")
    stranger._vectors = host.probe._vectors
    unsure = host.registry.plan(
        NS, "Motor rev B.pdf", edited.encode(), text=edited,
        vectors=[embed(c) for c in _chunks(edited)], probe=stranger, config=CONFIG,
    )  # fmt: skip
    assert unsure.decision == Decision.UNSURE
    assert unsure.evidence is not None
    assert "vectors-uncalibrated" in unsure.evidence.reasons


def test_automatic_links_are_off_by_default(host: Host) -> None:
    # M6's pre-registered benchmark killed automatic linking (2 false links in 212), so a file
    # that meets a rule gets a pending link unless the host passes auto_link=True.
    host.add("motor.pdf", spec("motor"))
    edited = spec("motor", (12, 31, 5))
    plan = host.registry.plan(
        NS, "Motor rev B.pdf", edited.encode(), text=edited,
        vectors=[embed(c) for c in _chunks(edited)], probe=host.probe, config=CONFIG,
    )  # fmt: skip
    assert (plan.decision, plan.auto_link) == (Decision.UNSURE, None)
    assert plan.evidence is not None
    assert plan.evidence.reasons == ("auto-link-off",)
    assert [(link.target.doc_id, link.state) for link in plan.links] == [
        ("motor.pdf", LinkState.PENDING)
    ]
    # Registered, both documents stay in force; the pending link waits for nobody.
    host.ingest(plan, edited)
    assert host.current_docs() == {"motor.pdf", "Motor rev B.pdf"}
    assert [link.older for link in host.registry.pending_links(NS)] == ["motor.pdf"]


def test_auto_link_off_and_known_ids(host: Host) -> None:
    host.add("motor.pdf", spec("motor"))
    edited = spec("motor", (12, 31, 5))
    suggest = host.plan("Motor rev B.pdf", edited, auto_link=False)
    assert suggest.decision == Decision.UNSURE
    assert suggest.evidence is not None
    assert suggest.evidence.reasons == ("auto-link-off",)
    # A known id never goes through detection.
    same = host.plan("motor.pdf", edited)
    assert (same.decision, same.links) == (Decision.NEW_REVISION, ())
    assert same.evidence is not None
    assert same.evidence.layers == ("doc_id",)
    with pytest.raises(ValueError, match="together"):
        host.registry.plan(NS, "x.pdf", b"x", vectors=[[1.0]])


def test_a_file_under_the_old_id_goes_to_the_newest_document(host: Host) -> None:
    host.add("pump.pdf", spec("pump"), source_id="drive:1")
    host.add("pump v2.pdf", spec("pump", (13, 30, 5)), source_id="drive:1")
    plan = host.plan("pump.pdf", spec("pump", (13, 33, 5)))
    assert (plan.requested_doc_id, plan.doc_id, plan.decision) == (
        "pump.pdf",
        "pump v2.pdf",
        Decision.NEW_REVISION,
    )
    host.ingest(plan, spec("pump", (13, 33, 5)))
    assert [rev.seq for rev in host.registry.revisions(NS, "pump v2.pdf")] == [1, 2]
    assert host.current_docs() == {"pump v2.pdf"}


def test_the_evidence_in_the_log_is_content_free(host: Host) -> None:
    host.add("pump.pdf", spec("pump"), identifiers={"doc_number": "PMP-1"}, source_id="s1")
    host.add("pump b.pdf", spec("pump", (1, 2, 3)), identifiers={"doc_number": "PMP-1"})
    bodies = [json.dumps(event.body) for event in host.registry.log()]
    assert not any("pump.pdf" in body or "PMP-1" in body or "s1" in body for body in bodies)
    begin = [e for e in host.registry.log() if e.type == "rev.begin"][-1]
    assert begin.body["evidence"]["outcome"] == "new_revision"  # type: ignore[index]
    created = [e for e in host.registry.log() if e.type == "link.created"]
    assert len(created) == 1
    assert created[0].body["state"] == "auto"


def test_a_stale_link_target_is_refused(host: Host) -> None:
    host.add("pump.pdf", spec("pump"), source_id="s1")
    plan = host.plan("pump b.pdf", spec("pump", (1, 2, 3)), source_id="s1")
    host.add("pump.pdf", spec("pump", (5, 5, 5)))
    with pytest.raises(StalePlan, match="links to changed"):
        host.ingest(plan, spec("pump", (1, 2, 3)))


# -- unsure files, disclosure and the queue -----------------------------------------------------


def _unsure_pair(host: Host) -> tuple[Plan, str]:
    host.add("pump.pdf", spec("pump"), label="Rev.B")
    half = " ".join(spec("pump").split()[:150])
    other = " ".join(f"the gearbox {i} oil shall be changed after {i * 7} hours" for i in range(18))
    text = f"{half} {other}"
    plan = host.plan("pump-housing.pdf", text)
    assert plan.decision == Decision.UNSURE, plan.evidence
    host.ingest(plan, text)
    return plan, text


def test_an_unsure_file_stays_in_force_next_to_its_candidate(host: Host) -> None:
    _unsure_pair(host)
    assert host.current_docs() == {"pump.pdf", "pump-housing.pdf"}
    (pending,) = host.registry.pending_links(NS)
    assert (pending.newer, pending.older, pending.state) == (
        "pump-housing.pdf",
        "pump.pdf",
        LinkState.PENDING,
    )
    assert pending.evidence is not None
    candidate = pending.evidence["candidate"]
    assert isinstance(candidate, dict)
    assert candidate["doc_id"] == "pump.pdf"


def test_a_pending_pair_is_cited_with_both_versions(host: Host) -> None:
    _unsure_pair(host)
    now = host.registry.now()
    hits = list(
        host.store.scan(
            filters.visible(now, now), list(host.store.points[next(iter(host.store.points))])
        )
    )
    citations = [host.registry.pin(hit, point_id=str(hit["_id"])) for hit in hits]
    disclosure = host.registry.disclose(citations)
    assert disclosure.flagged
    text = disclosure.text()
    assert text is not None
    assert text.count("This answer may involve two versions") == 1
    assert "pump.pdf (Rev.B)" in text
    assert "pump-housing.pdf (revision 1)" in text
    marked = {mark.citation.doc_id: mark.pairs[0].other.doc_id for mark in disclosure.marks}
    assert marked == {"pump.pdf": "pump-housing.pdf", "pump-housing.pdf": "pump.pdf"}
    lone = Citation(NS, "nothing.pdf", 1, None, None, None, None, T0)
    assert not host.registry.disclose([lone]).flagged


def test_confirming_a_pending_link_ends_the_older_document(host: Host) -> None:
    _unsure_pair(host)
    (pending,) = host.registry.pending_links(NS)
    confirmed = host.registry.confirm_link(pending.link_id, [host.store], actor="reviewer-7")
    assert (confirmed.state, confirmed.decided_by, confirmed.older_seq) == (
        LinkState.CONFIRMED,
        "reviewer-7",
        1,
    )
    assert host.current_docs() == {"pump-housing.pdf"}
    assert host.registry.pending_links() == []
    assert not host.registry.disclose(
        [Citation(NS, "pump.pdf", 1, None, None, None, None, T0)]
    ).flagged
    (label,) = host.registry.link_labels()
    assert (label.decision, label.features["created_state"]) == ("confirm", "pending")
    with pytest.raises(ValueError, match="pending"):
        host.registry.confirm_link(pending.link_id, [host.store])
    assert host.registry.verify_log().ok


def test_rejecting_a_pending_link_keeps_both(host: Host) -> None:
    _unsure_pair(host)
    (pending,) = host.registry.pending_links(NS)
    rejected = host.registry.reject_link(pending.link_id, actor="reviewer-7", reason="other-part")
    assert (rejected.state, rejected.reason) == (LinkState.REJECTED, "other-part")
    assert host.current_docs() == {"pump.pdf", "pump-housing.pdf"}
    with pytest.raises(ValueError, match="short code"):
        host.registry.reject_link(pending.link_id, reason="free text, not a code")
    with pytest.raises(ValueError, match="only a pending"):
        host.registry.reject_link(pending.link_id)
    csv_text = host.registry.export_link_labels()
    header = csv_text.splitlines()[0].split(",")
    assert header[:6] == ["link_id", "namespace", "decision", "decided_at", "actor", "detector"]
    assert "text_score" in header
    assert "vector_score" in header
    rows = json.loads(host.registry.export_link_labels("json"))
    assert rows[0]["decision"] == "reject"
    with pytest.raises(ValueError, match="format"):
        host.registry.export_link_labels("xml")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="no link"):
        host.registry.link("missing")


# -- undo -------------------------------------------------------------------------------------


def _linked(host: Host) -> str:
    host.add("pump.pdf", spec("pump"), label="A", source_id="drive:1")
    host.add("pump new.pdf", spec("pump", (14, 30, 5)), label="B", source_id="drive:1")
    (link,) = host.registry.links(NS, "pump.pdf")
    return link.link_id


def test_undo_restores_the_state_of_a_registry_that_never_linked(
    tmp_path: Path, clock: ManualClock
) -> None:
    """Deliberate-breakage target: undo restores the previous visible state."""
    second_clock = ManualClock(T0)
    with (
        Registry.open(tmp_path / "a", clock=clock, detector=CONFIG) as a_reg,
        Registry.open(tmp_path / "b", clock=second_clock, detector=CONFIG) as b_reg,
    ):
        linked, plain = Host(a_reg, clock), Host(b_reg, second_clock)
        link_id = _linked(linked)
        plain.add("pump.pdf", spec("pump"), label="A", source_id="drive:1")
        plan = plain.plan("pump new.pdf", spec("pump", (14, 30, 5)), detect=False)
        plain.ingest(plan, spec("pump", (14, 30, 5)), label="B")
        linked_at = linked.registry.link(link_id).created_at
        clock.advance(DAY)
        second_clock.advance(DAY)
        undone = linked.registry.undo_link(link_id, [linked.store], actor="reviewer-2")
        assert (undone.state, undone.reason) == (LinkState.REJECTED, "undone")
        clock.advance(SECOND)
        second_clock.set(clock.now_ms())
        assert linked.current_docs() == plain.current_docs() == {"pump.pdf", "pump new.pdf"}
        now = clock.now_ms()
        for t in (T0 + 1, linked_at + 5 * SECOND, now - SECOND, now, now + 10 * DAY):
            assert linked.visible_texts(filters.visible(now, t)) == plain.visible_texts(
                filters.visible(now, t)
            ), t
        # As of recorded time, the link window still shows what revcite answered then.
        during = linked_at + 5 * SECOND
        assert linked.visible_texts(filters.visible(during, during)) == linked.visible_texts(
            filters.all_of(
                filters.visible(now, now), filters.document(linked.store_key("pump new.pdf"))
            )
        )
        (label,) = linked.registry.link_labels()
        assert (label.decision, label.features["state_before"]) == ("undo", "auto")
        assert linked.registry.verify_log().ok


def test_undo_needs_an_active_link(host: Host) -> None:
    link_id = _linked(host)
    host.registry.undo_link(link_id, [host.store])
    with pytest.raises(ValueError, match="only an automatic or confirmed"):
        host.registry.undo_link(link_id, [host.store])


def test_purge_after_link_and_undo_leaves_no_trace(host: Host) -> None:
    """Deliberate-breakage target: purge after link and undo leaves no trace."""
    host.add("pump.pdf", spec("pump"), label="A", source_id="drive:1",
             identifiers={"doc_number": "PMP-SPC-0042", "rev": "A"})  # fmt: skip
    host.add("pump new.pdf", spec("pump", (14, 30, 5)), label="B", source_id="drive:1",
             identifiers={"doc_number": "PMP-SPC-0042", "rev": "B"})  # fmt: skip
    (link,) = host.registry.links(NS, "pump.pdf")
    host.registry.undo_link(link.link_id, [host.store])
    report = host.registry.purge(NS, "pump new.pdf", [host.store])
    assert report.links == (link.link_id,)
    assert report.still_superseded == ()
    host.registry.purge(NS, "pump.pdf", [host.store])
    assert host.store.points == {}
    dump = "\n".join(sqlite3.connect(host.registry.root / "registry.sqlite").iterdump())
    for secret in ("pump.pdf", "pump new.pdf", "PMP-SPC-0042", "drive:1", "'A'", '"A"'):
        assert secret not in dump, secret
    assert host.registry.link_labels() == []
    stored = host.registry.link(link.link_id)
    assert (stored.newer, stored.older, stored.evidence) == (None, None, None)
    assert host.registry.verify_log().ok


def test_purging_the_newer_document_reports_what_stays_ended(host: Host) -> None:
    link_id = _linked(host)
    report = host.registry.purge(NS, "pump new.pdf", [host.store])
    assert report.still_superseded == ((NS, "pump.pdf"),)
    assert host.current_docs() == set()
    host.registry.undo_link(link_id, [host.store])
    host.clock.advance(SECOND)
    assert host.current_docs() == {"pump.pdf"}


# -- failures ---------------------------------------------------------------------------------


def test_an_aborted_new_document_voids_its_links(host: Host) -> None:
    host.add("pump.pdf", spec("pump"), source_id="s1")
    plan = host.plan("pump b.pdf", spec("pump", (1, 2, 3)), source_id="s1")
    txn = host.registry.begin(plan, spec("pump", (1, 2, 3)).encode(), [host.store])
    assert txn.linked is not None
    txn.abort("host gave up")
    (link,) = host.registry.links(NS, "pump.pdf")
    assert (link.state, link.reason, link.origin) == (LinkState.REJECTED, "aborted", None)
    assert host.current_docs() == {"pump.pdf"}
    # The older document's lease was freed: it can change again.
    host.add("pump.pdf", spec("pump", (9, 9, 9)))


def test_a_store_failure_during_a_link_switch_is_undone(host: Host) -> None:
    host.add("pump.pdf", spec("pump"), source_id="s1")
    text = spec("pump", (1, 2, 3))
    plan = host.plan("pump b.pdf", text, source_id="s1")
    txn = host.registry.begin(plan, text.encode(), [host.store])
    for index, chunk in enumerate(_chunks(text)):
        payload = txn.unit_payload(Locator(chunk=index), unit_hash=content_id(chunk.encode()))
        host.store.write(payload.unit_id, {"text": chunk, **payload.fields})

    def fail(step: str) -> None:
        if step.startswith("A:"):
            raise OSError("store down")

    host.registry._hook = fail
    with pytest.raises(SwitchAborted):
        txn.commit()
    host.registry._hook = _no_hook
    host.clock.advance(5 * SECOND)
    assert host.current_docs() == {"pump.pdf"}
    (link,) = host.registry.links(NS, "pump.pdf")
    assert link.state == LinkState.REJECTED


def test_recover_finishes_a_link_switch_after_a_crash(host: Host) -> None:
    host.add("pump.pdf", spec("pump"), source_id="s1")
    text = spec("pump", (1, 2, 3))
    plan = host.plan("pump b.pdf", text, source_id="s1")
    txn = host.registry.begin(plan, text.encode(), [host.store])
    for index, chunk in enumerate(_chunks(text)):
        payload = txn.unit_payload(Locator(chunk=index), unit_hash=content_id(chunk.encode()))
        host.store.write(payload.unit_id, {"text": chunk, **payload.fields})

    class Crash(BaseException):
        pass

    def crash(step: str) -> None:
        if step.startswith("B:"):
            raise Crash

    host.registry._hook = crash
    with pytest.raises(Crash):
        txn.commit()
    host.registry._hook = _no_hook
    report = host.registry.recover([host.store])
    assert len(report.completed) == 1
    host.clock.advance(5 * SECOND)
    assert host.current_docs() == {"pump b.pdf"}
    (link,) = host.registry.links(NS, "pump.pdf")
    assert (link.state, link.older_seq) == (LinkState.AUTO, 1)
    assert host.registry.verify_log().ok


# -- registry-only documents ------------------------------------------------------------------


def test_registry_only_documents_link_without_stores(
    registry: Registry, clock: ManualClock
) -> None:
    first = registry.plan(NS, "a.pdf", b"a", text=spec("pump"), source_id="s1", config=CONFIG)
    registry.register(first, b"a")
    clock.advance(SECOND)
    second = registry.plan(NS, "b.pdf", b"b", text=spec("pump", (1, 2, 3)), source_id="s1",
                           config=CONFIG, auto_link=True)  # fmt: skip
    assert second.auto_link is not None
    registry.register(second, b"b")
    assert registry.resolve(NS, "a.pdf") is None
    assert registry.resolve(NS, "b.pdf") is not None
    assert registry.verify_log().ok


def test_registry_only_links_refuse_indexed_documents(host: Host) -> None:
    host.add("pump.pdf", spec("pump"), source_id="s1")
    plan = host.registry.plan(
        NS, "b.pdf", b"b", text=spec("pump", (1, 2, 3)), source_id="s1", auto_link=True
    )
    with pytest.raises(ValueError, match="begin"):
        host.registry.register(plan, b"b")


# -- the fast current filter --------------------------------------------------------------------


def test_the_fast_filter_matches_the_full_filter_through_links(host: Host) -> None:
    link_id = _linked(host)
    host.add("valve.pdf", spec("valve"))
    later = host.clock.now_ms() + 5 * DAY
    plan = host.plan("valve.pdf", spec("valve", (2, 2, 2)))
    host.ingest(plan, spec("valve", (2, 2, 2)), valid_from=later)
    host.registry.undo_link(link_id, [host.store])
    host.registry.withdraw(NS, "valve.pdf", [host.store], cancel_scheduled=True)
    now = host.registry.now()
    for t in (now, now + SECOND, later, later + DAY, now + 400 * DAY):
        assert host.visible_texts(filters.in_force_now(t)) == host.visible_texts(
            filters.visible(t, t)
        ), t
    fast = host.registry.filter(fast=True)
    assert host.visible_texts(fast.expr) == host.visible_texts(host.registry.filter().expr)
    with pytest.raises(ValueError, match="fast"):
        host.registry.filter(fast=True, as_of=from_ms(now))


def test_the_fast_filter_matches_inside_a_switch_window(host: Host) -> None:
    """A backdated withdrawal is written now and takes effect at T: until T the revision is still
    in force, for the fast filter as for the full one."""
    host.add("valve.pdf", spec("valve"))
    host.clock.advance(3 * DAY)
    host.registry.withdraw(NS, "valve.pdf", [host.store], at=from_ms(host.clock.now_ms() - DAY),
                           wait=False)  # fmt: skip
    now = host.clock.now_ms()
    for t in (now, now + 1_000, now + 2_500, now + DAY):
        full = host.visible_texts(filters.visible(t, t))
        assert host.visible_texts(filters.in_force_now(t)) == full, t
    assert host.visible_texts(filters.in_force_now(now)) != set()
    assert host.visible_texts(filters.in_force_now(now + DAY)) == set()


def test_a_short_excerpt_is_not_linked_to_the_long_document(host: Host) -> None:
    long_text = " ".join(spec(f"pump part {i}") for i in range(6))
    host.add("pump manual.pdf", long_text)
    excerpt = " ".join(long_text.split()[:200])
    plan = host.plan("pump excerpt.pdf", excerpt)
    assert plan.auto_link is None
    assert plan.decision in (Decision.NEW_DOCUMENT, Decision.UNSURE)
    assert plan.evidence is not None
    assert all((c.vector_score or 0) < 0.5 for c in plan.evidence.candidates)
    # Forward coverage alone would have linked it: every sampled chunk matches the manual.
    chunks = _chunks(excerpt)
    now = host.registry.now()
    where = filters.all_of(filters.visible(now, now), filters.namespace(NS))
    found = host.probe.neighbours([embed(c) for c in chunks], where, 4)
    assert all(hits and hits[0][2] >= CONFIG.cutoff for hits in found)


# -- a crash keeps who decided (M8) -----------------------------------------------------------


class _Crash(BaseException):
    """A process that dies: nothing after it runs."""


def _crash_at(host: Host, prefix: str) -> None:
    def hook(step: str) -> None:
        if step.startswith(prefix):
            raise _Crash(step)

    host.registry._hook = hook


@pytest.mark.parametrize("step", ["link:1:text", "link:applied"])
def test_recover_keeps_who_confirmed_a_link(host: Host, step: str) -> None:
    _unsure_pair(host)
    (pending,) = host.registry.pending_links(NS)
    _crash_at(host, step)
    with pytest.raises(_Crash):
        host.registry.confirm_link(pending.link_id, [host.store], actor="reviewer-7")
    host.registry._hook = _no_hook
    assert host.registry.recover([host.store], actor="nightly").ok
    link = host.registry.link(pending.link_id)
    assert (link.state, link.decided_by) == (LinkState.CONFIRMED, "reviewer-7")
    (label,) = host.registry.link_labels()
    assert (label.decision, label.actor) == ("confirm", "reviewer-7")
    event = [e for e in host.registry.log() if e.type == "link.confirmed"][-1]
    assert event.actor == "reviewer-7"
    assert host.registry.verify_log().ok


def test_recover_keeps_who_undid_a_link(host: Host) -> None:
    link_id = _linked(host)
    _crash_at(host, "unlink:applied")
    with pytest.raises(_Crash):
        host.registry.undo_link(link_id, [host.store], actor="reviewer-2", reason="wrong-part")
    host.registry._hook = _no_hook
    assert host.registry.recover([host.store], actor="nightly").ok
    link = host.registry.link(link_id)
    assert (link.state, link.decided_by, link.reason) == (
        LinkState.REJECTED,
        "reviewer-2",
        "wrong-part",
    )
    (label,) = host.registry.link_labels()
    assert (label.decision, label.actor) == ("undo", "reviewer-2")


def test_an_undo_without_an_actor_does_not_blame_the_confirmer(host: Host) -> None:
    _unsure_pair(host)
    (pending,) = host.registry.pending_links(NS)
    host.registry.confirm_link(pending.link_id, [host.store], actor="reviewer-7")
    host.clock.advance(SECOND)
    undone = host.registry.undo_link(pending.link_id, [host.store])
    assert (undone.state, undone.decided_by) == (LinkState.REJECTED, None)


# -- the links table is checked against the log (M8) --------------------------------------------


def _edit(host: Host, sql: str) -> None:
    """Someone changes the database by hand."""
    with sqlite3.connect(host.registry.root / "registry.sqlite") as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        assert conn.execute(sql).rowcount > 0, sql
    conn.close()


@pytest.mark.parametrize(
    ("sql", "problem"),
    [
        ("UPDATE links SET state = 'rejected'", "state"),
        ("UPDATE links SET state = 'confirmed'", "state"),
        ("UPDATE links SET origin = 'person'", "origin"),
        ("UPDATE links SET decided_by = 'somebody'", "decided_by"),
        ("UPDATE links SET decided_at = 5", "decided_at"),
        ("UPDATE links SET reason = 'because'", "reason"),
        ("UPDATE links SET older_seq = 2", "older_seq"),
        ("UPDATE links SET created_at = created_at - 1", "created_at"),
        ("UPDATE links SET detector = 'x'", "detector"),
        ("UPDATE links SET namespace = 'other'", "namespace"),
        ("UPDATE links SET newer_key = older_key, older_key = newer_key", "newer_key"),
        ("UPDATE links SET before = replace(before, '253402300799999', '5')", "before"),
        ("UPDATE links SET after = NULL", "after"),
        ("UPDATE links SET evidence = replace(evidence, '\"known\"', '\"unknown\"')", "evidence"),
        ("UPDATE links SET evidence = NULL", "evidence"),
        ("UPDATE links SET link_id = 'x'", "no creation event"),
        ("DELETE FROM links", "missing from the table"),
    ],
)
def test_a_link_edited_by_hand_is_found(host: Host, sql: str, problem: str) -> None:
    _linked(host)
    assert host.registry.verify_log().problems == ()
    _edit(host, sql)
    report = host.registry.verify_log()
    assert not report.ok
    assert any(problem in found for found in report.problems), report.problems
    assert host.registry.verify_log(deep=False).ok


def test_every_kind_of_link_matches_the_log(host: Host) -> None:
    """Confirmed, rejected, undone, aborted and purged links: nothing is reported by mistake."""
    reg = host.registry
    host.add("pump.pdf", spec("pump"), source_id="s1", identifiers={"doc_number": "P-1"})
    for n, name in enumerate(("b", "c", "d", "e")):
        plan = host.plan(f"pump {name}.pdf", spec("pump", (n, 2, 3)), source_id="s1",
                         auto_link=False)  # fmt: skip
        if name == "e":
            txn = reg.begin(plan, spec("pump", (n, 2, 3)).encode(), [host.store], actor="u")
            txn.abort("gave up")
        else:
            host.ingest(plan, spec("pump", (n, 2, 3)))
    first, second, third, *_ = reg.links(NS, "pump.pdf")
    reg.reject_link(third.link_id, actor="u2", reason="purged")
    assert reg.verify_log().problems == ()
    reg.confirm_link(first.link_id, [host.store], actor="u3")
    host.clock.advance(SECOND)
    assert reg.verify_log().problems == ()
    reg.undo_link(first.link_id, [host.store])
    host.clock.advance(SECOND)
    assert reg.verify_log().problems == ()
    reg.purge(NS, "pump c.pdf", [host.store], actor="u4")
    assert reg.link(second.link_id).state == LinkState.REJECTED
    assert reg.verify_log().problems == ()
