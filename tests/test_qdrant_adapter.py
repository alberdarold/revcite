# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The Qdrant adapter in local mode, on dense, sparse and multi-vector collections."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

pytest.importorskip("qdrant_client")

from qdrant_client import QdrantClient, models

from revcite import filters
from revcite.adapters.qdrant import QdrantAdapter, combine, to_filter
from revcite.clock import END
from revcite.filters import Eq, In, Range
from revcite.units import (
    DOC,
    REC_FROM,
    REC_TO,
    SEQ,
    STATE,
    VAL_FROM,
    VAL_TO,
    VAL_TO_PREV,
    VAL_TO_REC,
)

Writer = Callable[[str, Mapping[str, object]], None]


def make_collection(
    client: QdrantClient, kind: str, name: str
) -> Callable[[], models.VectorStruct]:
    """Create a collection of one kind; return a function producing a matching vector."""
    if kind == "dense":
        client.create_collection(
            name, vectors_config=models.VectorParams(size=4, distance=models.Distance.COSINE)
        )
        return lambda: [0.1, 0.2, 0.3, 0.4]
    if kind == "sparse":
        client.create_collection(
            name,
            vectors_config={},
            sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
        )
        return lambda: {"bm25": models.SparseVector(indices=[3, 11], values=[0.7, 0.1])}
    client.create_collection(
        name,
        vectors_config={
            "colqwen": models.VectorParams(
                size=4,
                distance=models.Distance.COSINE,
                multivector_config=models.MultiVectorConfig(
                    comparator=models.MultiVectorComparator.MAX_SIM
                ),
            )
        },
    )
    return lambda: {"colqwen": [[0.1, 0.2, 0.3, 0.4], [0.4, 0.3, 0.2, 0.1]]}


def writer_for(
    client: QdrantClient, name: str, vector: Callable[[], models.VectorStruct]
) -> Writer:
    def write(point_id: str, payload: Mapping[str, object]) -> None:
        client.upsert(
            name,
            points=[models.PointStruct(id=point_id, vector=vector(), payload=dict(payload))],
            wait=True,
        )

    return write


@pytest.fixture(params=["dense", "sparse", "multivector"])
def store(request: pytest.FixtureRequest) -> Iterator[tuple[QdrantAdapter, Writer]]:
    client = QdrantClient(location=":memory:")
    vector = make_collection(client, str(request.param), "units")
    yield (
        QdrantAdapter(client, "units", name="text", batch_size=2),
        writer_for(client, "units", vector),
    )
    client.close()


def _ids(count: int) -> list[str]:
    return [str(uuid.uuid4()) for _ in range(count)]


def test_basic_operations(store: tuple[QdrantAdapter, Writer]) -> None:
    adapter, write = store
    adapter.ensure_indexes()
    for point_id in _ids(5):
        write(point_id, {DOC: "d1", SEQ: 1, STATE: "writing", "host": "keeps its fields"})
    assert adapter.count(filters.writing("d1", 1)) == 5
    adapter.set_fields(filters.writing("d1", 1), {STATE: "ready"})
    assert adapter.count(filters.writing("d1", 1)) == 0
    scanned = list(adapter.scan(filters.revision("d1", 1), [STATE, "host"]))
    assert len(scanned) == 5  # paged through, batch size 2
    assert {row[STATE] for row in scanned} == {"ready"}
    assert {row["host"] for row in scanned} == {"keeps its fields"}
    adapter.delete(filters.revision("d1", 1))
    assert adapter.count(filters.document("d1")) == 0
    assert (adapter.name, adapter.retention, adapter.collection) == ("text", "keep", "units")
    assert adapter.client is not None


def test_batch_size_must_be_positive() -> None:
    with pytest.raises(ValueError, match="batch_size"):
        QdrantAdapter(QdrantClient(location=":memory:"), "c", batch_size=0)


def test_filter_translation_shape() -> None:
    single = to_filter(Eq(DOC, "x"))
    assert single.must is not None
    assert len(single.must) == 1  # type: ignore[arg-type]
    nested = to_filter(filters.visible(5, 6))
    assert nested.must is not None
    last = nested.must[-1]  # type: ignore[index]
    assert isinstance(last, models.Filter)
    assert last.should is not None
    assert len(last.should) == 2  # type: ignore[arg-type]
    alternative = to_filter(filters.any_of(Eq(SEQ, 1), Range(SEQ, gte=3)))
    assert alternative.should is not None


TIME = st.integers(min_value=0, max_value=12) | st.just(END)
PAYLOAD = st.fixed_dictionaries(
    {
        STATE: st.sampled_from(["ready", "writing"]),
        REC_FROM: TIME,
        REC_TO: TIME,
        VAL_FROM: TIME,
        VAL_TO: TIME,
        VAL_TO_REC: TIME,
        VAL_TO_PREV: TIME,
    }
)


@settings(max_examples=40, deadline=None)
@given(
    st.lists(PAYLOAD, min_size=1, max_size=8),
    st.lists(st.tuples(st.integers(0, 13), st.integers(0, 13)), min_size=1, max_size=6),
)
def test_qdrant_evaluates_filters_like_python(
    payloads: list[dict[str, object]], probes: list[tuple[int, int]]
) -> None:
    client = QdrantClient(location=":memory:")
    try:
        vector = make_collection(client, "dense", "units")
        write = writer_for(client, "units", vector)
        for payload in payloads:
            write(str(uuid.uuid4()), payload)
        adapter = QdrantAdapter(client, "units")
        for r, v in probes:
            expected = sum(1 for p in payloads if filters.matches(filters.visible(r, v), p))
            assert adapter.count(filters.visible(r, v)) == expected
    finally:
        client.close()


def test_in_translation_shape() -> None:
    strings = to_filter(In(DOC, ("a", "b")))
    assert strings.must is not None
    (condition,) = strings.must
    assert isinstance(condition, models.FieldCondition)
    assert condition.match == models.MatchAny(any=["a", "b"])
    numbers = to_filter(In(SEQ, (1, 2)))
    assert numbers.must is not None
    assert numbers.must[0].match == models.MatchAny(any=[1, 2])  # type: ignore[index, union-attr]
    mixed = to_filter(In(DOC, ("a", 1)))
    assert mixed.must is not None
    nested = mixed.must[0]  # type: ignore[index]
    assert isinstance(nested, models.Filter)
    assert nested.should is not None


def test_combine_nests_the_host_filter_whole() -> None:
    host = models.Filter(
        must_not=[models.FieldCondition(key="kind", match=models.MatchValue(value="image"))]
    )
    combined = combine(host, Eq(DOC, "a"))
    assert combined.must == [host, to_filter(Eq(DOC, "a"))]
    assert combine(None, Eq(DOC, "a")) == to_filter(Eq(DOC, "a"))


HOST_PAYLOAD = st.fixed_dictionaries(
    {
        DOC: st.sampled_from(["a", "b", "c"]),
        SEQ: st.integers(1, 3),
        "tenant": st.sampled_from(["acme", "globex"]),
        "kind": st.sampled_from(["text", "image"]),
    }
)
VALUES = st.lists(st.sampled_from(["a", "b", "c", 1, 2, 3]), min_size=1, max_size=4, unique=True)


def _host_matches(payload: Mapping[str, object]) -> bool:
    """Python version of the host filter used below."""
    return (payload["tenant"] == "acme" or payload[SEQ] == 3) and payload["kind"] != "image"


@settings(max_examples=40, deadline=None)
@given(st.lists(HOST_PAYLOAD, min_size=1, max_size=10), VALUES, st.sampled_from([DOC, SEQ]))
def test_in_and_combine_evaluate_like_python(
    payloads: list[dict[str, object]], values: list[str | int], field: str
) -> None:
    client = QdrantClient(location=":memory:")
    try:
        write = writer_for(client, "units", make_collection(client, "dense", "units"))
        for payload in payloads:
            write(str(uuid.uuid4()), payload)
        adapter = QdrantAdapter(client, "units")
        expr = In(field, tuple(values))
        assert adapter.count(expr) == sum(1 for p in payloads if filters.matches(expr, p))
        # A host filter with its own OR and NOT logic, ANDed with revcite's expression.
        host = models.Filter(
            should=[
                models.FieldCondition(key="tenant", match=models.MatchValue(value="acme")),
                models.FieldCondition(key=SEQ, match=models.MatchValue(value=3)),
            ],
            must_not=[models.FieldCondition(key="kind", match=models.MatchValue(value="image"))],
        )
        found = client.count("units", count_filter=combine(host, expr), exact=True).count
        expected = sum(1 for p in payloads if _host_matches(p) and filters.matches(expr, p))
        assert found == expected
    finally:
        client.close()


def test_the_probe_finds_neighbours_in_one_call(tmp_path: Path) -> None:
    """Layer L4 on Qdrant: one batched request, revcite's filter, document keys back."""
    from revcite import DetectorConfig, Locator, ManualClock, Registry
    from revcite.adapters.qdrant import QdrantProbe

    from .test_links import _chunks, embed, spec

    client = QdrantClient(location=":memory:")
    client.create_collection(
        "chunks", vectors_config=models.VectorParams(size=256, distance=models.Distance.COSINE)
    )
    adapter = QdrantAdapter(client, "chunks", name="text")
    probe = QdrantProbe(client, "chunks", model="test-model", name="text")
    config = DetectorConfig(cutoff=0.9, embedding_model="test-model")
    with Registry.open(
        tmp_path / "r", clock=ManualClock(1_767_225_600_000), detector=config
    ) as reg:
        for doc_id, text in (("pump.pdf", spec("pump")), ("valve.pdf", spec("valve"))):
            vectors = [embed(chunk) for chunk in _chunks(text)]
            plan = reg.plan("ns", doc_id, text.encode(), text=text, vectors=vectors, probe=probe)
            txn = reg.begin(plan, text.encode(), [adapter])
            points = []
            for index, vector in enumerate(vectors):
                unit = txn.unit_payload(Locator(chunk=index))
                points.append(
                    models.PointStruct(id=unit.unit_id, vector=vector, payload=dict(unit.fields))
                )
            client.upsert("chunks", points=points, wait=True)
            txn.commit(wait=False)
            reg.clock.advance(5_000)  # type: ignore[attr-defined]
        calls = probe.calls
        edited = spec("pump", (12, 31, 5))
        vectors = [embed(chunk) for chunk in _chunks(edited)]
        plan = reg.plan("ns", "pump rev B.pdf", edited.encode(), text=edited, vectors=vectors,
                        probe=probe, auto_link=True)  # fmt: skip
        assert probe.calls == calls + 1
        assert plan.auto_link is not None
        assert (plan.auto_link.target.doc_id, plan.auto_link.rule) == ("pump.pdf", "content")
        assert probe.neighbours([], filters.NOTHING, 3) == []
    client.close()
