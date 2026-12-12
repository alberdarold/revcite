# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Night batches: plan_batch orders related files and gives the same result in any input order."""

from __future__ import annotations

import tempfile
from datetime import timedelta
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from revcite import BatchFile, Decision, LinkState, ManualClock, Outcome, Registry
from revcite.clock import from_ms

from .conftest import DAY, T0
from .test_links import CONFIG, NS, Host, _chunks, embed, spec

UNRELATED = " ".join(f"the gearbox {i} oil shall be changed after {i * 7} hours" for i in range(40))


def _file(doc_id: str, text: str, *, day: int | None, number: str | None = None,
          rev: str | None = None, data: bytes | None = None) -> BatchFile:  # fmt: skip
    identifiers = {"doc_number": number, "rev": rev} if number and rev else None
    return BatchFile(
        doc_id=doc_id,
        source=data if data is not None else text.encode(),
        text=text,
        identifiers=identifiers,
        vectors=[embed(chunk) for chunk in _chunks(text)],
        modified_at=None if day is None else from_ms(T0 + day * DAY),
    )


def _batch() -> list[BatchFile]:
    rev_a, rev_b, rev_c = spec("pump"), spec("pump", (13, 30, 5)), spec("pump", (13, 31, 6))
    return [
        _file("Pump spec.pdf", rev_a, day=1, number="PMP-0042", rev="A"),
        _file("Pump spec issue B.pdf", rev_b, day=2, number="PMP-0042", rev="B"),
        _file("PMP-0042 C.pdf", rev_c, day=3, number="PMP-0042", rev="C"),
        _file("copy of issue B.pdf", rev_b, day=4, number="PMP-0042", rev="B"),
        _file("Gearbox.pdf", UNRELATED, day=2),
        _file("Valve renamed.pdf", spec("valve", (7, 7, 8)), day=5),
    ]


def _run(
    files: list[BatchFile], *, auto_link: bool = True
) -> list[tuple[str, str, str | None, str]]:
    """Register a batch into a fresh registry; return what happened to each file, by content."""
    with tempfile.TemporaryDirectory() as folder:
        clock = ManualClock(T0)
        with Registry.open(Path(folder) / "r", clock=clock, detector=CONFIG) as reg:
            host = Host(reg, clock)
            host.add("valve.pdf", spec("valve"))  # registered on an earlier night
            out: list[tuple[str, str, str | None, str]] = []
            for step in reg.plan_batch(NS, files, probe=host.probe, auto_link=auto_link):
                plan = step.plan
                target = plan.auto_link.target.doc_id if plan.auto_link else None
                out.append((plan.rev_id, plan.outcome.value, target, step.order_basis))
                if plan.outcome != Outcome.DUPLICATE:
                    host.ingest(plan, step.file.text or "")
            return out


EXPECTED = _run(_batch())


def test_a_chain_in_one_batch_becomes_one_document_chain() -> None:
    outcomes = [(outcome, target) for _, outcome, target, _ in EXPECTED]
    assert outcomes.count(("new_document", None)) == 2  # issue A and the gearbox
    assert ("new_revision", "Pump spec.pdf") in outcomes  # B continues A
    assert ("new_revision", "Pump spec issue B.pdf") in outcomes  # C continues B
    assert ("duplicate", None) in outcomes  # the copy of B
    assert ("new_revision", "valve.pdf") in outcomes  # a renamed revision of an old document
    bases = {basis for *_, basis in EXPECTED}
    assert {"identifiers", "single"} <= bases


def test_by_default_a_batch_makes_no_automatic_link(tmp_path: Path, clock: ManualClock) -> None:
    # M6's pre-registered benchmark killed automatic linking: without auto_link=True, every
    # would-be link of the batch stays pending and every document stays in force.
    with Registry.open(tmp_path / "r", clock=clock, detector=CONFIG) as reg:
        host = Host(reg, clock)
        host.add("valve.pdf", spec("valve"))
        plans = []
        for step in reg.plan_batch(NS, _batch(), probe=host.probe):
            plans.append(step.plan)
            if step.plan.outcome != Outcome.DUPLICATE:
                host.ingest(step.plan, step.file.text or "")
        assert all(plan.auto_link is None for plan in plans)
        assert [plan.outcome.value for plan in plans].count("unsure") == 3  # B, C, the valve
        assert len(host.current_docs()) == 6


@settings(max_examples=12, deadline=None)
@given(st.permutations(range(6)))
def test_the_result_does_not_depend_on_the_input_order(order: list[int]) -> None:
    """Deliberate-breakage target: batch order does not change the result."""
    files = _batch()
    assert _run([files[i] for i in order]) == EXPECTED


def test_without_codes_or_times_the_order_is_unknown_and_links_stay_pending(
    tmp_path: Path, clock: ManualClock
) -> None:
    first, second = spec("motor"), spec("motor", (12, 31, 5))
    files = [_file("motor a.pdf", first, day=None), _file("motor b.pdf", second, day=None)]
    with Registry.open(tmp_path / "r", clock=clock, detector=CONFIG) as reg:
        host = Host(reg, clock)
        steps = []
        for step in reg.plan_batch(NS, files, probe=host.probe, auto_link=True):
            steps.append(step)
            host.ingest(step.plan, step.file.text or "")
    assert [step.order_basis for step in steps] == ["unknown", "unknown"]
    assert steps[0].plan.decision == Decision.NEW_DOCUMENT
    assert steps[1].plan.decision == Decision.UNSURE
    assert steps[1].plan.evidence is not None
    assert steps[1].plan.evidence.reasons == ("batch-order-unknown",)
    assert [link.state for link in steps[1].plan.links] == [LinkState.PENDING]


def test_time_hints_order_a_group_without_codes(tmp_path: Path, clock: ManualClock) -> None:
    old, new = spec("motor"), spec("motor", (12, 31, 5))
    files = [_file("motor new.pdf", new, day=9), _file("motor old.pdf", old, day=1)]
    with Registry.open(tmp_path / "r", clock=clock, detector=CONFIG) as reg:
        host = Host(reg, clock)
        steps = []
        for step in reg.plan_batch(NS, files, probe=host.probe, auto_link=True):
            steps.append(step)
            host.ingest(step.plan, step.file.text or "")
    assert [step.file.doc_id for step in steps] == ["motor old.pdf", "motor new.pdf"]
    assert steps[1].plan.auto_link is not None
    assert steps[0].group == steps[1].group
    assert steps[1].position == 0


def test_two_files_under_one_id_without_an_order_get_a_warning(
    tmp_path: Path, clock: ManualClock
) -> None:
    files = [
        BatchFile("spec.pdf", b"one", text=spec("pump")),
        BatchFile("spec.pdf", b"two", text=spec("pump", (1, 2, 3))),
    ]
    with Registry.open(tmp_path / "r", clock=clock, detector=CONFIG) as reg:
        steps = []
        for step in reg.plan_batch(NS, files):
            steps.append(step)
            reg.register(step.plan, step.file.source)
            clock.advance(1000)
    assert steps[1].plan.decision == Decision.NEW_REVISION
    assert any("order of the two is unknown" in warning for warning in steps[1].plan.warnings)


def test_batch_files_must_be_bytes_or_paths(registry: Registry) -> None:
    stream = BatchFile("x.pdf", b"x")
    object.__setattr__(stream, "source", iter([b"x"]))
    with pytest.raises(ValueError, match="bytes or a path"):
        list(registry.plan_batch(NS, [stream]))
    assert timedelta(0) == timedelta()


def test_an_unknown_order_is_kept_for_pairs_no_rule_would_link(
    tmp_path: Path, clock: ManualClock
) -> None:
    """Two files that only share part of their text: the link must still say that nobody knows
    which of them is newer (M8, F6)."""
    half = " ".join(spec("pump").split()[:150])
    other = " ".join(f"the gearbox {i} oil shall be changed after {i * 7} hours" for i in range(18))
    files = [
        _file("pump.pdf", spec("pump"), day=None),
        _file("pump-housing.pdf", f"{half} {other}", day=None),
    ]
    with Registry.open(tmp_path / "r", clock=clock, detector=CONFIG) as reg:
        host = Host(reg, clock)
        for step in reg.plan_batch(NS, files, probe=host.probe):
            assert step.order_basis == "unknown"
            host.ingest(step.plan, step.file.text or "")
        (link,) = reg.pending_links(NS)
    assert link.evidence is not None
    assert link.evidence["reasons"] == ["middle-band", "batch-order-unknown"]
    assert link.evidence["candidate"]["order"] == "unknown"  # type: ignore[index]


def test_an_unknown_order_is_kept_when_the_first_file_was_filed_under_a_newer_document(
    tmp_path: Path, clock: ManualClock
) -> None:
    """The first file of the batch carries the id of a document that a link continued, so it is
    filed under the newest document of the chain. The second file's link points there."""
    with Registry.open(tmp_path / "r", clock=clock, detector=CONFIG) as reg:
        host = Host(reg, clock)
        host.add("pump.pdf", spec("pump"), source_id="s1")
        host.add("pump v2.pdf", spec("pump", (13, 30, 5)), source_id="s1")
        files = [
            _file("pump.pdf", spec("pump", (13, 3, 5)), day=None),
            _file("pump copy.pdf", spec("pump", (13, 333, 5)), day=None),
        ]
        steps = []
        for step in reg.plan_batch(NS, files, probe=host.probe):
            steps.append(step)
            host.ingest(step.plan, step.file.text or "")
    assert [step.file.doc_id for step in steps] == ["pump.pdf", "pump copy.pdf"]
    assert steps[0].plan.doc_id == "pump v2.pdf"
    assert [link.target.doc_id for link in steps[1].plan.links] == ["pump v2.pdf"]
    assert steps[1].plan.evidence is not None
    assert "batch-order-unknown" in steps[1].plan.evidence.reasons
