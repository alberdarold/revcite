# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The document register: CSV, JSON and W3C PROV-JSON exports (M4).

The PROV-JSON export is checked twice: against the structure rules of the PROV-JSON member
submission (W3C, 2013), written out below, and by parsing it with ``prov``, the reference Python
implementation by one of the submission's authors.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest

from revcite import ManualClock, Registry
from revcite.adapters import MemoryAdapter
from revcite.clock import from_ms
from revcite.export import COLUMNS

from .conftest import DAY, SECOND


@pytest.fixture
def reg(tmp_path: Path, clock: ManualClock) -> Registry:
    """A register with every status: superseded, current, pending, withdrawn, cancelled."""
    registry = Registry.open(tmp_path / "r", clock=clock, switch_delay_ms=2 * SECOND)

    def register(ns: str, doc_id: str, data: bytes, label: str, **kwargs: object) -> None:
        plan = registry.plan(ns, doc_id, data)
        registry.register(plan, data, label=label, confirm=True, **kwargs)  # type: ignore[arg-type]

    register("specs", "SPEC-104", b"a", "Rev.A", created_by="Ada", title="Pump housing")
    clock.advance(DAY)
    register(
        "specs",
        "SPEC-104",
        b"b",
        "Rev.B",
        created_by="Ada",
        approved_by="Grace",
        approved_at=from_ms(clock.now_ms()),
        change_note="Torque 12 -> 14 Nm",
    )
    register("specs", "SPEC-104", b"c", "Rev.C", valid_from=from_ms(clock.now_ms() + 30 * DAY))
    register("specs", "OLD-1", b"old", "1")
    clock.advance(DAY)
    registry.withdraw("specs", "OLD-1")
    register("specs", "PLAN-7", b"p1", "1")
    register("specs", "PLAN-7", b"p2", "2", valid_from=from_ms(clock.now_ms() + 10 * DAY))
    clock.advance(DAY)
    registry.cancel("specs", "PLAN-7", "2")
    register("notes", "memo", b"m", "v1")
    register("notes", "gone", b"g", "v1")
    registry.purge("notes", "gone")
    registry.begin(registry.plan("specs", "SPEC-104", b"d"), b"d", [MemoryAdapter("x")]).abort()
    return registry


def test_csv(reg: Registry) -> None:
    rows = list(csv.DictReader(io.StringIO(reg.register_export("csv"))))
    assert tuple(rows[0]) == COLUMNS
    found = {(row["namespace"], row["doc_id"], row["label"]): row for row in rows}
    assert sorted(found) == [
        ("notes", "memo", "v1"),
        ("specs", "OLD-1", "1"),
        ("specs", "PLAN-7", "1"),
        ("specs", "PLAN-7", "2"),
        ("specs", "SPEC-104", "Rev.A"),
        ("specs", "SPEC-104", "Rev.B"),
        ("specs", "SPEC-104", "Rev.C"),
    ]  # no purged document, no aborted revision
    statuses = {key: row["status"] for key, row in found.items()}
    assert statuses[("specs", "SPEC-104", "Rev.A")] == "superseded"
    assert statuses[("specs", "SPEC-104", "Rev.B")] == "current"
    assert statuses[("specs", "SPEC-104", "Rev.C")] == "pending"
    assert statuses[("specs", "OLD-1", "1")] == "withdrawn"
    assert statuses[("specs", "PLAN-7", "2")] == "cancelled"
    rev_b = found[("specs", "SPEC-104", "Rev.B")]
    assert (rev_b["approved_by"], rev_b["change_note"], rev_b["supersedes"]) == (
        "Grace",
        "Torque 12 -> 14 Nm",
        "1",
    )
    assert rev_b["valid_to"].endswith("Z")  # ends when Rev.C takes effect
    assert found[("notes", "memo", "v1")]["valid_to"] == ""  # open-ended
    assert rev_b["rev_id"].startswith("sha256:")
    only_notes = list(csv.DictReader(io.StringIO(reg.register_export("csv", namespace="notes"))))
    assert [row["doc_id"] for row in only_notes] == ["memo"]


def test_json(reg: Registry) -> None:
    data = json.loads(reg.register_export("json"))
    assert data["registry_id"] == reg.registry_id
    assert data["log_head"] == reg.head()
    assert data["namespace"] is None
    assert len(data["revisions"]) == 7
    assert set(data["revisions"][0]) == set(COLUMNS)
    with pytest.raises(ValueError, match="unknown format"):
        reg.register_export("xml")  # type: ignore[arg-type]


# -- PROV-JSON ------------------------------------------------------------------------------

ELEMENTS = ("entity", "activity", "agent")
RELATIONS: dict[str, tuple[tuple[str, str], ...]] = {
    # relation: (attribute, kind of element it must name), required attributes first
    "wasGeneratedBy": (("prov:entity", "entity"),),
    "wasInvalidatedBy": (("prov:entity", "entity"),),
    "wasDerivedFrom": (("prov:generatedEntity", "entity"), ("prov:usedEntity", "entity")),
    "specializationOf": (("prov:specificEntity", "entity"), ("prov:generalEntity", "entity")),
    "wasAttributedTo": (("prov:entity", "entity"), ("prov:agent", "agent")),
    "wasAssociatedWith": (("prov:activity", "activity"),),
}
OPTIONAL_REFS = {"prov:activity": "activity", "prov:agent": "agent"}
QNAME = re.compile(r"[A-Za-z_][\w.-]*:[\w./#:-]*")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)")


def _check_prov_json(document: Mapping[str, object]) -> list[str]:
    """The structure rules of PROV-JSON that apply to what revcite writes."""
    problems: list[str] = []
    allowed = {"prefix", *ELEMENTS, *RELATIONS}
    problems += [f"unexpected top-level key {key}" for key in document if key not in allowed]
    prefixes = document.get("prefix")
    if not isinstance(prefixes, dict):
        return [*problems, "no prefix map"]
    declared = {*prefixes, "prov", "xsd"}

    def check_qname(value: str, where: str) -> None:
        if not QNAME.fullmatch(value) or value.split(":", 1)[0] not in declared:
            problems.append(f"{where}: {value!r} is not a qualified name with a declared prefix")

    ids: dict[str, set[str]] = {}
    for kind in ELEMENTS:
        section = document.get(kind, {})
        assert isinstance(section, dict)
        ids[kind] = set(section)
        for identifier, attributes in section.items():
            check_qname(identifier, kind)
            if not isinstance(attributes, dict):
                problems.append(f"{identifier}: attributes must be an object")
                continue
            for name, value in attributes.items():
                check_qname(name, f"{identifier} attribute")
                if name in ("prov:startTime", "prov:endTime") and not TIME.fullmatch(str(value)):
                    problems.append(f"{identifier}: {name} is not an xsd:dateTime")
                if isinstance(value, dict):
                    if set(value) != {"$", "type"}:
                        problems.append(f"{identifier}: typed value needs '$' and 'type'")
                    else:
                        check_qname(str(value["type"]), f"{identifier} value type")
    for kind, required in RELATIONS.items():
        section = document.get(kind, {})
        assert isinstance(section, dict)
        for identifier, attributes in section.items():
            if not identifier.startswith("_:"):
                check_qname(identifier, kind)
            for name, element in required:
                if attributes.get(name) not in ids[element]:
                    problems.append(f"{kind} {identifier}: {name} names no declared {element}")
            for name, element in OPTIONAL_REFS.items():
                ref = attributes.get(name)
                if ref is not None and dict(required).get(name) is None and ref not in ids[element]:
                    problems.append(f"{kind} {identifier}: {name} names no declared {element}")
            if "prov:time" in attributes and not TIME.fullmatch(str(attributes["prov:time"])):
                problems.append(f"{kind} {identifier}: prov:time is not an xsd:dateTime")
    return problems


def test_prov_json_structure(reg: Registry) -> None:
    document = json.loads(reg.register_export("prov-json"))
    assert _check_prov_json(document) == []
    entities = document["entity"]
    revisions = {key: value for key, value in entities.items() if key.startswith("revcite:rev-")}
    assert len(revisions) == 7
    labels = {value["prov:label"] for value in revisions.values()}
    assert {"Rev.A", "Rev.B", "Rev.C"} <= labels
    derived = list(document["wasDerivedFrom"].values())
    assert all(item["prov:type"]["$"] == "prov:Revision" for item in derived)
    agents = {value["prov:label"] for value in document["agent"].values()}
    assert agents == {"Ada", "Grace"}
    kinds = {value["prov:type"]["$"] for value in document["activity"].values()}
    assert kinds == {"revcite:Release", "revcite:Withdrawal", "revcite:Cancellation"}
    # Rev.A was invalidated by the release of Rev.B.
    rev_a = next(key for key, value in revisions.items() if value["prov:label"] == "Rev.A")
    invalidated = {
        item["prov:entity"]: item["prov:activity"] for item in document["wasInvalidatedBy"].values()
    }
    assert invalidated[rev_a].startswith("revcite:release-")
    assert invalidated[rev_a].endswith("-2")


def test_prov_json_parses_with_the_reference_implementation(reg: Registry) -> None:
    prov_model = pytest.importorskip("prov.model")
    text = reg.register_export("prov-json")
    parsed = prov_model.ProvDocument.deserialize(content=text, format="json")
    records = parsed.get_records()
    count = dict.fromkeys(("entity", "activity", "agent"), 0)
    for record in records:
        for name in count:
            if record.get_type().localpart.lower() == name:
                count[name] += 1
    document = json.loads(text)
    assert count == {name: len(document[name]) for name in count}
    provn = parsed.get_provn()
    for statement in (
        "wasDerivedFrom(",
        "specializationOf(",
        "wasInvalidatedBy(",
        "wasAssociatedWith(",
    ):
        assert statement in provn
    again = prov_model.ProvDocument.deserialize(
        content=parsed.serialize(format="json"), format="json"
    )
    assert again == parsed


def test_empty_register(tmp_path: Path, clock: ManualClock) -> None:
    registry = Registry.open(tmp_path / "empty", clock=clock)
    assert registry.register_export("csv").splitlines() == [",".join(COLUMNS)]
    document = json.loads(registry.register_export("prov-json"))
    assert set(document) == {"prefix"}
    assert (
        datetime.fromisoformat(
            json.loads(registry.register_export("json"))["exported_at"].replace("Z", "+00:00")
        ).tzinfo
        == UTC
    )
