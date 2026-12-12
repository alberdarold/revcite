# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The append-only, hash-chained audit log (ADR 0001, ADR 0005).

Each event's hash covers its content and the previous event's hash:
``hash = SHA-256(prev_hash || canonical_json(event without hash))``. The first event chains to a
genesis value derived from the registry id. Editing, removing or reordering any event breaks the
chain from that point on. The chain is tamper-evident, not tamper-proof: someone with write access
can rebuild it, which is caught only by comparing the head hash with a copy kept elsewhere.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping

from revcite.hashing import canonical_json
from revcite.model import Event, VerifyReport

__all__ = ["GENESIS_DOMAIN", "event_hash", "genesis_hash", "verify_chain"]

GENESIS_DOMAIN = b"revcite/genesis/v1"


def genesis_hash(registry_id: str) -> str:
    """The value the first event chains to."""
    return hashlib.sha256(GENESIS_DOMAIN + registry_id.encode("utf-8")).hexdigest()


def event_hash(
    prev_hash: str,
    *,
    seq: int,
    at: int,
    actor: str | None,
    type_: str,
    doc_key: str | None,
    rev_seq: int | None,
    body: Mapping[str, object],
) -> str:
    """Hash of one event. Raises ``ValueError`` if ``prev_hash`` is not hexadecimal."""
    material = canonical_json(
        {
            "actor": actor,
            "at": at,
            "body": dict(body),
            "doc_key": doc_key,
            "prev_hash": prev_hash,
            "rev_seq": rev_seq,
            "seq": seq,
            "type": type_,
        }
    )
    return hashlib.sha256(bytes.fromhex(prev_hash) + material).hexdigest()


def verify_chain(
    events: Iterable[Event], genesis: str, expected_head: str | None = None
) -> VerifyReport:
    """Check sequence numbers, links and hashes. Stops at the first broken event."""
    expected_prev = genesis
    expected_seq = 1
    head: str | None = None
    count = 0
    for event in events:
        problem: str | None = None
        if event.seq != expected_seq:
            problem = f"event {event.seq}: expected number {expected_seq} (missing or reordered)"
        elif event.prev_hash != expected_prev:
            problem = f"event {event.seq}: link to the previous event is broken"
        else:
            try:
                recomputed = event_hash(
                    event.prev_hash,
                    seq=event.seq,
                    at=event.at,
                    actor=event.actor,
                    type_=event.type,
                    doc_key=event.doc_key,
                    rev_seq=event.rev_seq,
                    body=event.body,
                )
            except ValueError:
                recomputed = None
            if recomputed != event.hash:
                problem = f"event {event.seq}: content does not match its hash"
        if problem is not None:
            return VerifyReport(
                ok=False, events=count, head=head, problems=(problem,), first_bad_seq=event.seq
            )
        expected_prev = event.hash
        expected_seq += 1
        head = event.hash
        count += 1
    if expected_head is not None and head != expected_head:
        return VerifyReport(
            ok=False,
            events=count,
            head=head,
            problems=("the head differs from the expected head: events were removed or rewritten",),
        )
    return VerifyReport(ok=True, events=count, head=head, problems=())
