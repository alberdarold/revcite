# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta, timezone

import pytest

from revcite.clock import END, MIN_TIME, ManualClock, SystemClock, from_ms, iso, parse_iso, to_ms

from .conftest import T0


def test_round_trip() -> None:
    value = datetime(2025, 4, 30, 12, 0, 0, 123000, tzinfo=UTC)
    assert from_ms(to_ms(value)) == value


def test_offsets_are_honoured() -> None:
    cet = timezone(timedelta(hours=1))
    assert to_ms(datetime(2026, 1, 1, 1, 0, tzinfo=cet)) == T0


def test_naive_datetimes_are_rejected() -> None:
    with pytest.raises(ValueError, match="naive"):
        to_ms(datetime(2026, 1, 1))


def test_dates_before_1970_are_allowed() -> None:
    assert to_ms(datetime(1938, 1, 1, tzinfo=UTC)) < 0


def test_range_is_checked() -> None:
    with pytest.raises(ValueError, match="out of range"):
        from_ms(END + 1)
    with pytest.raises(ValueError, match="out of range"):
        ManualClock(MIN_TIME - 1)


def test_iso_formatting_and_parsing() -> None:
    assert iso(0) == "1970-01-01T00:00:00.000Z"
    assert iso(END) == "END"
    assert parse_iso("2026-01-01T00:00:00Z") == T0
    assert parse_iso("2026-01-01T01:00:00+01:00") == T0
    with pytest.raises(ValueError, match="naive"):
        parse_iso("2026-01-01T00:00:00")


def test_manual_clock() -> None:
    clock = ManualClock(1_000)
    clock.advance(5)
    assert clock.now_ms() == 1_005
    clock.set(10)
    assert clock.now_ms() == 10
    with pytest.raises(ValueError, match="non-negative"):
        clock.advance(-1)


def test_system_clock_reads_the_wall_clock() -> None:
    before = time.time_ns() // 1_000_000
    now = SystemClock().now_ms()
    after = time.time_ns() // 1_000_000
    assert before <= now <= after


def test_sleep_until() -> None:
    clock = SystemClock()
    target = clock.now_ms() + 5
    clock.sleep_until(target)
    assert clock.now_ms() >= target
    manual = ManualClock(1_000)
    manual.sleep_until(500)  # never moves backwards
    assert manual.now_ms() == 1_000
    manual.sleep_until(2_000)
    assert manual.now_ms() == 2_000
