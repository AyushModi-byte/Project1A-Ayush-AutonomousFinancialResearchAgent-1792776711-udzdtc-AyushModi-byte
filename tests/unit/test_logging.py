"""Tests for ara.logging — structured output and, above all, redaction (SEC-001, PRD §59).

The acceptance criterion for P04 is that a canary secret never appears in any log output. These
tests plant one where a secret actually escapes in practice: nested inside an echoed request
payload, inside a URL query string, inside a provider's error message, inside an exception
traceback, and inside a Pydantic model attached to a log event.
"""

import asyncio
import io
import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from pydantic import BaseModel, SecretStr

from ara.config import Settings
from ara.logging import (
    REDACTED,
    clear_secrets,
    configure_logging,
    get_logger,
    is_sensitive_key,
    redact,
    redact_mapping,
    register_secret,
    register_settings_secrets,
    routed_to,
)

#: A distinctive value that must never reach an output stream.
CANARY = "sk-canary-9f3a7c21d4e8b60ffeedface"


@pytest.fixture
def log_stream() -> Iterator[io.StringIO]:
    """Configure JSON logging to an in-memory stream, with a registered canary secret."""
    clear_secrets()
    stream = io.StringIO()
    register_secret(CANARY)
    configure_logging(level="DEBUG", json_output=True, stream=stream)
    yield stream
    clear_secrets()


def emitted(stream: io.StringIO) -> list[dict[str, Any]]:
    """Parse every JSON line written to ``stream``."""
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


# --------------------------------------------------------------------------- structure
def test_log_line_is_json_with_the_required_fields(log_stream: io.StringIO) -> None:
    """PRD §59 names ts, level, component and event."""
    get_logger("tool_runner").info("tool_call_started", tool="sec_filing_search")
    (record,) = emitted(log_stream)
    assert record["event"] == "tool_call_started"
    assert record["component"] == "tool_runner"
    assert record["level"] == "info"
    assert record["ts"].endswith("Z") or "+00:00" in record["ts"]
    assert record["tool"] == "sec_filing_search"


def test_level_filtering_drops_quieter_records() -> None:
    clear_secrets()
    stream = io.StringIO()
    configure_logging(level="WARNING", json_output=True, stream=stream)
    logger = get_logger("x")
    logger.debug("not_emitted")
    logger.warning("emitted")
    assert [record["event"] for record in emitted(stream)] == ["emitted"]


def test_console_renderer_is_available_for_development() -> None:
    clear_secrets()
    stream = io.StringIO()
    configure_logging(level="INFO", json_output=False, stream=stream)
    get_logger("x").info("hello", answer=42)
    assert "hello" in stream.getvalue()


# --------------------------------------------------------------------------- redaction by key
@pytest.mark.parametrize(
    "key",
    [
        "api_key",
        "API_KEY",
        "GOOGLE_API_KEY",
        "token",
        "refresh_token",
        "secret",
        "client_secret",
        "password",
        "passwd",
        "Authorization",
        "authorization",
        "bearer",
        "credential",
        "apikey",
    ],
)
def test_sensitive_keys_are_masked_whatever_the_value(key: str) -> None:
    assert redact({key: "anything at all"})[key] == REDACTED


def test_ordinary_keys_pass_through() -> None:
    payload = {"ticker": "MSFT", "year": 2024, "monkey": "not a key match"}
    assert redact(payload) == payload


@pytest.mark.parametrize(
    "key", ["x_api_key_backup", "x-api-key", "apiKey", "accessToken", "clientSecret", "AUTH"]
)
def test_key_matching_handles_separators_and_camel_case(key: str) -> None:
    """Operators invent key names freely, so tokenising has to cope with every spelling."""
    assert is_sensitive_key(key) is True
    assert redact({key: "v"})[key] == REDACTED


@pytest.mark.parametrize(
    "key", ["monkey", "keywords", "turkey", "monkeypatch", "donkey", "keyboard"]
)
def test_ordinary_words_containing_a_sensitive_substring_are_not_redacted(key: str) -> None:
    """A substring rule would redact a search tool's ``keywords`` field, destroying real data."""
    assert is_sensitive_key(key) is False
    assert redact({key: "real value"})[key] == "real value"


# --------------------------------------------------------------------------- redaction by value
def test_registered_secret_is_masked_when_it_is_the_whole_value() -> None:
    register_secret(CANARY)
    try:
        assert redact({"note": CANARY})["note"] == REDACTED
    finally:
        clear_secrets()


def test_registered_secret_is_masked_inside_a_longer_string() -> None:
    """How keys actually escape: embedded in a URL, a curl line or an echoed error."""
    register_secret(CANARY)
    try:
        url = f"https://api.example.com/v1/data?symbol=MSFT&apikey={CANARY}&limit=5"
        redacted = redact({"request_url": url})["request_url"]
        assert CANARY not in redacted
        assert REDACTED in redacted
        assert "symbol=MSFT" in redacted, "only the secret should be removed"
    finally:
        clear_secrets()


def test_short_values_are_not_registered() -> None:
    """Masking a three-character string would corrupt prose without protecting anything."""
    clear_secrets()
    register_secret("abc")
    try:
        assert redact({"note": "abc def"})["note"] == "abc def"
    finally:
        clear_secrets()


def test_secret_str_is_masked_without_being_unwrapped() -> None:
    clear_secrets()
    assert redact({"held": SecretStr("never-printed-value")})["held"] == REDACTED


def test_register_secret_accepts_secret_str_and_none() -> None:
    clear_secrets()
    register_secret(SecretStr(CANARY))
    register_secret(None)
    try:
        assert redact(CANARY) == REDACTED
    finally:
        clear_secrets()


# --------------------------------------------------------------------------- nested payloads
def test_canary_never_escapes_a_deeply_nested_payload(log_stream: io.StringIO) -> None:
    """The acceptance criterion, in the shape a real tool response takes."""
    get_logger("tool_runner").info(
        "tool_call_finished",
        result={
            "status": "ok",
            "provenance": [
                {"url": f"https://api.example.com?apikey={CANARY}", "tier": 2},
                {"headers": {"Authorization": f"Bearer {CANARY}"}},
            ],
            "echo": {"request": {"params": {"apikey": CANARY}, "retries": [{"auth": CANARY}]}},
        },
    )
    output = log_stream.getvalue()
    assert CANARY not in output
    assert REDACTED in output


def test_canary_never_escapes_a_pydantic_model(log_stream: io.StringIO) -> None:
    class Payload(BaseModel):
        label: str
        api_key: str

    get_logger("x").info("model_attached", payload=Payload(label="ok", api_key=CANARY))
    assert CANARY not in log_stream.getvalue()


def test_canary_never_escapes_an_exception_message(log_stream: io.StringIO) -> None:
    """A provider that echoes the key back in its error is the subtlest leak."""
    try:
        raise RuntimeError(f"upstream rejected key {CANARY}")
    except RuntimeError:
        get_logger("x").exception("call_failed")
    assert CANARY not in log_stream.getvalue()


def test_canary_never_escapes_a_tuple_or_set(log_stream: io.StringIO) -> None:
    get_logger("x").info("collections", items=(CANARY,), unique={CANARY}, listed=[[CANARY]])
    assert CANARY not in log_stream.getvalue()


def test_redaction_survives_a_cycle_without_hanging() -> None:
    """A self-referential payload must not recurse forever; depth is capped."""
    payload: dict[str, Any] = {"name": "root"}
    payload["self"] = payload
    assert redact(payload)["name"] == "root"


def test_redact_mapping_returns_a_dict() -> None:
    result = redact_mapping({"api_key": "x", "ticker": "MSFT"})
    assert result == {"api_key": REDACTED, "ticker": "MSFT"}


def test_redaction_preserves_structure_types() -> None:
    result = redact({"a": [1, 2], "b": (3, 4), "c": {"d": 5}})
    assert result == {"a": [1, 2], "b": (3, 4), "c": {"d": 5}}
    assert isinstance(result["b"], tuple)


def test_non_serialisable_values_pass_through_untouched() -> None:
    sentinel = object()
    assert redact({"obj": sentinel})["obj"] is sentinel


# --------------------------------------------------------------------------- settings integration
def test_settings_secrets_are_registered_automatically(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    """A provider key added to Settings later is protected without touching ara.logging."""
    clear_secrets()
    monkeypatch.setenv("GROQ_API_KEY", CANARY)
    register_settings_secrets(make_settings())
    try:
        assert redact({"note": f"used {CANARY}"})["note"] != f"used {CANARY}"
    finally:
        clear_secrets()


def test_configure_logging_registers_settings_secrets(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    clear_secrets()
    monkeypatch.setenv("FMP_API_KEY", CANARY)
    stream = io.StringIO()
    configure_logging(make_settings(), json_output=True, stream=stream)
    try:
        get_logger("x").info("leak_attempt", note=f"key is {CANARY}")
        assert CANARY not in stream.getvalue()
    finally:
        clear_secrets()


def test_configure_logging_honours_the_settings_level(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("LOG_LEVEL", "ERROR")
    stream = io.StringIO()
    configure_logging(make_settings(), json_output=True, stream=stream)
    logger = get_logger("x")
    logger.warning("suppressed")
    logger.error("kept")
    assert [record["event"] for record in emitted(stream)] == ["kept"]


def test_clear_secrets_removes_protection() -> None:
    """Explicit, so the test-isolation behaviour is itself covered."""
    register_secret(CANARY)
    clear_secrets()
    assert redact({"note": CANARY})["note"] == CANARY


# --------------------------------------------------------------------------- late configuration
def test_a_module_scope_logger_honours_configuration_set_after_import() -> None:
    """A logger bound at import time must not freeze the configuration that existed then.

    This is the realistic shape: a module creates its logger during import, and
    :func:`configure_logging` runs later at application start. An eagerly-bound logger would keep
    writing unstructured output to stderr *and bypass the redaction processor* — so this is a
    secrets-hygiene regression test, not a formatting one (SEC-001).
    """
    clear_secrets()
    module_scope_logger = get_logger("imported.early")

    stream = io.StringIO()
    register_secret(CANARY)
    configure_logging(level="DEBUG", json_output=True, stream=stream)
    module_scope_logger.warning("late_config", api_key=CANARY)
    clear_secrets()

    lines = emitted(stream)
    assert len(lines) == 1, "the logger must write to the stream configured after it was created"
    assert lines[0]["component"] == "imported.early"
    assert CANARY not in stream.getvalue()


# --------------------------------------------------------------------------- per-task routing (P50)
async def test_overlapping_tasks_each_write_to_their_own_stream(log_stream: io.StringIO) -> None:
    """Five concurrent runs wrote into whichever run.log was configured last, before this."""
    streams = {name: io.StringIO() for name in "abc"}

    async def work(name: str) -> None:
        with routed_to(streams[name]):
            await asyncio.sleep(0)
            get_logger("routing").info("hello", who=name)
            await asyncio.sleep(0)
            get_logger("routing").info("again", who=name)

    await asyncio.gather(*(work(n) for n in streams))
    for name, stream in streams.items():
        assert [e["who"] for e in emitted(stream)] == [name, name]
    assert emitted(log_stream) == []


def test_routing_ends_with_the_block_and_the_default_stream_resumes(
    log_stream: io.StringIO,
) -> None:
    inside = io.StringIO()
    with routed_to(inside):
        get_logger("routing").info("in")
    get_logger("routing").info("out")
    assert [e["event"] for e in emitted(inside)] == ["in"]
    assert [e["event"] for e in emitted(log_stream)] == ["out"]


def test_routed_lines_are_still_redacted(log_stream: io.StringIO) -> None:
    inside = io.StringIO()
    with routed_to(inside):
        get_logger("routing").info("secret", note=f"key {CANARY}")
    assert CANARY not in inside.getvalue()
