# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from revcite import ManualClock, Registry

T0 = 1_767_225_600_000
"""2026-01-01T00:00:00Z, the default start of ManualClock."""
SECOND = 1_000
DAY = 86_400_000


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(T0)


@pytest.fixture
def registry(tmp_path: Path, clock: ManualClock) -> Iterator[Registry]:
    with Registry.open(tmp_path / "registry", clock=clock) as reg:
        yield reg
