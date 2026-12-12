# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Re-use revcite's test host (a registry, a memory store and a probe) for the add-on's tests.

No test of the add-on may reach the network: opening a connection fails the test.
"""

from __future__ import annotations

import socket

import pytest
from tests.conftest import clock
from tests.test_links import host

__all__ = ["clock", "host"]


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a test tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
