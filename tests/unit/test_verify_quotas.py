"""Tests for scripts/verify_quotas.py and the LLM client factory.

The offline path must open no socket at all (``pytest-socket`` enforces that), and the live path is
exercised through ``respx`` against the response shapes recorded in ``docs/API_VIABILITY.md``.
"""

import json
from collections.abc import Callable, Iterator

import httpx
import pytest
import respx

from agent.llm import build_default_clients
from agent.llm.gemini import GeminiClient
from agent.llm.groq import GroqClient
from ara.config import Settings
from scripts.verify_quotas import check_all, main, render_table

DUMMY_CREDENTIAL = "test-key-not-real"


@pytest.fixture
def mock_api() -> Iterator[respx.MockRouter]:
    """Intercept HTTP traffic for the live-path tests."""
    with respx.mock(assert_all_called=False) as router:
        yield router


# --------------------------------------------------------------------------- offline path
async def test_offline_report_covers_every_dependency(
    make_settings: Callable[..., Settings],
) -> None:
    reports = await check_all(make_settings(), live=False)
    providers = {report.provider for report in reports}
    assert providers == {
        "gemini",
        "groq",
        "openrouter",
        "mistral",
        "fmp",
        "tavily",
        "alphavantage",
        "newsapi",
        "sec",
    }


async def test_offline_report_marks_unconfigured_dependencies_skipped(
    make_settings: Callable[..., Settings],
) -> None:
    reports = await check_all(make_settings(), live=False)
    assert all(report.status == "skipped" for report in reports)
    assert all(not report.failed for report in reports)


async def test_offline_report_marks_configured_keys_not_checked(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", DUMMY_CREDENTIAL)
    reports = {report.provider: report for report in await check_all(make_settings(), live=False)}
    assert reports["groq"].status == "not-checked"
    assert reports["groq"].configured is True
    assert reports["gemini"].status == "skipped"


async def test_sec_report_shows_the_user_agent_when_configured(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "research@example.com")
    monkeypatch.setenv("SEC_APP_NAME", "ARA-1 Test")
    reports = {report.provider: report for report in await check_all(make_settings(), live=False)}
    assert reports["sec"].status == "ok"
    assert reports["sec"].detail == "User-Agent: ARA-1 Test research@example.com"


async def test_sec_report_explains_why_the_contact_address_matters(
    make_settings: Callable[..., Settings],
) -> None:
    reports = {report.provider: report for report in await check_all(make_settings(), live=False)}
    assert "contact address" in reports["sec"].detail


async def test_offline_report_never_contains_a_secret(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    for env_var in ("GOOGLE_API_KEY", "GROQ_API_KEY", "FMP_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.setenv(env_var, DUMMY_CREDENTIAL)
    reports = await check_all(make_settings(), live=False)
    rendered = render_table(reports, live=False)
    assert DUMMY_CREDENTIAL not in rendered


def test_table_mentions_how_to_run_the_live_check(
    make_settings: Callable[..., Settings],
) -> None:
    import asyncio

    reports = asyncio.run(check_all(make_settings(), live=False))
    rendered = render_table(reports, live=False)
    assert "ARA_LIVE=1" in rendered
    assert "docs/API_VIABILITY.md" in rendered


# --------------------------------------------------------------------------- CLI
def test_main_offline_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "offline: key presence only" in capsys.readouterr().out


def test_main_json_output_is_machine_readable(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert {entry["provider"] for entry in payload} >= {"groq", "gemini", "sec"}
    assert all("quota" in entry for entry in payload)


def test_main_require_llm_fails_without_any_key(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--require-llm"]) == 2
    assert "No LLM provider is configured" in capsys.readouterr().err


def test_main_require_llm_passes_with_one_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", DUMMY_CREDENTIAL)
    assert main(["--require-llm"]) == 0
    capsys.readouterr()


# --------------------------------------------------------------------------- live path
async def test_live_check_reads_groq_rate_limit_headers(
    monkeypatch: pytest.MonkeyPatch,
    make_settings: Callable[..., Settings],
    mock_api: respx.MockRouter,
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", DUMMY_CREDENTIAL)
    mock_api.post("https://api.groq.com/openai/v1/chat/completions").respond(
        200,
        json={"choices": [{"message": {"content": "ok"}}]},
        headers={
            "x-ratelimit-limit-requests": "1000",
            "x-ratelimit-remaining-requests": "998",
            "x-ratelimit-limit-tokens": "8000",
            "x-ratelimit-remaining-tokens": "7900",
        },
    )
    reports = {report.provider: report for report in await check_all(make_settings(), live=True)}
    assert reports["groq"].status == "ok"
    assert reports["groq"].quota["remaining-requests"] == "998"
    assert reports["groq"].quota["limit-tokens"] == "8000"


async def test_live_check_computes_tavily_remaining_credits(
    monkeypatch: pytest.MonkeyPatch,
    make_settings: Callable[..., Settings],
    mock_api: respx.MockRouter,
) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", DUMMY_CREDENTIAL)
    mock_api.get("https://api.tavily.com/usage").respond(
        200,
        json={
            "key": {"usage": 12},
            "account": {"current_plan": "Researcher", "plan_usage": 37, "plan_limit": 1000},
        },
    )
    reports = {report.provider: report for report in await check_all(make_settings(), live=True)}
    assert reports["tavily"].quota == {
        "plan": "Researcher",
        "used": "37",
        "limit": "1000",
        "remaining": "963",
    }


async def test_live_check_reports_a_groq_429_without_failing(
    monkeypatch: pytest.MonkeyPatch,
    make_settings: Callable[..., Settings],
    mock_api: respx.MockRouter,
) -> None:
    """A 429 still carries the limit headers, which is the information we came for."""
    monkeypatch.setenv("GROQ_API_KEY", DUMMY_CREDENTIAL)
    mock_api.post("https://api.groq.com/openai/v1/chat/completions").respond(
        429,
        json={"error": {"message": "rate limit"}},
        headers={"x-ratelimit-remaining-requests": "0"},
    )
    reports = {report.provider: report for report in await check_all(make_settings(), live=True)}
    assert reports["groq"].status == "ok"
    assert "exhausted" in reports["groq"].detail
    assert reports["groq"].quota["remaining-requests"] == "0"


async def test_live_check_marks_a_rejected_key_as_failed(
    monkeypatch: pytest.MonkeyPatch,
    make_settings: Callable[..., Settings],
    mock_api: respx.MockRouter,
) -> None:
    monkeypatch.setenv("FMP_API_KEY", DUMMY_CREDENTIAL)
    mock_api.get("https://financialmodelingprep.com/stable/profile").respond(
        401, json={"Error Message": "Invalid API KEY"}
    )
    reports = {report.provider: report for report in await check_all(make_settings(), live=True)}
    assert reports["fmp"].failed is True
    assert "401" in reports["fmp"].detail


async def test_live_check_counts_callable_gemini_models(
    monkeypatch: pytest.MonkeyPatch,
    make_settings: Callable[..., Settings],
    mock_api: respx.MockRouter,
) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", DUMMY_CREDENTIAL)
    mock_api.get("https://generativelanguage.googleapis.com/v1beta/models").respond(
        200,
        json={
            "models": [
                {
                    "name": "models/gemini-3.8-flash",
                    "supportedGenerationMethods": ["generateContent"],
                },
                {
                    "name": "models/gemini-embedding-2",
                    "supportedGenerationMethods": ["embedContent"],
                },
            ]
        },
    )
    reports = {report.provider: report for report in await check_all(make_settings(), live=True)}
    assert reports["gemini"].quota["models_with_generateContent"] == "1"
    assert "AI Studio" in reports["gemini"].detail


async def test_live_check_reports_alphavantage_quota_notice_as_failure(
    monkeypatch: pytest.MonkeyPatch,
    make_settings: Callable[..., Settings],
    mock_api: respx.MockRouter,
) -> None:
    """Alpha Vantage answers HTTP 200 with an explanatory body when the quota is gone."""
    monkeypatch.setenv("ALPHAVANTAGE_API_KEY", DUMMY_CREDENTIAL)
    mock_api.get("https://www.alphavantage.co/query").respond(
        200, json={"Information": "the standard API rate limit is 25 requests per day"}
    )
    reports = {report.provider: report for report in await check_all(make_settings(), live=True)}
    assert reports["alphavantage"].failed is True
    assert "25 requests per day" in reports["alphavantage"].detail


async def test_live_check_reads_openrouter_free_model_counter(
    monkeypatch: pytest.MonkeyPatch,
    make_settings: Callable[..., Settings],
    mock_api: respx.MockRouter,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", DUMMY_CREDENTIAL)
    mock_api.get("https://openrouter.ai/api/v1/key").respond(
        200,
        json={"data": {"free_model_daily_requests": {"used": 3, "limit": 50, "remaining": 47}}},
    )
    reports = {report.provider: report for report in await check_all(make_settings(), live=True)}
    assert reports["openrouter"].quota["remaining"] == "47"


async def test_live_check_skips_dependencies_without_a_key(
    make_settings: Callable[..., Settings], mock_api: respx.MockRouter
) -> None:
    reports = await check_all(make_settings(), live=True)
    assert all(report.status == "skipped" for report in reports)
    assert not mock_api.calls


async def test_failed_dependency_is_listed_in_the_table(
    monkeypatch: pytest.MonkeyPatch,
    make_settings: Callable[..., Settings],
    mock_api: respx.MockRouter,
) -> None:
    monkeypatch.setenv("TAVILY_API_KEY", DUMMY_CREDENTIAL)
    mock_api.get("https://api.tavily.com/usage").mock(side_effect=httpx.ConnectError("dns"))
    reports = await check_all(make_settings(), live=True)
    rendered = render_table(reports, live=True)
    assert "FAILED: tavily" in rendered


# --------------------------------------------------------------------------- client factory
def test_factory_builds_nothing_without_keys(make_settings: Callable[..., Settings]) -> None:
    assert build_default_clients(make_settings()) == {}


async def test_factory_builds_only_configured_adapters(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", DUMMY_CREDENTIAL)
    async with httpx.AsyncClient() as http:
        clients = build_default_clients(make_settings(), http_client=http)
        assert set(clients) == {"groq"}
        assert isinstance(clients["groq"], GroqClient)


async def test_factory_builds_both_adapters_when_both_keys_exist(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", DUMMY_CREDENTIAL)
    monkeypatch.setenv("GOOGLE_API_KEY", DUMMY_CREDENTIAL)
    async with httpx.AsyncClient() as http:
        clients = build_default_clients(make_settings(), http_client=http)
        assert isinstance(clients["gemini"], GeminiClient)
        assert isinstance(clients["groq"], GroqClient)


async def test_factory_ignores_providers_without_an_adapter(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    """OpenRouter and Mistral are configuration-only in P02 (API_VIABILITY.md §10 and §11)."""
    monkeypatch.setenv("OPENROUTER_API_KEY", DUMMY_CREDENTIAL)
    monkeypatch.setenv("MISTRAL_API_KEY", DUMMY_CREDENTIAL)
    async with httpx.AsyncClient() as http:
        assert build_default_clients(make_settings(), http_client=http) == {}
