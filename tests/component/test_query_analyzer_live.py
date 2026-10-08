"""Live query-analysis tests against a real model (``ARA_LIVE=1``; P21 acceptance on a live model).

Skipped unless ``ARA_LIVE=1`` and a Groq or Google key is configured. The SEC table is the recorded
real file (the live SEC fetch belongs to the SEC client, P07), so only the model is live. Each test
costs one short ``classify`` call, plus one repair call if the model's first reply is malformed.

This is the test that turns the SCRIPTED model outputs used offline into evidence: the same eight
challenge queries must classify to the same types with a real model behind the analyzer.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from agent.query_analyzer import QueryAnalyzer
from ara.config import get_settings
from ara.models.enums import QueryType
from tests.unit.query_support import FixedClock, config, load_cases, request, table

pytestmark = pytest.mark.live

CHALLENGES = [c for c in load_cases() if c["id"].startswith("c")]


@pytest.fixture
async def live_analyzer() -> AsyncIterator[QueryAnalyzer]:
    from agent.llm.gemini import GeminiClient
    from agent.llm.groq import GroqClient
    from agent.llm.router import LLMRouter

    settings = get_settings()
    if not (settings.groq_api_key or settings.google_api_key):
        pytest.skip("no LLM key configured")
    async with httpx.AsyncClient() as http:
        clients: dict[str, object] = {}
        if settings.groq_api_key:
            clients["groq"] = GroqClient(api_key=settings.groq_api_key, http_client=http)
        if settings.google_api_key:
            clients["gemini"] = GeminiClient(api_key=settings.google_api_key, http_client=http)
        router = LLMRouter.from_settings(settings, clients=clients)  # type: ignore[arg-type]
        yield QueryAnalyzer(llm=router, table=table(), config=config(), clock=FixedClock())


@pytest.mark.parametrize("case", CHALLENGES, ids=[c["id"] for c in CHALLENGES])
async def test_a_real_model_classifies_each_challenge_query(
    live_analyzer: QueryAnalyzer, case: dict[str, Any]
) -> None:
    result = await live_analyzer.analyze(request(str(case["query"])))
    if result.method == "heuristic":
        pytest.skip(f"no model reply was obtained: {[f.detail for f in result.flags]}")
    assert result.profile.query_type is QueryType(str(case["type"])), result.flags
    low, high = case["amb"]
    assert low <= result.profile.ambiguity <= high
    assert {e.ticker for e in result.profile.entities if e.ticker} == set(case["companies"])
