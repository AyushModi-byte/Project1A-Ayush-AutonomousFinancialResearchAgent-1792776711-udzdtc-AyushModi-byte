"""Live smoke tests against the real providers (``make live`` / ``ARA_LIVE=1``).

These are the only tests in the suite that open a socket, and they are skipped unless ``ARA_LIVE=1``
(``tests/conftest.py``). They exist to catch free-tier drift early — a retired model, a rotated key,
a changed response shape — which the cassette tests cannot see by construction.

Quota cost is kept deliberately tiny: a handful of requests against a 1,000/day Groq budget. The
suite asserts on *shape*, never on a financial value, so it cannot fail because the world moved.
"""

import httpx
import pytest
from pydantic import BaseModel

from agent.llm import build_default_clients
from agent.llm.router import LLMRouter
from ara.config import get_settings, load_models_config
from ara.errors import LLMError
from scripts.verify_quotas import check_all

pytestmark = pytest.mark.live


class Label(BaseModel):
    """Tiny schema: the smallest structured request that still proves the path works."""

    sentiment: str
    confident: bool


async def test_at_least_one_llm_provider_is_configured() -> None:
    assert get_settings().require_llm_provider()


async def test_quota_check_reaches_every_configured_dependency() -> None:
    """Fails if a key was revoked or a provider changed its response shape."""
    settings = get_settings()
    reports = await check_all(settings, live=True)
    failures = {report.provider: report.detail for report in reports if report.failed}
    assert not failures, f"live quota check failed for: {failures}"
    checked = [report for report in reports if report.status == "ok"]
    assert checked, "no dependency was verified; is .env populated?"


async def test_groq_reports_remaining_quota_in_headers() -> None:
    """docs/API_VIABILITY.md §4 claims Groq sends a quota snapshot on every response."""
    settings = get_settings()
    if "groq" not in settings.configured_llm_providers():
        pytest.skip("GROQ_API_KEY not configured")
    reports = {report.provider: report for report in await check_all(settings, live=True)}
    quota = reports["groq"].quota
    assert "limit-tokens" in quota
    assert "remaining-requests" in quota
    assert int(quota["remaining-requests"]) >= 0


async def test_router_produces_a_validated_model_from_a_real_provider() -> None:
    """The end-to-end P02 path: settings -> adapter -> router -> schema-valid Pydantic model."""
    settings = get_settings()
    async with httpx.AsyncClient() as http:
        clients = build_default_clients(settings, http_client=http)
        if not clients:
            pytest.skip("no LLM adapter is configured")
        router = LLMRouter.from_settings(
            settings, clients=clients, config=load_models_config(settings.config_dir)
        )
        result = await router.generate_model(
            "classify",
            "Classify the tone of this sentence as positive, negative or neutral, and say whether "
            "you are confident. Sentence: 'Results were in line with expectations.'",
            Label,
        )
    assert result.value.sentiment
    assert result.provider in clients
    assert result.usage.billed_tokens > 0
    assert router.last_attempts[-1].outcome == "ok"


async def test_router_falls_through_when_the_first_model_does_not_exist() -> None:
    """Proves cross-provider fall-through on a real permanent failure, not a mocked one."""
    settings = get_settings()
    config = load_models_config(settings.config_dir).model_copy(deep=True)
    candidates = list(config.routes["classify"])
    if len(candidates) < 2:
        pytest.skip("need at least two candidates to test fall-through")
    broken = candidates[0].model_copy(update={"model": "definitely-not-a-real-model-xyz"})
    routes = {**config.routes, "classify": [broken, *candidates[1:]]}
    patched = config.model_copy(update={"routes": routes})
    async with httpx.AsyncClient() as http:
        clients = build_default_clients(settings, http_client=http)
        if len(clients) < 1:
            pytest.skip("no LLM adapter is configured")
        router = LLMRouter(clients=clients, config=patched)
        try:
            result = await router.generate("classify", "Reply with the single word OK.")
        except LLMError as exc:  # every candidate was unavailable; still a valid observation
            pytest.skip(f"all candidates failed live: {exc.message}")
    assert result.model != broken.model
    assert router.last_attempts[0].outcome == "permanent"
    assert router.last_attempts[-1].outcome == "ok"
