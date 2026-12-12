# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Time in revcite: UTC milliseconds since the Unix epoch, the END sentinel, and clocks.

Every instant is stored as an integer number of milliseconds (UTC). Intervals are half-open:
``[start, end)``. ``END`` marks an open end.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Protocol

__all__ = [
    "END",
    "EPOCH",
    "MIN_TIME",
    "Clock",
    "ManualClock",
    "SystemClock",
    "from_ms",
    "iso",
    "parse_iso",
    "to_ms",
]

END: int = 253_402_300_799_999
"""Open-ended upper bound: 9999-12-31T23:59:59.999Z in milliseconds."""

MIN_TIME: int = -62_135_596_800_000
"""Earliest representable instant: 0001-01-01T00:00:00Z in milliseconds."""

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MS = timedelta(milliseconds=1)


class Clock(Protocol):
    """Anything that can tell the current time in UTC milliseconds, and wait for a time."""

    def now_ms(self) -> int:
        """Return the current time in milliseconds since the Unix epoch (UTC)."""
        ...

    def sleep_until(self, ms: int) -> None:
        """Return once the clock reads ``ms`` or later."""
        ...


class SystemClock:
    """The machine's wall clock. Keep it synchronised (NTP)."""

    def now_ms(self) -> int:
        """Return the current wall-clock time in milliseconds."""
        return time.time_ns() // 1_000_000

    def sleep_until(self, ms: int) -> None:
        """Sleep until the wall clock reaches ``ms``."""
        while (remaining := ms - self.now_ms()) > 0:
            time.sleep(remaining / 1000)


class ManualClock:
    """A clock that moves only when told to; for tests and simulations."""

    def __init__(self, start_ms: int = 1_767_225_600_000) -> None:
        """Start at ``start_ms`` (default: 2026-01-01T00:00:00Z)."""
        self._now = _check(start_ms)

    def now_ms(self) -> int:
        """Return the clock's current time."""
        return self._now

    def set(self, ms: int) -> None:
        """Jump to ``ms``, forwards or backwards."""
        self._now = _check(ms)

    def advance(self, ms: int) -> None:
        """Move forwards by ``ms`` milliseconds (must not be negative)."""
        if ms < 0:
            raise ValueError("advance() takes a non-negative number of milliseconds")
        self._now = _check(self._now + ms)

    def sleep_until(self, ms: int) -> None:
        """Jump forwards to ``ms`` if the clock is earlier (never moves backwards)."""
        if ms > self._now:
            self._now = _check(ms)


def _check(ms: int) -> int:
    if not MIN_TIME <= ms <= END:
        raise ValueError(f"time out of range: {ms}")
    return ms


def to_ms(value: datetime) -> int:
    """Convert a timezone-aware datetime to UTC milliseconds. Naive datetimes are rejected."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime: pass a timezone-aware datetime (for example tzinfo=UTC)")
    return _check((value - EPOCH) // _MS)


def from_ms(ms: int) -> datetime:
    """Convert UTC milliseconds to a timezone-aware datetime in UTC."""
    return EPOCH + _check(ms) * _MS


def iso(ms: int) -> str:
    """Format as ISO 8601 UTC with milliseconds, or ``"END"`` for the open-ended sentinel."""
    if ms >= END:
        return "END"
    return from_ms(ms).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(text: str) -> int:
    """Parse an ISO 8601 timestamp that carries an offset or ``Z`` into UTC milliseconds."""
    return to_ms(datetime.fromisoformat(text))
