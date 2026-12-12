# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""What the event log implies about the links table, for ``Registry.verify_log(deep=True)``.

Links decide which document is in force, so an edit of the table must show. The replay follows
the same events the registry writes. Link events written before schema version 5 have no
``origin`` in their body: for those, the origin is derived as the migration derived it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from revcite.deciding import LinkDecisionRecord
from revcite.model import Event, Link, LinkOrigin
from revcite.validity import TimeChange

__all__ = ["LinkReplay", "decision_problems", "link_problems"]

_VOID = ("aborted", "purged")
"""Reasons of links that nobody decided: one of their documents went away."""
_ENDS = ("valid_to", "valid_to_recorded_at", "valid_to_prev", "valid_to_reason")


class LinkReplay:
    """Folds the events into one expected row per link."""

    def __init__(self) -> None:
        self.links: dict[str, dict[str, object]] = {}
        self.decisions: dict[str, dict[str, object]] = {}
        self._applying: dict[str, tuple[object, object]] = {}

    def feed(self, event: Event, revisions: Mapping[tuple[str, int], Mapping[str, object]]) -> None:
        """Apply one event. ``revisions`` is the state just before it."""
        body = event.body
        if event.type == "link.created":
            self._created(event)
        elif event.type in ("rev.released", "rev.registered"):
            self._ended(event, revisions)
        elif event.type == "rev.linked":
            self._applying[str(body.get("link_id"))] = _changed(event, revisions)
        elif event.type == "doc.purged":
            self._purged(event.doc_key)
        elif event.type == "link.decided":
            self.decisions[str(body.get("decision_id"))] = {
                **body,
                "decided_at": event.at,
                "actor": event.actor,
                "applied": False,
            }
        elif event.type.startswith("link."):
            link = self.links.get(str(body.get("link_id")), {})
            if event.type in ("link.confirmed", "link.auto"):
                before, after = self._applying.get(str(body.get("link_id")), (None, None))
                state = "auto" if event.type == "link.auto" else "confirmed"
                link.update(
                    state=state, older_seq=body.get("older_seq"), before=before, after=after
                )
            elif event.type == "link.reopened":
                link.update(state="pending", reason=None)
            else:
                link.update(state="rejected", reason=body.get("reason"))
            _decided(link, event)
            if body.get("decision_id") in self.decisions:
                self.decisions[str(body["decision_id"])]["applied"] = True

    def _purged(self, doc_key: str | None) -> None:
        touched = {
            link_id
            for link_id, link in self.links.items()
            if doc_key in (link["newer_key"], link["older_key"])
        }
        for link_id in touched:
            self.links[link_id]["candidate"] = None
        self.decisions = {
            key: row for key, row in self.decisions.items() if row["link_id"] not in touched
        }

    def _created(self, event: Event) -> None:
        body = event.body
        automatic = body.get("state") == "auto"
        self.links[str(body.get("link_id"))] = {
            "newer_key": body.get("newer"),
            "older_key": body.get("older"),
            "state": body.get("state"),
            "created_at": event.at,
            "decided_at": None,
            "decided_by": None,
            "reason": None,
            "detector": body.get("detector"),
            "older_seq": None,
            "origin": LinkOrigin.RULE.value if automatic else None,
            "before": None,
            "after": None,
            "candidate": body.get("candidate"),
        }

    def _ended(
        self, event: Event, revisions: Mapping[tuple[str, int], Mapping[str, object]]
    ) -> None:
        """A release that ended another document's revision put an automatic link into effect."""
        ended = event.body.get("ended")
        if not isinstance(ended, Mapping) or not ended.get("doc_key"):
            return
        for link in self.links.values():
            if (
                link["newer_key"] == event.doc_key
                and link["older_key"] == ended["doc_key"]
                and link["state"] == "auto"
                and link["older_seq"] is None
            ):
                old = revisions.get((str(ended["doc_key"]), int(str(ended.get("seq")))), {})
                before = _time_fields(ended.get("seq"), old)
                after = {**before, **{name: ended.get(name) for name in _ENDS}}
                link.update(older_seq=ended.get("seq"), before=before, after=after)


def _decided(link: dict[str, object], event: Event) -> None:
    """Who decided, and when."""
    body = event.body
    if event.type == "link.reopened":
        link.update(decided_at=None, decided_by=None, origin=None)
        return
    link["decided_at"] = event.at
    if "origin" in body:
        link["origin"] = body["origin"]
        link["decided_by"] = {
            LinkOrigin.PERSON.value: event.actor,
            LinkOrigin.MODEL.value: body.get("decider"),
        }.get(str(body["origin"]))
        return
    # An event from before schema version 5.
    void = event.type == "link.rejected" and body.get("reason") in _VOID
    link["origin"] = None if void else LinkOrigin.PERSON.value
    if void:
        # A reviewer may have used the same word as a reason, which the event does not tell.
        link.pop("decided_by", None)
    elif event.actor is not None:
        link["decided_by"] = event.actor


def _time_fields(seq: object, revision: Mapping[str, object]) -> dict[str, object]:
    return {"seq": seq, **{name: revision.get(name) for name in (*_ENDS, "retired_at")}}


def _changed(
    event: Event, revisions: Mapping[tuple[str, int], Mapping[str, object]]
) -> tuple[object, object]:
    """The older revision's values before and after a link operation."""
    changes = event.body.get("changes")
    after = changes[0] if isinstance(changes, list) and changes else None
    seq = event.body.get("seq")
    before = _time_fields(seq, revisions.get((str(event.doc_key), int(str(seq))), {}))
    return before, after


def link_problems(
    expected: Mapping[str, Mapping[str, object]],
    stored: Sequence[tuple[Link, TimeChange | None, TimeChange | None]],
    namespaces: Mapping[str, object],
) -> list[str]:
    """Compare the links table with the replayed one. ``namespaces`` is per document key."""
    problems: list[str] = []
    for link, before, after in stored:
        where = f"link {link.link_id}"
        row = expected.get(link.link_id)
        if row is None:
            problems.append(f"{where}: no creation event in the log")
            continue
        found: dict[str, object] = {
            "newer_key": link.newer_key,
            "older_key": link.older_key,
            "state": link.state.value,
            "created_at": link.created_at,
            "decided_at": link.decided_at,
            "decided_by": link.decided_by,
            "reason": link.reason,
            "detector": link.detector,
            "older_seq": link.older_seq,
            "origin": None if link.origin is None else link.origin.value,
            "before": None if before is None else before.to_dict(),
            "after": None if after is None else after.to_dict(),
        }
        problems.extend(
            f"{where}: {name} does not match the log"
            for name, value in found.items()
            if name in row and row[name] != value
        )
        if namespaces.get(link.newer_key) != link.namespace:
            problems.append(f"{where}: namespace does not match the log")
        if not _same_evidence(row.get("candidate"), link):
            problems.append(f"{where}: evidence does not match the log")
    problems.extend(
        f"link {link_id}: in the log but missing from the table"
        for link_id in sorted(expected.keys() - {link.link_id for link, _, _ in stored})
    )
    return problems


def decision_problems(
    expected: Mapping[str, Mapping[str, object]], stored: Sequence[LinkDecisionRecord]
) -> list[str]:
    """Compare the stored decisions with the replayed ones."""
    found = {record.decision_id: record.to_dict() for record in stored}
    return [
        f"decision {key}: "
        + ("does not match the log" if key in found else "in the log but missing from the table")
        if key in expected
        else f"decision {key}: not in the log"
        for key in sorted(expected.keys() | found.keys())
        if expected.get(key) != found.get(key)
    ]


def _same_evidence(logged: object, link: Link) -> bool:
    """Whether the stored evidence agrees with the content-free form in the log."""
    candidate = (link.evidence or {}).get("candidate")
    if not isinstance(logged, Mapping):
        return candidate is None
    return isinstance(candidate, Mapping) and all(
        candidate.get(name) == value for name, value in logged.items() if name != "doc_key"
    )
