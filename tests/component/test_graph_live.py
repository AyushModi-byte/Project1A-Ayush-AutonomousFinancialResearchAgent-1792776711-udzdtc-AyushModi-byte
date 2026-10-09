"""A live end-to-end run of the graph (``ARA_LIVE=1``; P25 acceptance on real providers).

Skipped unless ``ARA_LIVE=1`` and a Groq or Google key is configured. This spends free-tier quota:
one planning-free run of challenge query 1 costs the analyzer's single ``classify`` call, the
executor's ``reason`` turns (about two per step) and the tool calls the plan makes.

It is the test that turns the offline evidence (scripted models, recorded cassettes) into evidence
about real providers: the run must reach the end, write its artefacts, and keep every secret out of
them. A step failing because a provider had a bad day is reported by the summary, not hidden - the
assertions are about the skeleton, not about the content of the research.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ara.config import get_settings
from graph.runtime import LIVE, RunOptions
from scripts.research_run import run_research
from tests.unit.graph_support import MICROSOFT

pytestmark = pytest.mark.live


async def test_a_live_run_reaches_the_end_and_keeps_secrets_out_of_its_artefacts(
    tmp_path: Path,
) -> None:
    settings = get_settings()
    if not (settings.groq_api_key or settings.google_api_key):
        pytest.skip("no LLM key configured")
    result = await run_research(
        MICROSOFT,
        options=RunOptions(interactive=False, mode=LIVE),
        output_dir=tmp_path,
        use_memory=False,
    )
    assert result.summary_path.exists()
    assert result.state["tool_calls"]
    assert result.state["mode"] == LIVE
    artefacts = "".join(
        p.read_text("utf-8", errors="ignore")
        for p in tmp_path.rglob("*")
        if p.suffix != ".sqlite" and p.is_file()
    )
    for secret in (
        settings.groq_api_key,
        settings.google_api_key,
        settings.fmp_api_key,
        settings.tavily_api_key,
    ):
        if secret is not None:
            assert secret.get_secret_value() not in artefacts
