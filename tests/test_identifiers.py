# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""In-document identifiers (layer L2): the conservative extractor and normalisation."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from revcite.identifiers import (
    compare_revisions,
    extract_identifiers,
    normalise_identifiers,
    normalise_number,
    normalise_revision,
    revision_key,
)

FOUND = [
    # labelled number and revision on one line
    ("ACME\nDocument No.: PMP-SPC-0042   Revision: C\nTitle", "PMP-SPC-0042", "C"),
    ("Doc. No. PMP-SPC-0042 / Rev. B", "PMP-SPC-0042", "B"),
    ("Documento n. PMP-SPC-0042 Rev. 3", "PMP-SPC-0042", "3"),
    ("Document Number: 104778 | Issue 2 Rev 1", "104778", "2.1"),
    # labelled revision on its own line
    ("Doc ID: AB-12\nIssue: 3", "AB-12", "3"),
    # unlabelled number followed by "Rev" at the start of a header line
    ("PMP-SPC-0042 Rev C\nTechnical specification", "PMP-SPC-0042", "C"),
    ("QK3-SPC-1234 Rev 2\nTechnical specification", "QK3-SPC-1234", "2"),
    # ECSS numbers carry the issue letter
    ("ECSS-Q-ST-70-60C\nSpace product assurance", "ECSS-Q-ST-70-60", "C"),
]

NOT_FOUND = [
    "Specification PMP-SPC-0042 (B)",  # no label, no "Rev": too risky
    "Reference: EN-10204 Rev 2\nScope",  # a cited standard, not this document
    "2026-04-30 Rev 2\nScope",  # a date, not a number
    "This issue of the document\nRevision: B",  # a revision without a document number
    "Document No.: X\nRev: B",  # too short to be a number
    "Document No.: ABCDEF\nRev: B",  # no digit
]


@pytest.mark.parametrize(("header", "number", "rev"), FOUND)
def test_labelled_and_unambiguous_forms_are_read(header: str, number: str, rev: str) -> None:
    assert extract_identifiers(header) == {"doc_number": number, "rev": rev}


@pytest.mark.parametrize("header", NOT_FOUND)
def test_doubtful_forms_are_left_alone(header: str) -> None:
    assert "doc_number" not in extract_identifiers(header)


def test_only_the_top_of_the_text_is_read() -> None:
    body = "\n".join(f"line {i}" for i in range(20))
    assert extract_identifiers(body + "\nDocument No.: PMP-SPC-0042 Rev: C") == {}
    assert extract_identifiers("Document No.: PMP-SPC-0042 Rev: C\n" + body)["rev"] == "C"


def test_numbers_and_revisions_are_normalised() -> None:
    assert normalise_number(" pmp_spc  0042 ") == "PMP-SPC-0042"
    assert normalise_number("PMP\u2013SPC/0042") == "PMP-SPC-0042"
    assert normalise_revision("Rev. b") == "B"
    assert normalise_revision("Issue 2, Rev 1") == "2.1"
    assert normalise_identifiers({"doc_number": "ecss-q-st-70-60c"}) == {
        "doc_number": "ECSS-Q-ST-70-60",
        "rev": "C",
    }
    assert normalise_identifiers({"doc_number": "  ", "xmp_original_id": " uuid:1 "}) == {
        "xmp_original_id": "uuid:1"
    }
    assert normalise_identifiers(None) == {}


def test_unknown_or_bad_identifiers_are_refused() -> None:
    with pytest.raises(ValueError, match="unknown identifier"):
        normalise_identifiers({"docnumber": "X-1"})
    with pytest.raises(ValueError, match="text"):
        normalise_identifiers({"rev": 3})  # type: ignore[dict-item]
    with pytest.raises(ValueError, match="longer"):
        normalise_identifiers({"doc_number": "X" * 200})


def test_revision_codes_are_ordered_only_within_one_shape() -> None:
    assert revision_key("C") == (3,)
    assert revision_key("AA") == (27,)
    assert revision_key("2.1") == (2, 1)
    assert revision_key("draft") is None
    assert revision_key(None) is None
    assert compare_revisions("A", "B") == -1
    assert compare_revisions("10", "9") == 1
    assert compare_revisions("2.1", "2.1") == 0
    assert compare_revisions("A", "1") is None
    assert compare_revisions("2.1", "3") is None
    assert compare_revisions(None, "A") is None


@given(st.text(max_size=200))
def test_any_text_extracts_without_error(text: str) -> None:
    found = extract_identifiers(text)
    assert set(found) <= {"doc_number", "rev"}
