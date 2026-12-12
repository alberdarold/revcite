# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""Which model decides, and whether a cloud model may be asked (ADR 0011).

Everything is off by default::

    [decide]
    mode  = "record"                    # "off" (default) or "record"
    local = "openvino:/models/gemma-4-e4b"
    # min_confidence = 0.99            # no default: measure it for your model

    [decide.cloud]
    enabled = false                     # the switch; also per run, see decide_links(cloud=...)
    model   = "vertex:gemini-3.5-flash-lite"
    content = "excerpts"                # or "evidence": file names, numbers and scores only
    max_calls_per_run = 500

    [provider.vertex]
    project  = "my-project"
    location = "europe-west8"

Credentials never belong in this file: name an environment variable with ``api_key_env``, or use
the vendor's own sign-in.
"""

from __future__ import annotations

import math
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, get_args

from revcite_judge.models import Model, SettingsError
from revcite_judge.providers import OPTIONS, build, leaves_machine, split

__all__ = ["CloudSettings", "Content", "Mode", "Settings", "SettingsError"]

Mode = Literal["off", "record"]
Content = Literal["excerpts", "evidence"]

_AUTO = (
    'mode = "auto" is not available yet: it waits for a pre-registered test of automatic '
    'decisions. Use mode = "record", which runs everything and changes nothing'
)


@dataclass(frozen=True, slots=True)
class CloudSettings:
    """The second slot: asked only about pairs that stay unsure, and only while enabled."""

    enabled: bool = False
    model: str | Model | None = None
    content: Content = "excerpts"
    max_calls_per_run: int = 500
    """Counts every request, repeated ones included."""
    min_confidence: float | None = None
    """As :attr:`Settings.min_confidence`, for this model's answers."""

    def __post_init__(self) -> None:
        _check_confidence(self.min_confidence, "cloud.min_confidence")
        if not isinstance(self.enabled, bool):
            raise SettingsError("cloud.enabled must be true or false")
        if self.content not in get_args(Content):
            raise SettingsError(f"cloud.content must be one of {', '.join(get_args(Content))}")
        calls = self.max_calls_per_run
        if isinstance(calls, bool) or not isinstance(calls, int) or calls < 0:
            raise SettingsError("cloud.max_calls_per_run must be a whole number, 0 or more")
        if isinstance(self.model, str):
            _split(self.model, "decide.cloud.model")
        if self.enabled and self.model is None:
            raise SettingsError("cloud.enabled is true but no cloud.model is set")


@dataclass(frozen=True, slots=True)
class Settings:
    """How :func:`~revcite_judge.chain.decide_links` runs.

    ``local`` and ``cloud.model`` take a ``provider:model`` text or any
    :class:`~revcite_judge.models.Model`, such as a
    :class:`~revcite_judge.models.FunctionModel`.
    """

    mode: Mode = "off"
    local: str | Model | None = None
    cloud: CloudSettings = field(default_factory=CloudSettings)
    providers: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    min_confidence: float | None = None
    """The least confidence, above 0 and at most 1, with which a ``revision`` of the local model
    counts. Below it the pair is as unsure as any other. A model that gives no confidence then
    never links. ``None`` asks for none.

    There is no default number, because none carries over: a confidence is the model's own
    probability for its answer, and models, their compressed versions and prompts spread it
    differently. Find it with your model on pairs whose answer you know."""

    def __post_init__(self) -> None:
        _check_confidence(self.min_confidence, "min_confidence")
        if self.mode not in get_args(Mode):
            if str(self.mode) == "auto":
                raise SettingsError(_AUTO)
            raise SettingsError(f"mode must be one of {', '.join(get_args(Mode))}")
        for provider, options in self.providers.items():
            _check_options(provider, options)
        if isinstance(self.local, str):
            provider, _ = _split(self.local, "decide.local")
            away = leaves_machine(self.local, self._options(provider))
        else:
            away = self.local is not None and self.local.egress is not False
        if away:
            raise SettingsError(
                "decide.local must not send text to another machine; put this model in "
                "decide.cloud, which has its own switch"
            )

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> Settings:
        """From the ``decide`` and ``provider`` tables; other tables are the host's business."""
        decide = _table(data, "decide")
        _known(decide, {"mode", "local", "min_confidence", "cloud"}, "decide")
        cloud = _table(decide, "cloud", "decide.cloud")
        _known(
            cloud,
            {"enabled", "model", "content", "max_calls_per_run", "min_confidence"},
            "decide.cloud",
        )
        for value, where in (
            (decide.get("local"), "decide.local"),
            (cloud.get("model"), "decide.cloud.model"),
        ):
            if value is not None and not isinstance(value, str):
                raise SettingsError(f"{where} must be a text such as provider:model")
        providers = _table(data, "provider")
        return cls(
            mode=decide.get("mode", "off"),
            # An empty text means an empty slot.
            local=decide.get("local") or None,
            min_confidence=decide.get("min_confidence"),
            cloud=CloudSettings(**{**cloud, "model": cloud.get("model") or None}),
            providers={name: _table(providers, name, f"provider.{name}") for name in providers},
        )

    @classmethod
    def from_toml(cls, path: str | Path) -> Settings:
        """From a TOML file."""
        try:
            data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise SettingsError(f"{path} is not valid TOML: {exc}") from None
        return cls.from_mapping(data)

    def local_model(self) -> Model | None:
        """Make the local model. Loading one can take minutes and gigabytes."""
        model = self._model(self.local)
        if model is not None and model.egress is not False:
            raise SettingsError("the local model says that it sends text to another machine")
        return model

    def cloud_model(self) -> Model:
        """Make the cloud client. Never called while the cloud is off."""
        model = self._model(self.cloud.model)
        if model is None:
            raise SettingsError("no decide.cloud.model is set")
        return model

    def _model(self, slot: str | Model | None) -> Model | None:
        if not isinstance(slot, str):
            return slot
        provider, _ = split(slot)
        return build(slot, self._options(provider))

    def _options(self, provider: str) -> Mapping[str, Any]:
        return self.providers.get(provider, {})


def _check_confidence(value: object, where: str) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value <= 1:
        raise SettingsError(
            f"{where} must be a number above 0 and at most 1; leave it out for none"
        )


def _split(spec: str, where: str) -> tuple[str, str]:
    try:
        return split(spec)
    except SettingsError as exc:
        raise SettingsError(f"{where}: {exc}") from None


def _table(data: Mapping[str, Any], name: str, where: str | None = None) -> Mapping[str, Any]:
    value = data.get(name, {})
    if not isinstance(value, Mapping):
        raise SettingsError(f"{where or name} must be a table")
    return value


def _known(table: Mapping[str, Any], names: set[str], where: str) -> None:
    unknown = sorted(set(table) - names)
    if unknown:
        raise SettingsError(f"unknown setting in [{where}]: {', '.join(unknown)}")


def _check_options(provider: str, options: Mapping[str, Any]) -> None:
    where = f"provider.{provider}"
    known = OPTIONS.get(provider)
    if known is None:
        raise SettingsError(f"unknown provider {provider!r}: one of {', '.join(OPTIONS)}")
    secrets = sorted({"api_key", "key", "token", "secret", "password"} & set(options))
    if secrets:
        raise SettingsError(
            f"do not put a credential in the settings ({where}.{secrets[0]}): name an "
            "environment variable with api_key_env, or use the vendor's own sign-in"
        )
    _known(options, set(known), where)
    for name, value in options.items():
        kind = known[name]
        if not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool):
            raise SettingsError(f"{where}.{name} has the wrong type")
        if isinstance(value, int | float) and kind is not bool and not 0 < value < math.inf:
            raise SettingsError(f"{where}.{name} must be above 0")
