# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Text fingerprints (one-permutation hashing): estimates, stability, containment."""

from __future__ import annotations

import random

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from revcite import neardup

SPEC = " ".join(
    f"clause {i} the fastener torque for joint {i} shall be {i % 17} newton metres"
    for i in range(60)
)
INVOICE = " ".join(f"invoice {i} payment due {i * 3} euros for customer {i}" for i in range(60))
VOCABULARY = ["bolt", "nut", "torque", "shall", "be", "set", "to", "twelve", "joint", "clause"]


def _print(text: str, **kwargs: int) -> neardup.Fingerprint:
    found = neardup.fingerprint(text, **kwargs)
    assert found is not None
    return found


def _sig(text: str) -> neardup.Signature:
    return _print(text).signature


def _exact(first: str, second: str, k: int = neardup.SHINGLE_WORDS) -> float:
    a = neardup.shingles(neardup.words(first), k)
    b = neardup.shingles(neardup.words(second), k)
    return len(a & b) / len(a | b)


def test_words_and_shingles() -> None:
    assert neardup.words("Torque: 12 Nm, rev_B!") == ["torque", "12", "nm", "rev", "b"]
    assert neardup.shingles(["a", "b"]) == {"a b"}
    assert len(neardup.shingles([str(i) for i in range(10)])) == 10 - neardup.SHINGLE_WORDS + 1
    assert neardup.shingles([]) == set()


def test_text_without_words_has_no_fingerprint() -> None:
    assert neardup.signature("") is None
    assert neardup.fingerprint("  ... !!! ") is None
    assert neardup.text_hash("  ... ") is None


def test_case_and_punctuation_do_not_matter() -> None:
    first, second = _print(SPEC), _print(SPEC.upper().replace(" ", " ; "))
    assert neardup.similarity(first.signature, second.signature) == 1.0
    assert first.text_hash == second.text_hash == neardup.text_hash(SPEC)
    assert first.shingles == second.shingles


def test_a_small_edit_stays_similar() -> None:
    edited = SPEC.replace("joint 30 shall", "joint 30 must")
    assert neardup.similarity(_sig(SPEC), _sig(edited)) >= 0.8
    assert _print(SPEC).text_hash != _print(edited).text_hash


def test_unrelated_texts_are_not_similar() -> None:
    assert neardup.similarity(_sig(SPEC), _sig(INVOICE)) < 0.1


def test_signature_values_are_stable() -> None:
    # Changing the algorithm changes stored signatures: bump neardup.VERSION if this fails.
    found = _print("the quick brown fox jumps over the lazy dog")
    assert found.version == neardup.VERSION
    assert len(found.signature) == neardup.BINS
    assert neardup.unpack(neardup.pack(found.signature)) == found.signature
    assert found.signature[:3] == STABLE_PREFIX
    assert neardup.buckets(found.signature)[0] == STABLE_BUCKET


STABLE_PREFIX = (1564546177656104272, 1420430989580248400, 1276315801504392528)
STABLE_BUCKET = (0, -2303036979491598009)


def test_short_texts_fill_every_bin() -> None:
    found = _print("one two three four five six")
    assert found.shingles == 2
    assert len(set(found.signature)) > 2  # empty bins carry their distance
    assert neardup.similarity(found.signature, _sig("one two three four five six")) == 1.0
    assert _print("one").shingles == 1


def test_similarity_needs_equal_lengths() -> None:
    with pytest.raises(ValueError, match="lengths"):
        neardup.similarity((1, 2), (1,))


def test_buckets_and_packing() -> None:
    sig = _sig(SPEC)
    assert [band for band, _ in neardup.buckets(sig)] == list(range(neardup.BANDS))
    assert len(neardup.buckets(sig, bands=16)) == 16
    with pytest.raises(ValueError, match="multiple"):
        neardup.buckets(sig, bands=7)
    with pytest.raises(ValueError, match="multiple of 8"):
        neardup.unpack(b"123")


def test_calibration_parameters() -> None:
    small = _print(SPEC, k=5, bins=64)
    assert len(small.signature) == 64
    assert small.version == "oph-v1-w5-b64"
    for bins in (1, 3, 256):
        with pytest.raises(ValueError, match="bins"):
            neardup.fingerprint(SPEC, bins=bins)


def test_estimates_on_long_texts_are_close() -> None:
    rng = random.Random(7)
    vocabulary = [f"w{i}" for i in range(2000)]
    base = [rng.choice(vocabulary) for _ in range(4000)]
    for share in (0.02, 0.1, 0.3, 0.6):
        edited = list(base)
        for i in rng.sample(range(len(base)), int(share * len(base))):
            edited[i] = rng.choice(vocabulary)
        first, second = " ".join(base), " ".join(edited)
        estimate = neardup.similarity(_sig(first), _sig(second))
        assert abs(estimate - _exact(first, second)) <= 0.1


def test_containment_of_a_part() -> None:
    rng = random.Random(3)
    words = [f"w{rng.randrange(5000)}" for _ in range(6000)]
    whole, part = " ".join(words), " ".join(words[:1500])
    a, b = _print(part), _print(whole)
    jaccard = neardup.similarity(a.signature, b.signature)
    part_in_whole, whole_in_part = neardup.containment(jaccard, a.shingles, b.shingles)
    assert part_in_whole >= 0.85
    assert whole_in_part <= 0.4
    assert neardup.containment(0.5, 0, 10) == (0.0, 0.0)


@settings(max_examples=40, deadline=None)
@given(
    st.lists(st.sampled_from(VOCABULARY), min_size=20, max_size=150),
    st.lists(st.sampled_from(VOCABULARY), min_size=20, max_size=150),
)
def test_estimate_tracks_the_exact_jaccard(first: list[str], second: list[str]) -> None:
    estimate = neardup.similarity(_sig(" ".join(first)), _sig(" ".join(second)))
    assert abs(estimate - _exact(" ".join(first), " ".join(second))) <= 0.15
