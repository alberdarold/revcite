# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The change layer: Myers diff, unit and page changes, golden files (M4).

Golden files live in ``tests/golden/``. To rewrite them after an intended change, run
``REVCITE_UPDATE_GOLDEN=1 uv run pytest tests/test_diff.py`` and review the diff of the files.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from revcite import Diff, Locator, ManualClock, Registry
from revcite import diffing as diffing_module
from revcite.adapters import MemoryAdapter
from revcite.diffing import myers, opcodes, text_diff
from revcite.hashing import content_id

from .conftest import SECOND

GOLDEN = Path(__file__).parent / "golden"
SEQS = st.lists(st.sampled_from("abcd"), max_size=14)


def _lcs(a: list[str], b: list[str]) -> int:
    table = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            table[i + 1][j + 1] = (
                table[i][j] + 1 if x == y else max(table[i][j + 1], table[i + 1][j])
            )
    return table[len(a)][len(b)]


@given(SEQS, SEQS)
def test_myers_finds_a_shortest_edit_script(a: list[str], b: list[str]) -> None:
    script = myers(a, b)
    assert [a[i] for op, i, _ in script if op != "insert"] == a
    assert [a[i] if op == "equal" else b[j] for op, i, j in script if op != "delete"] == b
    assert all(a[i] == b[j] for op, i, j in script if op == "equal")
    edits = sum(1 for op, _, _ in script if op != "equal")
    assert edits == len(a) + len(b) - 2 * _lcs(a, b)


@given(SEQS, SEQS)
def test_opcodes_cover_both_sequences(a: list[str], b: list[str]) -> None:
    runs = opcodes(a, b)
    assert sum(a1 - a0 for _, a0, a1, _, _ in runs) == len(a)
    assert sum(b1 - b0 for _, _, _, b0, b1 in runs) == len(b)
    for tag, a0, a1, b0, b1 in runs:
        if tag == "equal":
            assert a[a0:a1] == b[b0:b1]
        assert (tag == "insert") == (a0 == a1)
        assert (tag == "delete") == (b0 == b1)


@given(st.text(alphabet="ab \n", max_size=30), st.text(alphabet="ab \n", max_size=30))
def test_text_diff_joins_back_into_both_texts(old: str, new: str) -> None:
    edits = text_diff(old, new)
    assert "".join(edit.text for edit in edits if edit.op != "insert") == old
    assert "".join(edit.text for edit in edits if edit.op != "delete") == new


def test_very_different_inputs_fall_back_to_replace(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(diffing_module, "MAX_EDIT_DISTANCE", 2)
    a, b = list("abcdef"), list("uvwxyz")
    script = myers(a, b)
    assert [op for op, _, _ in script] == ["delete"] * 6 + ["insert"] * 6


# -- Registry.diff on synthetic revision pairs ------------------------------------------------

Units = list[tuple[int, str]]
"""(page, text) per unit, in reading order."""

BASE: Units = [
    (1, "Assembly manual for the pump housing."),
    (1, "Read the safety notes first."),
    (2, "Tighten the M8 flange bolts to 12 Nm in a cross pattern."),
    (2, "Use a calibrated torque wrench."),
    (3, "Torque table: M6 8 Nm; M8 12 Nm."),
    (3, "Replace the gasket when the housing is opened."),
]
PAIRS: dict[str, Units] = {
    "value_change": [
        *BASE[:2],
        (2, "Tighten the M8 flange bolts to 14 Nm in a cross pattern."),
        *BASE[3:],
    ],
    "inserted_paragraph": [
        *BASE[:3],
        (2, "Clean the threads before assembly."),
        *BASE[3:],
    ],
    "removed_page": BASE[:4],
    "mixed": [
        (1, "Assembly manual for the pump housing, issue 2."),
        BASE[1],
        *BASE[2:4],
        (3, "Torque table: M6 8 Nm; M8 12 Nm; M10 24 Nm."),
        (4, "Dispose of old gaskets as hazardous waste."),
    ],
}


def _index(
    reg: Registry, store: MemoryAdapter, data: bytes, label: str, units: Units
) -> dict[str, str]:
    """Index one revision; return the texts by locator."""
    txn = reg.begin(reg.plan("kb", "manual", data), data, [store], label=label, confirm=True)
    texts = {}
    for chunk, (page, text) in enumerate(units):
        locator = Locator(page=page, chunk=chunk)
        unit = txn.unit_payload(locator, unit_hash=content_id(text.encode()))
        store.write(unit.unit_id, dict(unit.fields))
        texts[locator.canonical()] = text
    txn.commit()
    return texts


def _diff(tmp_path: Path, name: str) -> Diff:
    reg = Registry.open(tmp_path / name, clock=ManualClock(), switch_delay_ms=2 * SECOND)
    store = MemoryAdapter("text")
    texts = {
        1: _index(reg, store, b"base", "Rev.A", BASE),
        2: _index(reg, store, name.encode(), "Rev.B", PAIRS[name]),
    }

    def text(seq: int, locator: Locator) -> str | None:
        return texts[seq].get(locator.canonical())

    return reg.diff("kb", "manual", "Rev.A", "Rev.B", text=text)


@pytest.mark.parametrize("name", sorted(PAIRS))
def test_golden_diffs(tmp_path: Path, name: str) -> None:
    found = _diff(tmp_path, name).to_dict(ids=False)
    golden = GOLDEN / f"diff_{name}.json"
    if os.environ.get("REVCITE_UPDATE_GOLDEN"):
        golden.parent.mkdir(exist_ok=True)
        golden.write_text(json.dumps(found, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    assert found == json.loads(golden.read_text(encoding="utf-8"))


def test_what_the_golden_diffs_say(tmp_path: Path) -> None:
    value = _diff(tmp_path, "value_change")
    assert value.counts == {"unchanged": 5, "changed": 1, "moved": 0, "added": 0, "removed": 0}
    (change,) = value.changes
    assert change.text is not None
    assert [(edit.op, edit.text) for edit in change.text if edit.op != "equal"] == [
        ("delete", "12"),
        ("insert", "14"),
    ]
    assert [(page.page, page.kind) for page in value.pages] == [
        (1, "unchanged"),
        (2, "changed"),
        (3, "unchanged"),
    ]
    inserted = _diff(tmp_path, "inserted_paragraph")
    assert inserted.counts == {"unchanged": 6, "changed": 0, "moved": 0, "added": 1, "removed": 0}
    removed = _diff(tmp_path, "removed_page")
    assert [(page.page, page.kind) for page in removed.pages][-1] == (3, "removed")
    mixed = _diff(tmp_path, "mixed")
    # The new page-4 sentence is unrelated to the removed page-3 one: removed plus added.
    assert mixed.counts == {"unchanged": 3, "changed": 2, "moved": 0, "added": 1, "removed": 1}
    assert [(page.page, page.kind) for page in mixed.pages] == [
        (1, "changed"),
        (2, "unchanged"),
        (3, "changed"),
        (4, "added"),
    ]


def test_a_moved_unit_is_not_a_change() -> None:
    from revcite.diffing import UnitRef, diff_units

    def ref(index: int, page: int, unit_hash: str) -> UnitRef:
        return UnitRef(f"u{index}{unit_hash}", Locator(page=page, chunk=index), unit_hash)

    old = [ref(0, 1, "a"), ref(1, 1, "b"), ref(2, 2, "c"), ref(3, 2, "d")]
    new = [ref(0, 1, "a"), ref(1, 1, "d"), ref(2, 2, "b"), ref(3, 2, "c")]  # d moved to the front
    units, pages = diff_units(old, new, old_seq=1, new_seq=2)
    kinds = sorted(change.kind for change in units)
    assert kinds == ["moved", "unchanged", "unchanged", "unchanged"]
    moved = next(change for change in units if change.kind == "moved")
    assert (moved.old, moved.new) == (old[3], new[1])
    assert {page.page: page.kind for page in pages} == {1: "changed", 2: "changed"}


def test_a_moved_fact_is_not_paired_with_a_changed_neighbour() -> None:
    # Found by the M5 benchmark: templated sentences looked half alike, so a moved fact was paired
    # with an unrelated changed one before moves were looked for.
    from revcite.diffing import UnitRef, diff_units

    keep_a = "Records of each test shall be kept for ten years."
    keep_b = "Tools shall be cleaned and labelled before each shift."
    moved = "R-02: The tightening torque for fastener F33 shall be 19 Nm."
    old_texts = [
        keep_a,
        "R-04: The storage temperature limit for sealant S10 shall be 30 degC.",
        keep_b,
        moved,
        "R-01: The maximum leak rate of seal L9 shall be 6 mbar l/s.",
    ]
    new_texts = [
        keep_a,
        moved,  # moved up
        "R-04: The storage temperature limit for sealant S10 shall be 35 degC.",  # changed
        keep_b,
        "R-01: The maximum leak rate of seal L9 shall be 9 mbar l/s.",  # changed
    ]

    def refs(texts: list[str], seq: int) -> list[UnitRef]:
        return [
            UnitRef(f"{seq}-{i}", Locator(page=1, chunk=i), content_id(text.encode()))
            for i, text in enumerate(texts)
        ]

    texts = {1: old_texts, 2: new_texts}
    units, _ = diff_units(
        refs(old_texts, 1),
        refs(new_texts, 2),
        old_seq=1,
        new_seq=2,
        text=lambda seq, locator: texts[seq][locator.chunk or 0],
    )
    changed = sorted(
        (c.old.unit_id if c.old else None, c.new.unit_id if c.new else None)
        for c in units
        if c.kind == "changed"
    )
    assert changed == [("1-1", "2-2"), ("1-4", "2-4")]  # each fact paired with its own new value
    # Which of two units "moved" is a matter of alignment; nothing is removed or added.
    assert {c.kind for c in units} == {"unchanged", "changed", "moved"}


def test_summaries_stores_and_errors(tmp_path: Path) -> None:
    reg = Registry.open(tmp_path / "r", clock=ManualClock(), switch_delay_ms=2 * SECOND)
    text, visual = MemoryAdapter("text"), MemoryAdapter("visual")
    for version, data in enumerate((b"one", b"two"), start=1):
        txn = reg.begin(reg.plan("kb", "doc", data), data, [text, visual], label=f"v{version}")
        for store in (text, visual):
            unit = txn.unit_payload(Locator(page=1), unit_hash=f"h{version}", backend=store.name)
            store.write(unit.unit_id, dict(unit.fields))
        txn.commit()
    with pytest.raises(ValueError, match="several stores"):
        reg.diff("kb", "doc", 1, 2)

    def summarize(diff: Diff) -> str:
        assert diff.summary is None
        return f"{diff.counts['changed']} unit changed"

    result = reg.diff("kb", "doc", "v1", "v2", store="visual", summarize=summarize)
    assert (result.store, result.summary) == ("visual", "1 unit changed")
    assert result.changes[0].text is None  # no texts given
    assert "unit_id" in str(result.to_dict())  # ids are included by default
    reg.register(reg.plan("kb", "memo", b"m1"), b"m1")
    reg.register(reg.plan("kb", "memo", b"m2"), b"m2")
    with pytest.raises(ValueError, match="no unit records"):
        reg.diff("kb", "memo", 1, 2)
    with pytest.raises(ValueError, match="no revision 'v9'"):
        reg.diff("kb", "doc", "v1", "v9")
