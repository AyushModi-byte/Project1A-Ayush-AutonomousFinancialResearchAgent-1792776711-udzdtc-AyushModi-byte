"""Live executor test against a real model (``ARA_LIVE=1``; P24 acceptance on a live model).

Skipped unless ``ARA_LIVE=1`` and a Groq or Google key is configured. The registry is the real
manifest with a stub ``web_search`` that echoes (no network tool call); only the model is live. One
step costs one to three ``reason`` calls.

This turns the SCRIPTED turns used offline into evidence about whether a real model follows the turn
schema. A step that ends FAILED is reported with its disclosed error rather than hidden.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest

from agent.core import StepExecutor
from ara.config import get_settings
from ara.models.enums import StepStatus
from tests.unit.exec_support import build, make_registry
from tests.unit.plan_support import step

pytestmark = pytest.mark.live


@pytest.fixture
async def live_router() -> AsyncIterator[object]:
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
        yield LLMRouter.from_settings(settings, clients=clients)  # type: ignore[arg-type]


async def test_a_real_model_completes_a_one_tool_step(live_router: object) -> None:
    executor: StepExecutor = build(live_router, make_registry())  # type: ignore[arg-type]
    run = await executor.run_step(step("s1", ("web_search", "financial_data_api")))
    assert run.status in {StepStatus.DONE, StepStatus.FAILED}, run.status
    assert len(run.thoughts) <= 3
    if run.status is StepStatus.FAILED:
        pytest.fail(f"real model did not complete the step: {run.error}")
