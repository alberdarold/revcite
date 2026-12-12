# SPDX-FileCopyrightText: 2026 The revcite Authors
# SPDX-License-Identifier: Apache-2.0
"""The model gate (ADR 0011): settings, the two slots, and the vendors' clients.

The vendors' real packages are used where they are installed, with the bottom of their HTTP
client replaced: nothing is sent.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import traceback
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from revcite_judge.local_llm import Generation
from revcite_judge.models import FunctionModel, ModelError, Reply, failure
from revcite_judge.providers import BackendModel, build, leaves_machine, model_name, split
from revcite_judge.settings import CloudSettings, Settings, SettingsError

SECRET = "sk-very-secret-value"
TEXT = "CONFIDENTIAL torque table of the pump"


# -- settings ---------------------------------------------------------------------------------


def test_everything_is_off_by_default() -> None:
    settings = Settings.from_mapping({})
    assert (settings.mode, settings.local, settings.cloud.enabled) == ("off", None, False)
    assert settings == Settings()


def test_the_documented_settings_load(tmp_path: Path) -> None:
    from revcite_judge import settings as module

    assert module.__doc__ is not None
    example = module.__doc__.split("::\n", 1)[1].split("\nCredentials", 1)[0]
    path = tmp_path / "revcite.toml"
    path.write_text("[host]\nanything = 1\n" + example.replace("\n    ", "\n"), encoding="utf-8")
    loaded = Settings.from_toml(path)
    assert loaded.mode == "record"
    assert loaded.local == "openvino:/models/gemma-4-e4b"
    assert loaded.cloud == CloudSettings(False, "vertex:gemini-3.5-flash-lite", "excerpts", 500)
    assert loaded.providers["vertex"]["location"] == "europe-west8"


def test_the_settings_in_the_readme_load(tmp_path: Path) -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    path = tmp_path / "revcite.toml"
    path.write_text(readme.split("```toml\n", 1)[1].split("```", 1)[0], encoding="utf-8")
    settings = Settings.from_toml(path)
    assert (settings.mode, settings.cloud.enabled) == ("record", False)


def test_automatic_mode_is_refused() -> None:
    with pytest.raises(SettingsError, match="pre-registered test"):
        Settings.from_mapping({"decide": {"mode": "auto"}})
    with pytest.raises(SettingsError, match="not available yet"):
        Settings(mode="auto")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"decide": {"mode": "on"}}, "mode must be"),
        ({"decide": {"mod": "record"}}, "unknown setting"),
        ({"decide": 3}, "must be a table"),
        ({"decide": {"local": "gemma"}}, "provider:model"),
        ({"decide": {"local": "openvino:"}}, "provider:model"),
        ({"decide": {"local": 3}}, "must be a text"),
        ({"decide": {"cloud": {"enabled": "false"}}}, "true or false"),
        ({"decide": {"cloud": {"enabled": True}}}, "no cloud.model"),
        ({"decide": {"cloud": {"content": "all"}}}, "content must be"),
        ({"decide": {"cloud": {"max_calls_per_run": -1}}}, "whole number"),
        ({"decide": {"cloud": {"max_calls_per_run": True}}}, "whole number"),
        ({"decide": {"min_confidence": 0}}, "min_confidence must be a number above 0"),
        ({"decide": {"min_confidence": 99}}, "at most 1"),
        ({"decide": {"min_confidence": True}}, "must be a number"),
        ({"decide": {"cloud": {"min_confidence": "0.9"}}}, "cloud.min_confidence"),
        ({"decide": {"cloud": {"model": "litellm:x"}}}, "unknown model"),
        ({"provider": {"vertx": {}}}, "unknown provider"),
        ({"provider": {"vertex": {"region": "x"}}}, "unknown setting"),
        ({"provider": {"vertex": {"project": 3}}}, "wrong type"),
        ({"provider": {"openai": {"timeout_seconds": True}}}, "wrong type"),
        ({"provider": {"openai": {"timeout_seconds": 0}}}, "above 0"),
        ({"provider": {"openai": {"timeout_seconds": float("nan")}}}, "above 0"),
        ({"provider": {"openai": {"api_key": SECRET}}}, "credential"),
    ],
)
def test_wrong_settings_are_refused(data: Mapping[str, Any], message: str) -> None:
    with pytest.raises(SettingsError, match=message) as caught:
        Settings.from_mapping(data)
    assert SECRET not in str(caught.value)


def test_a_broken_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "x.toml"
    path.write_text("[decide\n", encoding="utf-8")
    with pytest.raises(SettingsError, match="not valid TOML"):
        Settings.from_toml(path)


# -- what leaves the machine ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "options", "away"),
    [
        ("openvino:/models/x", {}, False),
        ("openai:gpt", {}, True),
        ("openai:gpt", {"base_url": "http://localhost:11434/v1"}, False),
        ("openai:gpt", {"base_url": "http://127.0.0.1:8000/v1"}, False),
        ("openai:gpt", {"base_url": "http://[::1]:8000/v1"}, False),
        ("openai:gpt", {"base_url": "http://192.0.2.7:8000/v1"}, True),
        ("openai:gpt", {"base_url": "http://localhost.example.com/v1"}, True),
        ("openai:gpt", {"base_url": "http://localhost@example.com/v1"}, True),
        ("openai:gpt", {"base_url": "http://0.0.0.0:8000/v1"}, True),
        ("openai:gpt", {"base_url": "localhost:8000"}, True),
        # A gateway on this machine passes questions on, and so does Ollama for its cloud models.
        ("openai:gpt", {"base_url": "http://localhost:4000", "egress": True}, True),
        ("openai:big:120b-cloud", {"base_url": "http://localhost:11434/v1"}, True),
        # No setting makes a machine elsewhere local.
        ("openai:gpt", {"base_url": "http://192.0.2.7:8000/v1", "egress": False}, True),
        ("vertex:gemini", {}, True),
        ("gemini:gemini", {}, True),
        ("anthropic:claude", {}, True),
    ],
)
def test_where_a_question_goes(spec: str, options: Mapping[str, Any], away: bool) -> None:
    assert leaves_machine(spec, options) is away
    provider, _ = split(spec)
    data = {"decide": {"local": spec}, "provider": {provider: options}}
    if away:
        with pytest.raises(SettingsError, match="must not send text"):
            Settings.from_mapping(data)
    else:
        Settings.from_mapping(data)


def test_the_local_slot_refuses_a_function_that_does_not_say(host: object) -> None:
    del host
    silent = FunctionModel(lambda _: "UNSURE", name="mine")
    assert silent.egress
    with pytest.raises(SettingsError, match="must not send text"):
        Settings(local=silent)
    Settings(local=FunctionModel(lambda _: "UNSURE", name="mine", egress=False))


def test_a_built_local_model_is_checked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    away = FunctionModel(lambda _: "", name="x")
    monkeypatch.setattr("revcite_judge.settings.build", lambda *_: away)
    with pytest.raises(SettingsError, match="another machine"):
        Settings(local="openvino:/models/gemma").local_model()


# -- a function of the host -------------------------------------------------------------------


def test_functions_sync_and_async() -> None:
    assert FunctionModel(str.upper, name="f").ask("revision") == Reply("REVISION")
    loops = []

    async def slow(question: str) -> Reply:
        loops.append(asyncio.get_running_loop())
        await asyncio.sleep(0)
        return Reply(question, 0.5)

    model = FunctionModel(slow, name="f")
    assert model.ask("a") == Reply("a", 0.5)

    async def inside() -> Reply:
        return model.ask("b")  # the host may already run a loop

    assert asyncio.run(inside()) == Reply("b", 0.5)
    assert loops[0] is loops[1]  # one loop, so an async client keeps its connections
    model.close()
    model.close()
    with pytest.raises(ValueError, match="needs a name"):
        FunctionModel(slow, name=" ")
    with pytest.raises(ModelError, match="neither text nor a Reply"):
        FunctionModel(lambda _: 3, name="f").ask("x")  # type: ignore[arg-type,return-value]


def _clean(error: BaseException) -> None:
    """Neither the document's text nor a credential in the error, its chain or its traceback."""
    shown = "".join(traceback.format_exception(error)) + repr(error)
    assert TEXT not in shown
    assert SECRET not in shown
    assert error.__context__ is None
    assert error.__cause__ is None


def test_an_error_never_quotes_the_question() -> None:
    def broken(question: str) -> str:
        raise RuntimeError(f"could not answer {question} with {SECRET}")

    async def broken_later(question: str) -> str:
        raise TimeoutError(question)

    with pytest.raises(ModelError, match=r"mine: no answer \(RuntimeError\)") as caught:
        FunctionModel(broken, name="mine").ask(TEXT)
    _clean(caught.value)
    assert not caught.value.transient
    later = FunctionModel(broken_later, name="mine")
    with pytest.raises(ModelError) as caught:
        later.ask(TEXT)
    later.close()
    _clean(caught.value)
    assert caught.value.transient


@pytest.mark.parametrize(
    ("status", "transient", "setup"),
    [
        (429, True, False),
        (500, True, False),
        (529, True, False),
        (408, True, False),
        (400, False, False),
        (413, False, False),
        (401, False, True),
        (403, False, True),
        (404, False, True),
        (302, False, False),
    ],
)
def test_errors_are_sorted(status: int, transient: bool, setup: bool) -> None:
    error = failure("m", type("Odd", (Exception,), {"status_code": status})())
    assert (error.transient, error.setup) == (transient, setup)
    assert str(status) in str(error)


# -- OpenVINO ---------------------------------------------------------------------------------


class Local:
    model = "gemma-4-tiny"

    def __init__(self, text: str = "REVISION", confidence: float = 0.9) -> None:
        self.answer, self.prompts = Generation(text, confidence, 7, 0.1), list[str]()

    def generate(self, prompt: str, *, max_new_tokens: int) -> Generation:
        assert max_new_tokens == 8
        self.prompts.append(prompt)
        return self.answer


def test_a_local_backend_gets_its_chat_format() -> None:
    backend = Local(confidence=1.00001)
    model = BackendModel(backend, "gemma")
    assert (model.name, model.egress) == ("gemma-4-tiny", False)
    assert model.ask("what {is} it?") == Reply("REVISION", 1.0, 7)
    assert backend.prompts == ["<|turn>user\nwhat {is} it?<turn|>\n<|turn>model\n"]
    with pytest.raises(ValueError, match="chat format"):
        BackendModel(backend, "llama")


def test_the_openvino_model_is_built_from_its_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[tuple[Path, str]] = []

    def backend(folder: Path, device: str) -> Local:
        made.append((folder, device))
        return Local()

    monkeypatch.setattr("revcite_judge.providers.OpenVinoBackend", backend)
    build(f"openvino:{tmp_path}/Gemma-4", {})
    assert model_name(f"openvino:{tmp_path}/Gemma-4/") == "Gemma-4"
    build(f"openvino:{tmp_path}/other", {"family": "qwen", "device": "CPU"})
    assert made == [(tmp_path / "Gemma-4", "GPU"), (tmp_path / "other", "CPU")]
    with pytest.raises(SettingsError, match="set family"):
        build(f"openvino:{tmp_path}/other", {})
    with pytest.raises(SettingsError, match="unknown chat format"):
        build(f"openvino:{tmp_path}/other", {"family": "llama"})

    def broken(*_: object) -> Local:
        raise RuntimeError(SECRET)

    monkeypatch.setattr("revcite_judge.providers.OpenVinoBackend", broken)
    with pytest.raises(ModelError) as caught:
        build(f"openvino:{tmp_path}/gemma", {})
    _clean(caught.value)
    assert caught.value.setup


@pytest.mark.parametrize("provider", ["openvino", "openai", "vertex", "gemini", "anthropic"])
def test_a_missing_package_names_the_extra(provider: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("openvino_genai", "openai", "google", "anthropic"):
        monkeypatch.setitem(sys.modules, name, None)
    extra = "google" if provider in ("vertex", "gemini") else provider
    with pytest.raises(ModelError, match=rf"revcite-judge\[{extra}\]") as caught:
        build(f"{provider}:gemma", {})
    assert caught.value.setup


# -- the vendors' clients ---------------------------------------------------------------------


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Replaces the bottom of the HTTP client that the vendors' packages share."""
    http: ModuleType = pytest.importorskip("httpx2")
    seen: list[Any] = []
    out = SimpleNamespace(seen=seen, status=200, body={}, headers={}, error=None)

    def handle(_self: object, request: Any) -> Any:
        seen.append(request)
        if out.error is not None:
            raise out.error
        return http.Response(out.status, json=out.body, headers=out.headers, request=request)

    monkeypatch.setattr(http.HTTPTransport, "handle_request", handle)
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY",
                 "ANTHROPIC_BASE_URL", "OPENAI_BASE_URL", "GOOGLE_CLOUD_PROJECT"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MY_KEY", SECRET)
    return out


def _sent(wire: SimpleNamespace) -> tuple[str, dict[str, Any], Any]:
    request = wire.seen[-1]
    return str(request.url), json.loads(request.content), request.headers


OPENAI_BODY = {
    "id": "1",
    "object": "chat.completion",
    "created": 1,
    "model": "m",
    "choices": [
        {
            "index": 0,
            "finish_reason": "stop",
            "message": {"role": "assistant", "content": "REVISION"},
        }
    ],
    "usage": {"prompt_tokens": 11, "completion_tokens": 2, "total_tokens": 13},
}


def test_openai(wire: SimpleNamespace) -> None:
    pytest.importorskip("openai")
    wire.body = OPENAI_BODY
    model = build("openai:gpt-x", {"api_key_env": "MY_KEY"})
    assert model.ask(TEXT) == Reply("REVISION", None, 11, 2)
    url, body, headers = _sent(wire)
    assert url == "https://api.openai.com/v1/chat/completions"
    assert body == {
        "model": "gpt-x",
        "messages": [{"role": "user", "content": TEXT}],
        "max_completion_tokens": 2048,
        "store": False,
    }
    assert headers["authorization"] == f"Bearer {SECRET}"
    assert (
        (model.name, model.egress) == ("openai:gpt-x", True) == (model_name("openai:gpt-x"), True)
    )


def test_a_server_on_this_machine_gets_no_key_and_uses_no_proxy(
    wire: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("openai")
    http = pytest.importorskip("httpx2")
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://proxy.example.com:3128")
    made: list[dict[str, Any]] = []
    real = http.HTTPTransport.__init__

    def init(self: Any, *args: Any, **kwargs: Any) -> None:
        made.append(kwargs)
        real(self, *args, **kwargs)

    monkeypatch.setattr(http.HTTPTransport, "__init__", init)
    wire.body = OPENAI_BODY
    model = build("openai:qwen", {"base_url": "http://localhost:11434/v1"})
    assert model.ask(TEXT).text == "REVISION"
    assert not model.egress
    assert made
    assert all(kwargs.get("proxy") is None for kwargs in made)
    url, body, headers = _sent(wire)
    assert url == "http://localhost:11434/v1/chat/completions"
    assert body["max_tokens"] == 2048
    assert SECRET not in str(headers)


def test_a_server_on_this_machine_cannot_redirect_the_question_away(wire: SimpleNamespace) -> None:
    pytest.importorskip("openai")
    wire.status, wire.headers = 307, {"location": "https://elsewhere.example.com/v1"}
    with pytest.raises(ModelError):
        build("openai:qwen", {"base_url": "http://localhost:1/v1"}).ask(TEXT)
    assert [request.url.host for request in wire.seen] == ["localhost"]


def test_a_custom_address_never_gets_the_vendors_key(
    wire: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("openai")
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    wire.body = OPENAI_BODY
    build("openai:m", {"base_url": "https://gateway.example.com/v1"}).ask(TEXT)
    assert SECRET not in str(_sent(wire)[2])


ANTHROPIC_BODY = {
    "id": "1",
    "type": "message",
    "role": "assistant",
    "model": "m",
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "content": [
        {"type": "thinking", "thinking": "", "signature": "x"},
        {"type": "text", "text": "DIFFERENT"},
    ],
    "usage": {"input_tokens": 9, "output_tokens": 4},
}


def test_anthropic(wire: SimpleNamespace) -> None:
    pytest.importorskip("anthropic")
    wire.body = ANTHROPIC_BODY
    model = build("anthropic:claude-x", {"api_key_env": "MY_KEY", "max_output_tokens": 900})
    assert model.ask(TEXT) == Reply("DIFFERENT", None, 9, 4)
    url, body, headers = _sent(wire)
    assert url == "https://api.anthropic.com/v1/messages"
    assert body == {
        "model": "claude-x",
        "max_tokens": 900,
        "messages": [{"role": "user", "content": TEXT}],
    }
    assert SECRET in (headers.get("x-api-key") or headers["authorization"])
    wire.body = {**ANTHROPIC_BODY, "stop_reason": "refusal"}
    assert model.ask(TEXT).text == ""


GOOGLE_BODY = {
    "candidates": [
        {
            "content": {
                "role": "model",
                "parts": [{"text": "hmm", "thought": True}, {"text": "UNSURE"}],
            },
            "finishReason": "STOP",
        }
    ],
    "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 1, "thoughtsTokenCount": 5},
}


def test_gemini(wire: SimpleNamespace) -> None:
    pytest.importorskip("google.genai")
    wire.body = GOOGLE_BODY
    model = build("gemini:gemini-x", {"api_key_env": "MY_KEY"})
    assert model.ask(TEXT) == Reply("UNSURE", None, 8, 6)
    url, body, headers = _sent(wire)
    assert url.startswith("https://generativelanguage.googleapis.com/")
    assert "gemini-x:generateContent" in url
    assert SECRET not in url
    assert headers["x-goog-api-key"] == SECRET
    assert body["contents"][0]["parts"] == [{"text": TEXT}]
    assert body["generationConfig"] == {"maxOutputTokens": 2048}
    wire.body = {"promptFeedback": {"blockReason": "SAFETY"}}
    assert model.ask(TEXT) == Reply("")


def test_vertex_goes_to_the_chosen_place(
    wire: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("google.genai")
    from google.auth import credentials

    class Signed(credentials.Credentials):  # type: ignore[misc,no-untyped-call,unused-ignore]
        valid = True
        expired = False

        def __init__(self) -> None:
            super().__init__()  # type: ignore[no-untyped-call,unused-ignore]
            self.token = "t"

        def refresh(self, request: object) -> None: ...

    signed: Any = Signed()  # type: ignore[no-untyped-call,unused-ignore]
    monkeypatch.setattr("google.auth.default", lambda *_a, **_k: (signed, "my-project"))
    wire.body = GOOGLE_BODY
    options = {"project": "my-project", "location": "europe-west8"}
    model = build("vertex:gemini-x", options)
    assert model.ask(TEXT).text == "UNSURE"
    url, _, _ = _sent(wire)
    assert url.startswith("https://europe-west8-aiplatform.googleapis.com/")
    assert "/projects/my-project/locations/europe-west8/" in url
    for missing in options:
        with pytest.raises(SettingsError, match=missing):
            build("vertex:gemini-x", {k: v for k, v in options.items() if k != missing})


@pytest.mark.parametrize("spec", ["openai:m", "anthropic:m", "gemini:m"])
def test_a_vendors_error_is_sorted_and_says_nothing(
    spec: str, wire: SimpleNamespace, caplog: pytest.LogCaptureFixture
) -> None:
    http = pytest.importorskip("httpx2")
    pytest.importorskip({"gemini": "google.genai"}.get(split(spec)[0], split(spec)[0]))
    model = build(spec, {"api_key_env": "MY_KEY"})
    echo = f"bad request: {TEXT} {SECRET}"
    with caplog.at_level(logging.INFO):
        for status, transient, setup in ((429, True, False), (503, True, False),
                                         (400, False, False), (401, False, True)):  # fmt: skip
            wire.seen.clear()
            wire.status, wire.body = status, {"error": {"message": echo, "type": "x"}}
            with pytest.raises(ModelError) as caught:
                model.ask(TEXT)
            _clean(caught.value)
            assert (caught.value.transient, caught.value.setup) == (transient, setup)
            assert len(wire.seen) == 1  # only the chain repeats a request, and counts it
        wire.error = http.ReadTimeout(echo)
        with pytest.raises(ModelError) as caught:
            model.ask(TEXT)
    _clean(caught.value)
    assert caught.value.transient
    assert TEXT not in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize("spec", ["openai:m", "gemini:m"])
def test_a_missing_credential_is_a_setup_error(spec: str, wire: SimpleNamespace) -> None:
    del wire
    pytest.importorskip({"gemini": "google.genai"}.get(split(spec)[0], split(spec)[0]))
    with pytest.raises(ModelError) as caught:
        build(spec, {})
    assert caught.value.setup
    with pytest.raises(SettingsError, match="NOT_THERE is not set"):
        build(spec, {"api_key_env": "NOT_THERE"})
