# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Safe replace (ADR 0002): a transaction per new revision and the scheduled switch.

The host writes the units of a new revision with the payload fields from
:meth:`Transaction.unit_payload`; they are invisible. :meth:`Transaction.commit` checks the unit
counts, plans a switch time T slightly in the future, then on every store writes **B** (end the
previous revision at T) and, only after all B writes, **A** (start the new revision at T).
Readers filter with their own clock, so both revisions flip at the same instant T.

If a store fails before the registry confirms the switch, the switch is undone in the opposite
order: first the new revision's units are deleted, then the previous revision's fields are
restored. Two revisions are never visible at once; at worst a document is briefly invisible.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from types import TracebackType
from typing import TYPE_CHECKING, Self

from revcite import filters, validity
from revcite.adapters import Adapter
from revcite.clock import END, MIN_TIME, to_ms
from revcite.errors import (
    HistoryConflict,
    IncompleteWrite,
    InvalidValidity,
    LeaseLost,
    SwitchAborted,
    SwitchIncomplete,
    TransactionClosed,
)
from revcite.model import Revision, SwitchPlan
from revcite.units import (
    CUR_FROM,
    CUR_TO,
    DOC,
    LABEL,
    NS,
    REC_FROM,
    REC_TO,
    REV,
    SEQ,
    STATE,
    UNIT,
    VAL_FROM,
    VAL_TO,
    VAL_TO_PREV,
    VAL_TO_REC,
    Locator,
    UnitPayload,
    unit_id,
)

if TYPE_CHECKING:
    from revcite.registry import Registry

__all__ = ["Hook", "Transaction", "apply_switch", "undo_switch", "units_digest"]

Hook = Callable[[str], None]
"""Called with a step name at each step of the protocol. Tests use it to inject failures."""


def apply_switch(plan: SwitchPlan, adapters: Mapping[str, Adapter], hook: Hook) -> None:
    """Write B on every store, then A on every store. Safe to repeat.

    B ends the predecessor, which belongs to another document when an automatic link continues
    that document (ADR 0007).
    """
    if plan.predecessor is not None and plan.pred_valid_to is not None:
        ending: dict[str, str | int] = {
            VAL_TO: plan.valid_from,
            VAL_TO_REC: plan.switch_at,
            VAL_TO_PREV: plan.pred_valid_to,
            CUR_TO: max(plan.valid_from, plan.switch_at),
        }
        where = filters.revision(plan.predecessor_key, plan.predecessor)
        for name in plan.adapters:
            adapters[name].set_fields(where, ending)
            hook(f"B:{name}")
    finite = plan.valid_to != END
    window = validity.current_window(
        plan.switch_at,
        END,
        plan.valid_from,
        plan.valid_to,
        plan.switch_at if finite else END,
        END,
    )
    starting: dict[str, str | int] = {
        STATE: "ready",
        REC_FROM: plan.switch_at,
        VAL_FROM: plan.valid_from,
        VAL_TO: plan.valid_to,
        VAL_TO_REC: plan.switch_at if finite else END,
        VAL_TO_PREV: END,
        CUR_FROM: window[0],
        CUR_TO: window[1],
    }
    for name in plan.adapters:
        adapters[name].set_fields(filters.writing(plan.doc_key, plan.seq), starting)
        hook(f"A:{name}")


def undo_switch(plan: SwitchPlan, adapters: Mapping[str, Adapter], hook: Hook) -> None:
    """Undo a switch: delete the new revision's units everywhere, then restore the predecessor."""
    for name in plan.adapters:
        adapters[name].delete(filters.revision(plan.doc_key, plan.seq))
        hook(f"undo-A:{name}")
    if (
        plan.predecessor is not None
        and plan.pred_valid_to is not None
        and plan.pred_valid_to_recorded_at is not None
        and plan.pred_valid_to_prev is not None
    ):
        restore: dict[str, str | int] = {
            VAL_TO: plan.pred_valid_to,
            VAL_TO_REC: plan.pred_valid_to_recorded_at,
            VAL_TO_PREV: plan.pred_valid_to_prev,
            CUR_TO: validity.current_window(
                MIN_TIME,
                END,
                MIN_TIME,
                plan.pred_valid_to,
                plan.pred_valid_to_recorded_at,
                plan.pred_valid_to_prev,
            )[1],
        }
        where = filters.revision(plan.predecessor_key, plan.predecessor)
        for name in plan.adapters:
            adapters[name].set_fields(where, restore)
            hook(f"undo-B:{name}")


def units_digest(rows: Sequence[tuple[str, int, str, str, str, str | None]]) -> str | None:
    """A digest of exactly which units a revision holds (store, id, hash), or ``None`` if empty."""
    if not rows:
        return None
    lines = sorted(
        f"{backend}:{uid}:{unit_hash or ''}" for _, _, backend, uid, _, unit_hash in rows
    )
    return "sha256:" + hashlib.sha256("\n".join(lines).encode()).hexdigest()


class Transaction:
    """One new revision being written. Created by :meth:`revcite.Registry.begin`.

    Use it as a context manager: leaving the block without ``commit()`` aborts the revision.
    """

    def __init__(
        self,
        registry: Registry,
        *,
        namespace: str,
        doc_id: str,
        doc_key: str,
        seq: int,
        rev_id: str,
        label: str | None,
        adapters: Sequence[Adapter],
        owner: str,
        actor: str | None,
        linked: str | None = None,
    ) -> None:
        """Use :meth:`revcite.Registry.begin` instead."""
        self._registry = registry
        self._namespace = namespace
        self._doc_id = doc_id
        self._doc_key = doc_key
        self._seq = seq
        self._rev_id = rev_id
        self._label = label
        self._adapters = {adapter.name: adapter for adapter in adapters}
        self._owner = owner
        self._actor = actor
        self._units: dict[tuple[str, str], tuple[Locator, str | None]] = {}
        self._closed = False
        self._linked = linked

    @property
    def namespace(self) -> str:
        """The document's namespace."""
        return self._namespace

    @property
    def doc_id(self) -> str:
        """The document id."""
        return self._doc_id

    @property
    def doc_key(self) -> str:
        """The document's internal key (``rc_doc`` in payloads)."""
        return self._doc_key

    @property
    def seq(self) -> int:
        """The new revision's number."""
        return self._seq

    @property
    def closed(self) -> bool:
        """True after commit or abort."""
        return self._closed

    def unit_payload(
        self, locator: Locator, *, unit_hash: str | None = None, backend: str | None = None
    ) -> UnitPayload:
        """Point id and payload fields for one unit. Write the unit with both, then commit.

        ``backend`` names the store the unit goes to; it may be left out when the transaction
        has a single store. ``unit_hash`` is the hash of the unit's content (used later by the
        change layer and the citation check). Asking twice for the same unit is harmless.
        """
        self._check_open()
        if backend is None:
            if len(self._adapters) != 1:
                raise ValueError("several stores: pass backend=<store name>")
            backend = next(iter(self._adapters))
        if backend not in self._adapters:
            raise ValueError(f"unknown store {backend!r}; known: {sorted(self._adapters)}")
        uid = unit_id(self._doc_key, self._seq, locator)
        self._units[(backend, uid)] = (locator, unit_hash)
        fields: dict[str, str | int] = {
            NS: self._namespace,
            DOC: self._doc_key,
            SEQ: self._seq,
            REV: self._rev_id,
            STATE: "writing",
            REC_FROM: END,
            REC_TO: END,
            VAL_FROM: END,
            VAL_TO: END,
            VAL_TO_REC: END,
            VAL_TO_PREV: END,
            CUR_FROM: END,
            CUR_TO: END,
        }
        if self._label is not None:
            fields[LABEL] = self._label
        if unit_hash is not None:
            fields[UNIT] = unit_hash
        return UnitPayload(unit_id=uid, backend=backend, locator=locator, fields=fields)

    def expected_units(self) -> dict[str, int]:
        """Number of distinct units prepared per store."""
        counts = dict.fromkeys(self._adapters, 0)
        for backend, _ in self._units:
            counts[backend] += 1
        return counts

    def commit(
        self,
        *,
        wait: bool = True,
        approved_by: str | None = None,
        approved_at: datetime | None = None,
    ) -> Revision:
        """Check the units, then switch to the new revision at a time T slightly ahead.

        With ``wait`` (the default) this returns once T has passed, so the caller sees its own
        write. Raises :class:`~revcite.errors.IncompleteWrite` when a store does not hold
        exactly the prepared units (the revision is then aborted), and
        :class:`~revcite.errors.SwitchAborted` when a store fails during the switch (the switch
        is undone and the previous revision stays live).
        """
        self._check_open()
        registry = self._registry
        hook = registry._hook
        try:
            registry._check_lease(self._doc_key, self._owner, self._seq)
        except LeaseLost:
            self._closed = True
            raise
        expected = self.expected_units()
        for name, adapter in self._adapters.items():
            found = adapter.count(filters.writing(self._doc_key, self._seq))
            if found != expected[name]:
                self.abort(reason=f"incomplete write in {name}: {found} of {expected[name]} units")
                raise IncompleteWrite(
                    f"store {name!r} holds {found} units of revision {self._seq}, "
                    f"expected {expected[name]}; the revision was aborted"
                )
        hook("verified")
        rows = [
            (self._doc_key, self._seq, backend, uid, locator.canonical(), unit_hash)
            for (backend, uid), (locator, unit_hash) in sorted(self._units.items())
        ]
        try:
            plan = registry._plan_switch(
                doc_key=self._doc_key,
                seq=self._seq,
                owner=self._owner,
                adapters=self._adapters,
                units=expected,
                unit_rows=rows,
                approved_by=approved_by,
                approved_at=to_ms(approved_at) if approved_at is not None else None,
                actor=self._actor,
            )
        except (HistoryConflict, InvalidValidity) as exc:
            self.abort(reason=f"cannot release: {exc}")
            raise
        except LeaseLost:
            self._closed = True
            raise
        hook("planned")
        try:
            apply_switch(plan, self._adapters, hook)
        except Exception as exc:
            self._closed = True
            try:
                registry._mark_undoing(plan)
                undo_switch(plan, self._adapters, hook)
            except Exception as undo_exc:
                raise SwitchIncomplete(
                    f"the switch of revision {self._seq} failed ({exc}) and could not be undone "
                    f"({undo_exc}); run recover()"
                ) from exc
            registry._abort_revision(
                self._doc_key, self._seq, reason=f"switch failed: {exc}", actor=self._actor
            )
            raise SwitchAborted(
                f"a store failed during the switch of revision {self._seq}: {exc}; the switch "
                "was undone and the previous revision stays live"
            ) from exc
        hook("applied")
        revision = registry._confirm_switch(plan, actor=self._actor)
        self._closed = True
        hook("confirmed")
        registry._finish_switch(plan, self._adapters, owner=self._owner, wait=wait)
        return revision

    def abort(self, reason: str = "aborted by the caller") -> None:
        """Give up this revision: delete its units (best effort) and record the abort."""
        if self._closed:
            return
        self._closed = True
        for adapter in self._adapters.values():
            try:
                adapter.delete(filters.writing(self._doc_key, self._seq))
            except Exception:  # noqa: S112 - recover() deletes leftovers later
                continue
        self._registry._abort_revision(self._doc_key, self._seq, reason=reason, actor=self._actor)

    @property
    def linked(self) -> str | None:
        """Key of the older document an automatic link will end at the switch, if any."""
        return self._linked

    def renew(self, lease_ms: int | None = None) -> None:
        """Extend the lease on the document (for long ingestions)."""
        self._check_open()
        self._registry._renew_lease(self._doc_key, self._owner, lease_ms)

    def _check_open(self) -> None:
        if self._closed:
            raise TransactionClosed(f"revision {self._seq} was already committed or aborted")

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is not None and not issubclass(exc_type, Exception):
            return  # KeyboardInterrupt, shutdown, simulated crash: leave it to recover()
        if not self._closed:
            self.abort(reason="not committed" if exc is None else f"error: {exc}")
