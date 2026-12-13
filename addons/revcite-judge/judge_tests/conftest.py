# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Re-use revcite's test host (a registry, a memory store and a probe) for the add-on's tests.

No test of the add-on may reach the network: opening a connection fails the test.
"""

from __future__ import annotations

import os
import socket

import pytest
from tests.conftest import clock
from tests.test_links import host

__all__ = ["clock", "host"]


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a test tried to open a connection")

    connect = socket.socket.connect

    def local_only(self: socket.socket, address: tuple[str, int]) -> None:
        if address[0] not in ("127.0.0.1", "::1"):
            refuse()
        connect(self, address)

    # On Windows an asyncio event loop is made with a connection to the same machine.
    monkeypatch.setattr(socket.socket, "connect", local_only if os.name == "nt" else refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
