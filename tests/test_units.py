# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import uuid

import pytest

from revcite.units import Locator, unit_id


def test_canonical_locator_is_stable_and_sparse() -> None:
    assert Locator(page=3, chunk=0).canonical() == '{"chunk":0,"page":3}'
    assert Locator().canonical() == "{}"
    crop = Locator(page=1, crop=(0.123456, 0.0, 1.0, 0.5)).canonical()
    assert crop == '{"crop":[0.1235,0.0,1.0,0.5],"page":1}'
    assert Locator(sheet="Torque", rows=(2, 9)).canonical() == '{"rows":[2,9],"sheet":"Torque"}'
    assert Locator(page=2, page_end=4).canonical() == '{"page":2,"page_end":4}'


@pytest.mark.parametrize(
    "kwargs",
    [
        {"page": 0},
        {"page_end": 3},
        {"page": 4, "page_end": 3},
        {"chunk": -1},
        {"crop": (0.0, 0.0, 1.5, 1.0)},
        {"crop": (0.0, float("nan"), 1.0, 1.0)},
        {"rows": (5, 2)},
    ],
)
def test_invalid_locators(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=r"must|start|needs"):
        Locator(**kwargs)  # type: ignore[arg-type]


def test_unit_ids_are_deterministic_uuidv8() -> None:
    first = unit_id("doc", 1, Locator(page=1, chunk=0))
    assert first == unit_id("doc", 1, Locator(page=1, chunk=0))
    parsed = uuid.UUID(first)
    assert parsed.version == 8
    assert parsed.variant == uuid.RFC_4122


def test_unit_ids_differ_per_document_revision_and_locator() -> None:
    base = unit_id("doc", 1, Locator(page=1, chunk=0))
    assert unit_id("other", 1, Locator(page=1, chunk=0)) != base
    assert unit_id("doc", 2, Locator(page=1, chunk=0)) != base
    assert unit_id("doc", 1, Locator(page=1, chunk=1)) != base


def test_locator_dict_form() -> None:
    full = Locator(
        page=2, page_end=3, chunk=7, crop=(0.1, 0.2, 0.3, 0.4), sheet="Bolts", rows=(1, 9)
    )
    assert full.to_dict() == {
        "chunk": 7,
        "crop": [0.1, 0.2, 0.3, 0.4],
        "page": 2,
        "page_end": 3,
        "rows": [1, 9],
        "sheet": "Bolts",
    }
    assert Locator.from_dict(full.to_dict()) == full
    assert Locator.from_dict({}) == Locator()


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"colour": "red"}, "unknown locator fields"),
        ({"page": "1"}, "must be an integer"),
        ({"chunk": True}, "must be an integer"),
        ({"sheet": 3}, "must be text"),
        ({"crop": [0, 0, 1]}, "four numbers"),
        ({"crop": "0,0,1,1"}, "four numbers"),
        ({"rows": [1]}, "two integers"),
        ({"rows": [-1, 2]}, "0 <= first"),
    ],
)
def test_invalid_locator_dicts(data: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Locator.from_dict(data)
