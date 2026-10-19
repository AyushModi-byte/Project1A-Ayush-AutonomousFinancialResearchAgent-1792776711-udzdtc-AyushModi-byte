"""Contract tests for the Gemini and Groq adapters, against recorded response shapes.

Every fixture in this file mirrors a response actually observed on 2026-10-01 and recorded in
``docs/API_VIABILITY.md``: the Gemini 404 "no longer available to new users", the Gemini 503 "high
demand", Groq's ``x-ratelimit-*`` headers, Groq's ``reasoning_tokens``, and Groq's
``additionalProperties`` rejection. ``respx`` intercepts the transport, so no socket is opened.
"""

import json
from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
import respx
from pydantic import BaseModel, Field, SecretStr

from agent.llm.base import LLMClient
from agent.llm.gemini import GeminiClient
from agent.llm.groq import GroqClient
from ara.errors import (
    LLMAuthError,
    LLMError,
    LLMRateLimitError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
)

GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
)
GEMINI_FLASH_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent"
)
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
KEY = SecretStr("test-key-not-real")


class Extraction(BaseModel):
    """Schema used by the structured-output tests."""

    ticker: str
    metric: str
    fiscal_period: str


def gemini_ok(text: str, *, model: str = "gemini-3.5-flash-lite") -> dict[str, object]:
    """Build a `generateContent` success body in the shape the API returned live."""
    return {
        "candidates": [
            {"content": {"parts": [{"text": text}], "role": "model"}, "finishReason": "STOP"}
        ],
        "usageMetadata": {
            "promptTokenCount": 45,
            "candidatesTokenCount": 36,
            "totalTokenCount": 81,
        },
        "modelVersion": model,
    }


def groq_ok(content: str, *, reasoning: int = 89) -> dict[str, object]:
    """Build a chat-completions success body in the shape Groq returned live."""
    return {
        "id": "chatcmpl-test",
        "model": "openai/gpt-oss-120b",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 217,
            "completion_tokens": 122,
            "total_tokens": 339,
            "completion_tokens_details": {"reasoning_tokens": reasoning},
        },
    }


GROQ_RATE_LIMIT_HEADERS = {
    "x-ratelimit-limit-requests": "1000",
    "x-ratelimit-limit-tokens": "8000",
    "x-ratelimit-remaining-requests": "999",
    "x-ratelimit-remaining-tokens": "7442",
    "x-ratelimit-reset-requests": "1m26.4s",
    "x-ratelimit-reset-tokens": "4.185s",
}


@pytest.fixture
def mock_api() -> Iterator[respx.MockRouter]:
    """Intercept all HTTP traffic; an unmatched request fails the test."""
    with respx.mock(assert_all_called=False) as router:
        yield router


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    """Provide an injected async client, closed at teardown."""
    async with httpx.AsyncClient() as client:
        yield client


@pytest.fixture
def gemini(http: httpx.AsyncClient) -> GeminiClient:
    """Gemini adapter wired to the injected client."""
    return GeminiClient(api_key=KEY, http_client=http)


@pytest.fixture
def groq(http: httpx.AsyncClient) -> GroqClient:
    """Groq adapter wired to the injected client."""
    return GroqClient(api_key=KEY, http_client=http)


# --------------------------------------------------------------------------- interface contract
def test_both_adapters_satisfy_the_client_protocol(gemini: GeminiClient, groq: GroqClient) -> None:
    """The P02 acceptance bar: two providers behind one interface."""
    clients: list[LLMClient] = [gemini, groq]
    assert [client.provider for client in clients] == ["gemini", "groq"]


# --------------------------------------------------------------------------- Gemini: success
async def test_gemini_generate_returns_text_and_usage(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).respond(200, json=gemini_ok("Operating margin rose."))
    result = await gemini.generate("summarise", model="gemini-3.5-flash-lite")
    assert result.text == "Operating margin rose."
    assert result.provider == "gemini"
    assert result.model == "gemini-3.5-flash-lite"
    assert (result.usage.input_tokens, result.usage.output_tokens) == (45, 36)
    assert result.usage.billed_tokens == 81
    assert result.finish_reason == "STOP"


async def test_gemini_sends_the_key_as_a_query_parameter_not_a_header(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    route = mock_api.post(GEMINI_URL).respond(200, json=gemini_ok("ok"))
    await gemini.generate("hello", model="gemini-3.5-flash-lite")
    request = route.calls.last.request
    assert request.url.params["key"] == KEY.get_secret_value()
    assert "authorization" not in request.headers


async def test_gemini_passes_system_instruction_and_generation_config(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    route = mock_api.post(GEMINI_URL).respond(200, json=gemini_ok("ok"))
    await gemini.generate(
        "hello",
        model="gemini-3.5-flash-lite",
        system="You are terse.",
        temperature=0.4,
        max_output_tokens=256,
    )
    body = json.loads(route.calls.last.request.content)
    assert body["systemInstruction"]["parts"][0]["text"] == "You are terse."
    assert body["generationConfig"] == {"temperature": 0.4, "maxOutputTokens": 256}
    assert body["contents"][0]["parts"][0]["text"] == "hello"


async def test_gemini_structured_output_uses_response_json_schema(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    payload = {"ticker": "MSFT", "metric": "Revenue", "fiscal_period": "FY2024Q3"}
    route = mock_api.post(GEMINI_URL).respond(200, json=gemini_ok(json.dumps(payload)))
    result = await gemini.generate_model("extract", Extraction, model="gemini-3.5-flash-lite")
    assert result.value.ticker == "MSFT"
    assert result.raw_text == json.dumps(payload)
    config = json.loads(route.calls.last.request.content)["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert config["responseJsonSchema"]["additionalProperties"] is False


class _Listy(BaseModel):
    """A schema with a bounded list, as the planner's draft has."""

    items: list[str] = Field(max_length=3)


async def test_gemini_request_schema_omits_max_items_but_the_reply_is_still_bounded(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    """Gemini answers 400 to a nested ``maxItems`` (live, 2026-10-17); the bound is kept locally."""
    route = mock_api.post(GEMINI_URL).respond(
        200, json=gemini_ok('{"items": ["a", "b", "c", "d"]}')
    )
    with pytest.raises(LLMResponseError):
        await gemini.generate_model("x", _Listy, model="gemini-3.5-flash-lite")
    sent = json.loads(route.calls.last.request.content)["generationConfig"]["responseJsonSchema"]
    assert "maxItems" not in json.dumps(sent)


async def test_gemini_reports_the_served_model_version(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).respond(200, json=gemini_ok("ok", model="gemini-3.5-flash-lite-002"))
    result = await gemini.generate("hi", model="gemini-3.5-flash-lite")
    assert result.model == "gemini-3.5-flash-lite-002"


async def test_gemini_counts_thinking_tokens(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    body = gemini_ok("ok")
    body["usageMetadata"] = {
        "promptTokenCount": 10,
        "candidatesTokenCount": 5,
        "thoughtsTokenCount": 40,
        "totalTokenCount": 55,
    }
    mock_api.post(GEMINI_URL).respond(200, json=body)
    result = await gemini.generate("hi", model="gemini-3.5-flash-lite")
    assert result.usage.reasoning_tokens == 40


# --------------------------------------------------------------------------- Gemini: failures
async def test_gemini_404_is_permanent_and_names_the_config_file(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    """Observed live: a model listed by GET /models can still be retired for new keys."""
    mock_api.post(GEMINI_URL).respond(
        404,
        json={
            "error": {
                "code": 404,
                "message": (
                    "This model models/gemini-2.5-flash is no longer available to new users."
                ),
                "status": "NOT_FOUND",
            }
        },
    )
    with pytest.raises(LLMError) as excinfo:
        await gemini.generate("hi", model="gemini-3.5-flash-lite")
    assert excinfo.value.transient is False
    assert excinfo.value.status_code == 404
    assert "config/models.yaml" in str(excinfo.value)


async def test_gemini_503_high_demand_is_transient(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    """Observed live on every free-tier probe of the flagship Flash models."""
    mock_api.post(GEMINI_FLASH_URL).respond(
        503,
        json={
            "error": {
                "code": 503,
                "message": "This model is currently experiencing high demand.",
                "status": "UNAVAILABLE",
            }
        },
    )
    with pytest.raises(LLMUnavailableError) as excinfo:
        await gemini.generate("hi", model="gemini-3.8-flash")
    assert excinfo.value.transient is True
    assert "high demand" in str(excinfo.value)


async def test_gemini_429_is_transient_and_reads_retry_after(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).respond(
        429,
        json={"error": {"message": "You exceeded your current quota."}},
        headers={"retry-after": "31"},
    )
    with pytest.raises(LLMRateLimitError) as excinfo:
        await gemini.generate("hi", model="gemini-3.5-flash-lite")
    assert excinfo.value.transient is True
    assert excinfo.value.retry_after_s == pytest.approx(31.0)


async def test_gemini_403_is_an_auth_error_pointing_at_the_env_file(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).respond(403, json={"error": {"message": "API key not valid."}})
    with pytest.raises(LLMAuthError) as excinfo:
        await gemini.generate("hi", model="gemini-3.5-flash-lite")
    assert excinfo.value.transient is False
    assert ".env" in str(excinfo.value)


async def test_gemini_blocked_prompt_is_a_response_error(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).respond(
        200, json={"promptFeedback": {"blockReason": "SAFETY"}, "candidates": []}
    )
    with pytest.raises(LLMResponseError, match="SAFETY"):
        await gemini.generate("hi", model="gemini-3.5-flash-lite")


async def test_gemini_candidate_without_text_is_a_response_error(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).respond(
        200, json={"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}]}
    )
    with pytest.raises(LLMResponseError, match="MAX_TOKENS"):
        await gemini.generate("hi", model="gemini-3.5-flash-lite")


async def test_gemini_safety_finish_reason_is_rejected_even_with_text(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).respond(
        200,
        json={
            "candidates": [
                {"content": {"parts": [{"text": "partial"}]}, "finishReason": "RECITATION"}
            ]
        },
    )
    with pytest.raises(LLMResponseError, match="policy reasons"):
        await gemini.generate("hi", model="gemini-3.5-flash-lite")


async def test_gemini_structured_output_validation_failure(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).respond(200, json=gemini_ok('{"ticker": "MSFT"}'))
    with pytest.raises(LLMResponseError) as excinfo:
        await gemini.generate_model("extract", Extraction, model="gemini-3.5-flash-lite")
    assert "violates Extraction" in excinfo.value.message


async def test_gemini_non_json_body_is_a_response_error(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).respond(200, text="<html>gateway</html>")
    with pytest.raises(LLMResponseError, match="non-JSON body"):
        await gemini.generate("hi", model="gemini-3.5-flash-lite")


async def test_timeout_is_mapped_to_a_transient_timeout_error(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).mock(side_effect=httpx.ReadTimeout("too slow"))
    with pytest.raises(LLMTimeoutError) as excinfo:
        await gemini.generate("hi", model="gemini-3.5-flash-lite", timeout_s=2.5)
    assert excinfo.value.transient is True
    assert "2.5s" in str(excinfo.value)


async def test_connection_error_is_treated_as_transient(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    mock_api.post(GEMINI_URL).mock(side_effect=httpx.ConnectError("dns"))
    with pytest.raises(LLMUnavailableError) as excinfo:
        await gemini.generate("hi", model="gemini-3.5-flash-lite")
    assert excinfo.value.transient is True


# --------------------------------------------------------------------------- Groq
async def test_groq_generate_returns_text_usage_and_rate_limit_snapshot(
    mock_api: respx.MockRouter, groq: GroqClient
) -> None:
    """Groq sends rate-limit headers on every response, which the governor consumes."""
    mock_api.post(GROQ_URL).respond(
        200, json=groq_ok("Revenue grew."), headers=GROQ_RATE_LIMIT_HEADERS
    )
    result = await groq.generate("summarise", model="openai/gpt-oss-120b")
    assert result.text == "Revenue grew."
    assert result.usage.input_tokens == 217
    assert result.usage.reasoning_tokens == 89
    assert result.rate_limit["x-ratelimit-remaining-tokens"] == "7442"
    assert result.rate_limit["x-ratelimit-limit-requests"] == "1000"


async def test_groq_uses_bearer_auth_and_max_completion_tokens(
    mock_api: respx.MockRouter, groq: GroqClient
) -> None:
    route = mock_api.post(GROQ_URL).respond(200, json=groq_ok("ok"))
    await groq.generate(
        "hello", model="openai/gpt-oss-20b", system="Be terse.", max_output_tokens=256
    )
    request = route.calls.last.request
    assert request.headers["authorization"] == f"Bearer {KEY.get_secret_value()}"
    body = json.loads(request.content)
    assert body["max_completion_tokens"] == 256
    assert body["stream"] is False
    assert body["messages"][0] == {"role": "system", "content": "Be terse."}
    assert body["messages"][1] == {"role": "user", "content": "hello"}


async def test_groq_structured_output_sends_strict_json_schema(
    mock_api: respx.MockRouter, groq: GroqClient
) -> None:
    """The additionalProperties rewrite is what makes a strict request legal (§4)."""
    payload = {"ticker": "MSFT", "metric": "Revenue", "fiscal_period": "Q3 FY2024"}
    route = mock_api.post(GROQ_URL).respond(200, json=groq_ok(json.dumps(payload)))
    result = await groq.generate_model("extract", Extraction, model="openai/gpt-oss-120b")
    assert result.value.fiscal_period == "Q3 FY2024"
    response_format = json.loads(route.calls.last.request.content)["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    assert response_format["json_schema"]["name"] == "Extraction"
    assert response_format["json_schema"]["schema"]["additionalProperties"] is False


async def test_groq_rejected_schema_is_a_permanent_error(
    mock_api: respx.MockRouter, groq: GroqClient
) -> None:
    """The real 400 observed before the rewrite was added."""
    mock_api.post(GROQ_URL).respond(
        400,
        json={
            "error": {
                "message": (
                    "invalid JSON schema for response_format: 'Extraction': "
                    "`additionalProperties:false` must be set on every object"
                ),
                "type": "invalid_request_error",
            }
        },
    )
    with pytest.raises(LLMError) as excinfo:
        await groq.generate_model("extract", Extraction, model="openai/gpt-oss-120b")
    assert excinfo.value.transient is False
    assert excinfo.value.status_code == 400
    assert "additionalProperties" in str(excinfo.value)


async def test_groq_429_keeps_the_rate_limit_headers_and_retry_after(
    mock_api: respx.MockRouter, groq: GroqClient
) -> None:
    mock_api.post(GROQ_URL).respond(
        429,
        json={"error": {"message": "Rate limit reached for model"}},
        headers={**GROQ_RATE_LIMIT_HEADERS, "retry-after": "2"},
    )
    with pytest.raises(LLMRateLimitError) as excinfo:
        await groq.generate("hi", model="openai/gpt-oss-120b")
    assert excinfo.value.retry_after_s == pytest.approx(2.0)
    assert excinfo.value.transient is True


async def test_groq_401_is_an_auth_error(mock_api: respx.MockRouter, groq: GroqClient) -> None:
    mock_api.post(GROQ_URL).respond(401, json={"error": {"message": "Invalid API Key"}})
    with pytest.raises(LLMAuthError):
        await groq.generate("hi", model="openai/gpt-oss-120b")


async def test_groq_500_is_transient(mock_api: respx.MockRouter, groq: GroqClient) -> None:
    mock_api.post(GROQ_URL).respond(500, json={"error": {"message": "internal"}})
    with pytest.raises(LLMUnavailableError) as excinfo:
        await groq.generate("hi", model="openai/gpt-oss-120b")
    assert excinfo.value.transient is True


async def test_groq_refusal_is_a_response_error(
    mock_api: respx.MockRouter, groq: GroqClient
) -> None:
    mock_api.post(GROQ_URL).respond(
        200,
        json={
            "model": "openai/gpt-oss-120b",
            "choices": [
                {
                    "message": {"role": "assistant", "content": None, "refusal": "I cannot."},
                    "finish_reason": "stop",
                }
            ],
        },
    )
    with pytest.raises(LLMResponseError, match="refused"):
        await groq.generate("hi", model="openai/gpt-oss-120b")


async def test_groq_empty_content_is_a_response_error(
    mock_api: respx.MockRouter, groq: GroqClient
) -> None:
    mock_api.post(GROQ_URL).respond(
        200,
        json={
            "model": "openai/gpt-oss-120b",
            "choices": [
                {"message": {"role": "assistant", "content": ""}, "finish_reason": "length"}
            ],
        },
    )
    with pytest.raises(LLMResponseError, match="length"):
        await groq.generate("hi", model="openai/gpt-oss-120b")


async def test_groq_missing_choices_is_a_response_error(
    mock_api: respx.MockRouter, groq: GroqClient
) -> None:
    mock_api.post(GROQ_URL).respond(200, json={"model": "m", "choices": []})
    with pytest.raises(LLMResponseError, match="no choices"):
        await groq.generate("hi", model="openai/gpt-oss-120b")


async def test_groq_missing_usage_block_yields_zero_usage(
    mock_api: respx.MockRouter, groq: GroqClient
) -> None:
    mock_api.post(GROQ_URL).respond(
        200,
        json={
            "model": "m",
            "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
        },
    )
    result = await groq.generate("hi", model="openai/gpt-oss-120b")
    assert result.usage.billed_tokens == 0


async def test_unparsable_retry_after_is_ignored_rather_than_guessed(
    mock_api: respx.MockRouter, groq: GroqClient
) -> None:
    mock_api.post(GROQ_URL).respond(
        429,
        json={"error": {"message": "slow down"}},
        headers={"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"},
    )
    with pytest.raises(LLMRateLimitError) as excinfo:
        await groq.generate("hi", model="openai/gpt-oss-120b")
    assert excinfo.value.retry_after_s is None


async def test_error_detail_is_truncated(mock_api: respx.MockRouter, groq: GroqClient) -> None:
    mock_api.post(GROQ_URL).respond(400, json={"error": {"message": "x" * 2000}})
    with pytest.raises(LLMError) as excinfo:
        await groq.generate("hi", model="openai/gpt-oss-120b")
    assert len(excinfo.value.message) < 500


async def test_adapter_errors_never_contain_the_api_key(
    mock_api: respx.MockRouter, gemini: GeminiClient
) -> None:
    """SEC-001: a secret must not reach an exception message or its context."""
    mock_api.post(GEMINI_URL).respond(403, json={"error": {"message": "bad key"}})
    with pytest.raises(LLMAuthError) as excinfo:
        await gemini.generate("hi", model="gemini-3.5-flash-lite")
    assert KEY.get_secret_value() not in str(excinfo.value)
    assert KEY.get_secret_value() not in repr(excinfo.value.context)
