# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Models of known vendors behind :class:`~revcite_judge.models.Model` (ADR 0011).

A model is named ``provider:model``, for example ``openvino:/models/gemma-4-e4b`` or
``vertex:gemini-3.5-flash-lite``. :func:`leaves_machine` tells whether questions leave this machine
without building anything; :func:`build` imports the vendor's package and makes the client.

For a server on this machine, proxies from the environment and redirects are switched off: both
could carry a "local" question elsewhere.
"""

from __future__ import annotations

import ipaddress
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from revcite_judge.local_llm import _TEMPLATES, Backend, OpenVinoBackend
from revcite_judge.models import Model, ModelError, Reply, SettingsError, failure

__all__ = ["OPTIONS", "BackendModel", "build", "leaves_machine", "model_name", "split"]

OPTIONS: dict[str, dict[str, type | tuple[type, ...]]] = {
    "openvino": {"device": str, "family": str},
    "openai": {
        "base_url": str,
        "api_key_env": str,
        "egress": bool,
        "timeout_seconds": (int, float),
        "max_output_tokens": int,
    },
    "vertex": {
        "project": str,
        "location": str,
        "timeout_seconds": (int, float),
        "max_output_tokens": int,
    },
    "gemini": {"api_key_env": str, "timeout_seconds": (int, float), "max_output_tokens": int},
    "anthropic": {"api_key_env": str, "timeout_seconds": (int, float), "max_output_tokens": int},
}
"""The settings each provider knows, with their types."""

_TIMEOUT = 60.0
_OUTPUT_TOKENS = 2048
"""One word is asked for, but many models think first and count that as output."""
_LOCAL_TOKENS = 8


def split(spec: str) -> tuple[str, str]:
    """``provider`` and ``model`` of a ``provider:model`` text."""
    provider, _, model = spec.partition(":")
    if provider not in OPTIONS or not model.strip():
        raise SettingsError(
            f"unknown model {spec!r}: expected provider:model, with one of {', '.join(OPTIONS)}"
        )
    return provider, model


def _on_this_machine(url: str) -> bool:
    host = urlsplit(url).hostname
    if host is None:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def leaves_machine(spec: str, options: Mapping[str, Any]) -> bool:
    """Whether a question to this model leaves the machine.

    A custom address counts as away unless it is this machine. Even then, the server there may
    pass questions on: Ollama does for models whose tag ends in ``cloud``, and a gateway does for
    all. ``egress = true`` says so for a gateway; nothing can say that an address away is local.
    """
    provider, model = split(spec)
    if provider == "openvino":
        return False
    if provider != "openai" or options.get("egress"):
        return True
    url = options.get("base_url")
    return url is None or not _on_this_machine(str(url)) or model.lower().endswith("cloud")


class BackendModel:
    """A local :class:`~revcite_judge.local_llm.Backend` as a model: adds the chat format."""

    egress = False

    def __init__(self, backend: Backend, family: str, *, max_new_tokens: int = _LOCAL_TOKENS):
        if family not in _TEMPLATES:
            raise SettingsError(f"unknown chat format {family!r}: one of {', '.join(_TEMPLATES)}")
        self.backend = backend
        self._template = _TEMPLATES[family]
        self._tokens = max_new_tokens

    @property
    def name(self) -> str:
        return self.backend.model

    def ask(self, question: str) -> Reply:
        error: ModelError | None = None
        try:
            out = self.backend.generate(
                self._template.format(q=question), max_new_tokens=self._tokens
            )
        except Exception as exc:
            error = failure(self.name, exc)
        if error is not None:
            raise error
        return Reply(out.text, min(max(out.confidence, 0.0), 1.0), out.prompt_tokens)


@dataclass(frozen=True, slots=True)
class _Remote:
    """A vendor's client behind one function."""

    name: str
    egress: bool
    call: Callable[[str], Reply]

    def ask(self, question: str) -> Reply:
        error: ModelError | None = None
        try:
            return self.call(question)
        except Exception as exc:
            error = failure(self.name, exc)
        raise error


def _family(folder: Path) -> str:
    for family in _TEMPLATES:
        if family in folder.name.lower():
            return family
    raise SettingsError(
        f"cannot tell the chat format from the folder name {folder.name!r}: set family in "
        f"[provider.openvino] to one of {', '.join(_TEMPLATES)}"
    )


def _openvino(model: str, options: Mapping[str, Any]) -> Model:
    folder = Path(model).expanduser()
    family = options.get("family") or _family(folder)
    if family not in _TEMPLATES:
        raise SettingsError(f"unknown chat format {family!r}: one of {', '.join(_TEMPLATES)}")
    return BackendModel(OpenVinoBackend(folder, options.get("device", "GPU")), family)


def _key(options: Mapping[str, Any]) -> str | None:
    """The credential in the environment variable the settings name."""
    variable = options.get("api_key_env")
    if variable is None:
        return None
    value = os.environ.get(variable)
    if not value:
        raise SettingsError(f"the environment variable {variable} is not set")
    return value


def _openai(model: str, options: Mapping[str, Any]) -> Model:
    import openai

    url = options.get("base_url")
    here = url is not None and _on_this_machine(str(url))
    key = _key(options)
    if url is not None and key is None:
        # Otherwise the package would send OPENAI_API_KEY to whoever runs this address.
        key = "unused"
    http = openai.DefaultHttpxClient(trust_env=False, follow_redirects=False) if here else None
    client = openai.OpenAI(
        api_key=key,
        base_url=url,
        timeout=options.get("timeout_seconds", _TIMEOUT),
        max_retries=0,
        http_client=http,
    )
    tokens = options.get("max_output_tokens", _OUTPUT_TOKENS)
    # Servers with a compatible API know the older parameter; OpenAI's newer models only the new.
    extra: dict[str, Any] = (
        {"max_completion_tokens": tokens, "store": False} if url is None else {"max_tokens": tokens}
    )

    def call(question: str) -> Reply:
        out = client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": question}], **extra
        )
        text = out.choices[0].message.content if out.choices else None
        usage = out.usage
        return Reply(
            text or "",
            None,
            None if usage is None else usage.prompt_tokens,
            None if usage is None else usage.completion_tokens,
        )

    return _Remote(f"openai:{model}", leaves_machine(f"openai:{model}", options), call)


def _google(model: str, options: Mapping[str, Any], *, vertex: bool) -> Model:
    from google import genai
    from google.genai import types

    http = types.HttpOptions(
        timeout=int(options.get("timeout_seconds", _TIMEOUT) * 1000),
        retry_options=types.HttpRetryOptions(attempts=1),
    )
    if vertex:
        for needed in ("project", "location"):
            if not options.get(needed):
                raise SettingsError(
                    f"set {needed} in [provider.vertex]: it decides where text goes"
                )
        client = genai.Client(
            vertexai=True,
            project=options["project"],
            location=options["location"],
            http_options=http,
        )
    else:
        client = genai.Client(vertexai=False, api_key=_key(options), http_options=http)
    config = types.GenerateContentConfig(
        max_output_tokens=options.get("max_output_tokens", _OUTPUT_TOKENS)
    )

    def call(question: str) -> Reply:
        out = client.models.generate_content(model=model, contents=question, config=config)
        parts = out.candidates[0].content if out.candidates else None
        text = "".join(
            part.text or ""
            for part in (parts.parts if parts is not None and parts.parts else [])
            if not part.thought
        )
        usage = out.usage_metadata
        written = (
            None
            if usage is None
            else (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
        )
        return Reply(text, None, None if usage is None else usage.prompt_token_count, written)

    return _Remote(f"{'vertex' if vertex else 'gemini'}:{model}", True, call)


def _anthropic(model: str, options: Mapping[str, Any]) -> Model:
    import anthropic

    client = anthropic.Anthropic(
        api_key=_key(options), timeout=options.get("timeout_seconds", _TIMEOUT), max_retries=0
    )

    def call(question: str) -> Reply:
        # No temperature and no thinking setting: newer models refuse the first, and what the
        # second may say differs by model.
        out = client.messages.create(
            model=model,
            max_tokens=options.get("max_output_tokens", _OUTPUT_TOKENS),
            messages=[{"role": "user", "content": question}],
        )
        refused = out.stop_reason == "refusal"
        text = "" if refused else "".join(b.text for b in out.content if b.type == "text")
        return Reply(text, None, out.usage.input_tokens, out.usage.output_tokens)

    return _Remote(f"anthropic:{model}", True, call)


def model_name(spec: str) -> str:
    """The name :func:`build` gives a model, without building it: kept with every decision.

    A vendor's model keeps its provider, so the record says where text went. A local folder is
    named without its path.
    """
    provider, model = split(spec)
    return Path(model).expanduser().name if provider == "openvino" else spec


def build(spec: str, options: Mapping[str, Any]) -> Model:
    """Make the model. Needs the provider's extra, for example ``revcite-judge[google]``.

    Raises :class:`SettingsError` for a wrong setting and :class:`ModelError` when the model or the
    client cannot be made. Neither message holds a credential.
    """
    provider, model = split(spec)
    makers: dict[str, Callable[[], Model]] = {
        "openvino": lambda: _openvino(model, options),
        "openai": lambda: _openai(model, options),
        "vertex": lambda: _google(model, options, vertex=True),
        "gemini": lambda: _google(model, options, vertex=False),
        "anthropic": lambda: _anthropic(model, options),
    }
    error: ModelError | None = None
    try:
        return makers[provider]()
    except SettingsError:
        raise
    except ImportError:
        extra = "google" if provider in ("vertex", "gemini") else provider
        error = ModelError(f"{spec}: install the extra revcite-judge[{extra}]")
    except Exception as exc:
        error = failure(spec, exc)
    error.setup = True
    raise error
