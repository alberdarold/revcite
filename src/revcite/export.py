# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The document register: CSV, JSON and W3C PROV-JSON exports (M4).

One row per revision of every live document: identity, label, status, dates, content id,
approval and index state. Revisions still being written, and aborted ones, are left out.

The PROV-JSON form follows the W3C PROV-JSON member submission (2013). Documents and
revisions are entities; a revision is a specialization of its document and a revision
(``prov:Revision``) of its predecessor. Releases, withdrawals and cancellations are
activities, and creators and approvers are agents.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Callable, Mapping, Sequence

from revcite.clock import END, iso
from revcite.model import Document, Revision, State, Status

__all__ = ["COLUMNS", "register_rows", "to_csv", "to_json", "to_prov_json"]

COLUMNS = (
    "namespace",
    "doc_id",
    "doc_number",
    "title",
    "seq",
    "label",
    "status",
    "valid_from",
    "valid_to",
    "valid_to_reason",
    "recorded_at",
    "retired_at",
    "supersedes",
    "rev_id",
    "size",
    "mime",
    "approved_by",
    "approved_at",
    "created_by",
    "created_at",
    "change_note",
    "source_uri",
    "unit_count",
    "index_state",
    "blob_present",
)
"""The register's columns, in order."""


def _time(ms: int | None) -> str | None:
    return None if ms is None or ms >= END else iso(ms)


def register_rows(
    entries: Sequence[tuple[Document, Sequence[Revision]]], now: int
) -> list[dict[str, object]]:
    """One row per revision that exists in the register (not being written, not aborted)."""
    rows: list[dict[str, object]] = []
    for document, revisions in entries:
        for rev in revisions:
            if rev.state != State.READY:
                continue
            rows.append(
                {
                    "namespace": document.namespace,
                    "doc_id": document.doc_id,
                    "doc_number": document.doc_number,
                    "title": document.title,
                    "seq": rev.seq,
                    "label": rev.label,
                    "status": rev.status(now).value,
                    "valid_from": _time(rev.valid_from),
                    "valid_to": _time(validity_end(rev, now)),
                    "valid_to_reason": rev.valid_to_reason
                    if validity_end(rev, now) < END
                    else None,
                    "recorded_at": _time(rev.recorded_at),
                    "retired_at": _time(rev.retired_at),
                    "supersedes": rev.supersedes,
                    "rev_id": rev.rev_id,
                    "size": rev.size,
                    "mime": rev.mime,
                    "approved_by": rev.approved_by,
                    "approved_at": _time(rev.approved_at),
                    "created_by": rev.created_by,
                    "created_at": _time(rev.created_at),
                    "change_note": rev.change_note,
                    "source_uri": rev.source_uri,
                    "unit_count": rev.unit_count,
                    "index_state": rev.index_state.value,
                    "blob_present": rev.blob_present,
                }
            )
    return rows


def validity_end(rev: Revision, now: int) -> int:
    """The end of validity as known now (a scheduled change counts once it takes effect)."""
    return rev.valid_to if rev.valid_to_recorded_at <= now else rev.valid_to_prev


def to_csv(rows: Sequence[Mapping[str, object]]) -> str:
    """The register as CSV with a header row; empty cells for missing values."""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: "" if value is None else value for key, value in row.items()})
    return out.getvalue()


def to_json(meta: Mapping[str, object], rows: Sequence[Mapping[str, object]]) -> str:
    """The register as one JSON object: the registry's identity, then the revisions."""
    return json.dumps({**meta, "revisions": list(rows)}, indent=2, ensure_ascii=False) + "\n"


def to_prov_json(
    registry_id: str,
    entries: Sequence[tuple[Document, Sequence[Revision]]],
    now: int,
) -> str:
    """The register's provenance as a W3C PROV-JSON document."""
    doc: dict[str, dict[str, object]] = {
        "prefix": {
            "revcite": f"urn:revcite:{registry_id}:",
            "xsd": "http://www.w3.org/2001/XMLSchema#",
            "prov": "http://www.w3.org/ns/prov#",
        },
        "entity": {},
        "activity": {},
        "agent": {},
        "specializationOf": {},
        "wasGeneratedBy": {},
        "wasDerivedFrom": {},
        "wasInvalidatedBy": {},
        "wasAttributedTo": {},
        "wasAssociatedWith": {},
    }
    counter = {"n": 0}

    def relation(kind: str, attributes: dict[str, object]) -> None:
        counter["n"] += 1
        doc[kind][f"_:{kind}{counter['n']}"] = attributes

    def agent(name: str) -> str:
        key = f"revcite:agent-{hashlib.sha256(name.encode()).hexdigest()[:16]}"
        doc["agent"][key] = {
            "prov:label": name,
            "prov:type": {"$": "prov:Person", "type": "prov:QUALIFIED_NAME"},
        }
        return key

    for document, revisions in entries:
        doc_ref = f"revcite:doc-{document.doc_key}"
        doc["entity"][doc_ref] = _attributes(
            {
                "prov:type": {"$": "revcite:Document", "type": "prov:QUALIFIED_NAME"},
                "prov:label": f"{document.namespace}/{document.doc_id}",
                "revcite:namespace": document.namespace,
                "revcite:doc_id": document.doc_id,
                "revcite:doc_number": document.doc_number,
                "revcite:title": document.title,
            }
        )
        for rev in revisions:
            if rev.state != State.READY or rev.recorded_at >= END:
                continue
            ref = f"revcite:rev-{document.doc_key}-{rev.seq}"
            status = rev.status(now)
            doc["entity"][ref] = _attributes(
                {
                    "prov:type": {"$": "revcite:Revision", "type": "prov:QUALIFIED_NAME"},
                    "prov:label": rev.label or f"revision {rev.seq}",
                    "revcite:seq": rev.seq,
                    "revcite:status": status.value,
                    "revcite:valid_from": _typed_time(rev.valid_from),
                    "revcite:valid_to": _typed_time(validity_end(rev, now)),
                    "revcite:content_id": rev.rev_id,
                }
            )
            relation(
                "specializationOf", {"prov:specificEntity": ref, "prov:generalEntity": doc_ref}
            )
            release = f"revcite:release-{document.doc_key}-{rev.seq}"
            doc["activity"][release] = {
                "prov:type": {"$": "revcite:Release", "type": "prov:QUALIFIED_NAME"},
                "prov:startTime": iso(rev.recorded_at),
                "prov:endTime": iso(rev.recorded_at),
            }
            relation(
                "wasGeneratedBy",
                {"prov:entity": ref, "prov:activity": release, "prov:time": iso(rev.recorded_at)},
            )
            if rev.supersedes is not None:
                relation(
                    "wasDerivedFrom",
                    {
                        "prov:generatedEntity": ref,
                        "prov:usedEntity": f"revcite:rev-{document.doc_key}-{rev.supersedes}",
                        "prov:activity": release,
                        "prov:type": {"$": "prov:Revision", "type": "prov:QUALIFIED_NAME"},
                    },
                )
            if rev.created_by:
                relation(
                    "wasAttributedTo", {"prov:entity": ref, "prov:agent": agent(rev.created_by)}
                )
            if rev.approved_by:
                relation(
                    "wasAssociatedWith",
                    {
                        "prov:activity": release,
                        "prov:agent": agent(rev.approved_by),
                        "prov:role": {"$": "revcite:approver", "type": "prov:QUALIFIED_NAME"},
                    },
                )
            successor = next(
                (other.seq for other in revisions if other.supersedes == rev.seq), None
            )
            _invalidation(doc, relation, document, rev, status, now, successor)
    for kind in [key for key, value in doc.items() if not value]:
        del doc[kind]
    return json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


Relation = Callable[[str, dict[str, object]], None]


def _invalidation(
    doc: dict[str, dict[str, object]],
    relation: Relation,
    document: Document,
    rev: Revision,
    status: Status,
    now: int,
    successor: int | None,
) -> None:
    """How a revision stopped being valid: superseded (by its successor's release), withdrawn
    or cancelled."""
    key = document.doc_key
    if status == Status.CANCELLED or rev.retired_at <= now:
        activity, kind, when = (
            f"revcite:cancellation-{key}-{rev.seq}",
            "revcite:Cancellation",
            rev.retired_at,
        )
    else:
        when = validity_end(rev, now)
        if when > now:
            return
        if rev.valid_to_reason == "withdrawn":
            activity, kind = f"revcite:withdrawal-{key}-{rev.seq}", "revcite:Withdrawal"
        elif successor is not None:
            activity, kind = f"revcite:release-{key}-{successor}", ""
        else:
            activity, kind = f"revcite:supersession-{key}-{rev.seq}", "revcite:Supersession"
    if kind:
        doc["activity"][activity] = {
            "prov:type": {"$": kind, "type": "prov:QUALIFIED_NAME"},
            "prov:startTime": iso(when),
            "prov:endTime": iso(when),
        }
    relation(
        "wasInvalidatedBy",
        {
            "prov:entity": f"revcite:rev-{document.doc_key}-{rev.seq}",
            "prov:activity": activity,
            "prov:time": iso(when),
        },
    )


def _typed_time(ms: int) -> dict[str, str] | None:
    if ms >= END:
        return None
    return {"$": iso(ms), "type": "xsd:dateTime"}


def _attributes(values: Mapping[str, object]) -> dict[str, object]:
    """Leave out missing values (PROV has no null)."""
    return {key: value for key, value in values.items() if value is not None}
