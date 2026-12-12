# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""One small contract for any model: a question in, a short answer out (ADR 0011).

A :class:`Model` has a name, says whether a question leaves this machine (``egress``), and answers
one question at a time. :class:`FunctionModel` wraps a function the host already has, sync or
async; :mod:`revcite_judge.providers` builds models of known vendors.

A model that cannot answer raises :class:`ModelError`. Its message names the model, the kind of
error and the HTTP status, and never the question, the answer or a credential: vendors' own error
texts can quote the request.
"""

from __future__ import annotations

import asyncio
import inspect
import re
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Protocol

__all__ = ["FunctionModel", "Model", "ModelError", "Reply", "SettingsError", "failure"]

_RETRY_STATUS = frozenset({408, 409, 425, 429})
_PAIR_STATUS = frozenset({400, 413, 422})
_PASSING = frozenset(
    {"APIConnectionError", "TransportError", "TimeoutException", "TimeoutError", "ConnectionError"}
)
_SETUP = frozenset({"CredentialsError", "GoogleAuthError", "WorkloadIdentityError", "ImportError"})


@dataclass(frozen=True, slots=True)
class Reply:
    """A model's answer to one question."""

    text: str
    confidence: float | None = None
    """Probability of the answer in [0, 1], or ``None`` when the model does not tell."""
    input_tokens: int | None = None
    output_tokens: int | None = None


class Model(Protocol):
    """Anything that answers a question."""

    @property
    def name(self) -> str:
        """Kept with every decision. Name the exact model version."""
        ...

    @property
    def egress(self) -> bool:
        """Whether the question leaves this machine."""
        ...

    def ask(self, question: str) -> Reply:
        """Answer one question, or raise :class:`ModelError`."""
        ...


class ModelError(Exception):
    """A model gave no answer. The message holds no document text and no credential."""

    def __init__(self, message: str, *, transient: bool = False, setup: bool = False) -> None:
        super().__init__(message)
        self.transient = transient
        """Asking again may help: a timeout, a rate limit, a server error."""
        self.setup = setup
        """No question will work: a missing credential, no access, an unknown model."""


class SettingsError(ValueError):
    """A setting is wrong. The message names the setting, never a credential."""


def failure(model: str, error: BaseException) -> ModelError:
    """Describe any error of a model without its text.

    Raise the result *after* the ``except`` block, so that the original error, which may quote
    the question, is not chained to it.
    """
    status = next(
        (
            value
            for value in (getattr(error, "status_code", None), getattr(error, "code", None))
            if isinstance(value, int) and not isinstance(value, bool)
        ),
        None,
    )
    kinds = {cls.__name__ for cls in type(error).__mro__}
    shown = type(error).__name__ + ("" if status is None else f", HTTP {status}")
    if status is not None:
        transient = status in _RETRY_STATUS or status >= 500
        setup = not transient and status >= 400 and status not in _PAIR_STATUS
    else:
        transient = bool(kinds & _PASSING)
        setup = not transient and bool(kinds & _SETUP)
    return ModelError(f"{model}: no answer ({shown})", transient=transient, setup=setup)


class FunctionModel:
    """A function of the host as a :class:`Model`.

    ``function(question)`` returns a string or a :class:`Reply`, directly or as an awaitable.
    ``egress`` says whether it sends the question to another machine. revcite cannot check that,
    so a function that does not say counts as one that does.

    Awaitables all run on one event loop in a thread of its own, so an async client keeps its
    connections, and the host may call from inside a running loop.
    """

    def __init__(
        self,
        function: Callable[[str], str | Reply | Awaitable[str | Reply]],
        *,
        name: str,
        egress: bool = True,
    ) -> None:
        if not re.search(r"\S", name):
            raise ValueError("a function needs a name: it is kept with every decision")
        self._function = function
        self._name = name
        self._egress = egress
        self._thread: ThreadPoolExecutor | None = None
        self._runner: asyncio.Runner | None = None

    @property
    def name(self) -> str:
        return self._name

    @property
    def egress(self) -> bool:
        return self._egress

    def ask(self, question: str) -> Reply:
        error: ModelError | None = None
        try:
            answer = self._function(question)
            if inspect.isawaitable(answer):
                answer = self._wait(answer)
        except ModelError:
            raise
        except Exception as exc:
            error = failure(self._name, exc)
        if error is not None:
            raise error
        if isinstance(answer, Reply):
            return answer
        if isinstance(answer, str):
            return Reply(answer)
        raise ModelError(f"{self._name}: the function returned neither text nor a Reply")

    def _wait(self, answer: Awaitable[str | Reply]) -> str | Reply:
        async def run() -> str | Reply:
            return await answer

        if self._thread is None or self._runner is None:
            self._thread = ThreadPoolExecutor(1, thread_name_prefix="revcite-judge")
            self._runner = asyncio.Runner()
        return self._thread.submit(self._runner.run, run()).result()

    def close(self) -> None:
        """End the thread of an async function. Only needed when many models are made."""
        if self._thread is not None and self._runner is not None:
            self._thread.submit(self._runner.close).result()
            self._thread.shutdown()
            self._thread = self._runner = None
