# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import io
import json

from hypothesis import given
from hypothesis import strategies as st

from revcite.hashing import (
    canonical_json,
    content_id,
    content_id_stream,
    is_content_id,
    salted_digest,
)

JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=20),
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=8), children, max_size=4)
    ),
    max_leaves=20,
)


def test_content_id_is_sha256() -> None:
    expected = "sha256:ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert content_id(b"abc") == expected
    assert is_content_id(expected)


@given(st.binary(max_size=10_000))
def test_stream_hash_equals_bytes_hash(data: bytes) -> None:
    assert content_id_stream(io.BytesIO(data)) == (content_id(data), len(data))


def test_stream_hash_over_several_chunks() -> None:
    data = bytes(range(256)) * 9_000  # about 2.3 MB, more than one chunk
    assert content_id_stream(io.BytesIO(data)) == (content_id(data), len(data))


def test_malformed_content_ids_are_rejected() -> None:
    for bad in ("", "sha256:xyz", "md5:" + "0" * 32, "sha256:" + "A" * 64, "sha256:../../etc"):
        assert not is_content_id(bad)


@given(JSON_VALUES)
def test_canonical_json_is_a_fixed_point(value: object) -> None:
    encoded = canonical_json(value)
    assert canonical_json(json.loads(encoded)) == encoded


def test_canonical_json_sorts_keys_and_keeps_unicode() -> None:
    assert canonical_json({"b": 1, "a": "è"}) == '{"a":"è","b":1}'.encode()


def test_salted_digest_depends_on_the_salt() -> None:
    first = salted_digest(b"1" * 32, "Rev.B")
    second = salted_digest(b"2" * 32, "Rev.B")
    assert first != second
    assert first.startswith("hmac-sha256:")
    assert salted_digest(b"1" * 32, "Rev.B") == first
