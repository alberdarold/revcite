# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Exceptions raised by revcite. All inherit from :class:`RevciteError`."""

from __future__ import annotations

__all__ = [
    "BlobError",
    "ClockError",
    "ConfirmationRequired",
    "DecisionRefused",
    "DuplicateLabel",
    "HistoryConflict",
    "IdenticalRevision",
    "IncompleteWrite",
    "InvalidValidity",
    "LeaseLost",
    "PlanMismatch",
    "ReplaceInProgress",
    "RevciteError",
    "SchemaError",
    "SharedContent",
    "StaleDecision",
    "StalePlan",
    "SwitchAborted",
    "SwitchIncomplete",
    "TransactionClosed",
]


class RevciteError(Exception):
    """Base class for every error raised by revcite."""


class SchemaError(RevciteError):
    """The registry was created by an incompatible version of revcite."""


class BlobError(RevciteError):
    """An original file is missing from the blob store or does not match its identifier."""


class ConfirmationRequired(RevciteError):
    """The plan needs an explicit decision by the caller: pass ``confirm=True``."""


class StalePlan(RevciteError):
    """The registry changed after the plan was made. Plan again."""


class PlanMismatch(RevciteError):
    """The bytes given to ``register()`` differ from the bytes that were planned."""


class DuplicateLabel(RevciteError):
    """Another revision of the same document already uses this label."""


class HistoryConflict(RevciteError):
    """The change would move a validity boundary that has already passed (ADR 0003)."""


class InvalidValidity(RevciteError):
    """The requested validity period is impossible, for example empty."""


class ClockError(RevciteError):
    """The clock is behind the last recorded event by more than the tolerated amount."""


class IdenticalRevision(RevciteError):
    """The file is identical to the current revision; there is nothing to replace."""


class ReplaceInProgress(RevciteError):
    """Another replace of the same document holds the lease (ADR 0002)."""


class LeaseLost(RevciteError):
    """This transaction's lease expired and another writer took the document over."""


class TransactionClosed(RevciteError):
    """The transaction was already committed or aborted."""


class IncompleteWrite(RevciteError):
    """A backend holds a different number of units than were prepared. The revision was aborted."""


class SwitchAborted(RevciteError):
    """A backend failed during the switch. The switch was undone; the previous revision is live."""


class SwitchIncomplete(RevciteError):
    """A backend failed during the switch and the undo failed too. Run ``recover()``."""


class SharedContent(RevciteError):
    """Another document holds the same original file, so a purge could not remove it."""

    def __init__(
        self,
        message: str,
        *,
        documents: tuple[tuple[str, str], ...] = (),
        rev_ids: tuple[str, ...] = (),
    ) -> None:
        """Keep the details as fields, not only in the message."""
        super().__init__(message)
        self.documents = documents
        """The other live documents that hold the file: ``(namespace, doc_id)`` pairs."""
        self.rev_ids = rev_ids
        """The shared original files' content ids (the blocked files)."""


class StaleDecision(RevciteError):
    """The pair changed after it was judged, or was decided meanwhile. Judge it again."""


class DecisionRefused(RevciteError):
    """Facts in the registry forbid the link, whatever the decider says (ADR 0010)."""

    def __init__(self, message: str, *, blockers: tuple[str, ...] = ()) -> None:
        """Keep the blockers as a field, not only in the message."""
        super().__init__(message)
        self.blockers = blockers
        """The reasons, see :func:`revcite.deciding.blockers`."""
