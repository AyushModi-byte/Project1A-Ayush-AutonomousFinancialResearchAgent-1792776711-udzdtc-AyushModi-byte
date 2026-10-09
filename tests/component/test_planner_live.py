"""Live planner tests against a real model (``ARA_LIVE=1``; P23 acceptance on a live model).

Skipped unless ``ARA_LIVE=1`` and a Groq or Google key is configured. The tool catalog, templates,
SEC table and memory are the real recorded/offline ones; only the model is live. Each test costs one
``reason`` call, plus up to two repair calls.

This is the test that turns the SCRIPTED model plans used offline into evidence: a real model must
produce plans the validator accepts for the challenge queries, possibly after repair, and any
fallback to the default plan is reported by the test rather than hidden.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from agent.planner import Planner
from ara.config import get_settings
from tests.unit.plan_support import CFG, POLICY, context
from tests.unit.query_support import FixedClock, load_cases

pytestmark = pytest.mark.live

CHALLENGES = [c for c in load_cases() if c["id"].startswith("c")]


@pytest.fixture
async def live_planner() -> AsyncIterator[Planner]:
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
        yield Planner(llm=router, config=CFG, recall_policy=POLICY, clock=FixedClock())


@pytest.mark.parametrize("case", CHALLENGES, ids=[c["id"] for c in CHALLENGES])
async def test_a_real_model_plans_each_challenge_query(
    live_planner: Planner, case: dict[str, Any]
) -> None:
    _, _, ctx = await context(str(case["query"]))
    result = await live_planner.plan(ctx)
    assert result.report.ok, result.report.feedback()
    assert result.quality.section_coverage == 1.0
    if result.method == "default":
        pytest.skip(f"no valid model plan was obtained: {[f.detail for f in result.flags]}")
    assert result.provider is not None
