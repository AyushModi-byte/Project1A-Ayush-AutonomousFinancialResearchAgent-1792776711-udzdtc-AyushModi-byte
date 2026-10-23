"""A live end-to-end run to a verified report (``ARA_LIVE=1``; P37 acceptance on real providers).

Skipped unless ``ARA_LIVE=1`` and a Groq or Google key is configured. This spends free-tier quota:
the Challenge 1 query costs the analyzer's classification, the planner and executor turns and the
tool calls the plan makes. The assertions are about the pipeline, not about the company: the report
exists, says it is live, traces every statement to a record the run holds, and no secret reaches any
artefact. A source failing is disclosed in the report; it is not a test failure.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ara.config import get_settings
from graph.challenges import load_challenge
from graph.runtime import LIVE, RunOptions
from scripts.run_challenge import run_challenge

# enable_socket: addopts allow only loopback hosts; this is the real-network test.
pytestmark = [pytest.mark.live, pytest.mark.enable_socket]


async def test_a_live_challenge_one_run_writes_a_traced_report_and_leaks_no_secret(
    tmp_path: Path,
) -> None:
    settings = get_settings()
    if not (settings.groq_api_key or settings.google_api_key):
        pytest.skip("no LLM key configured")
    result = await run_challenge(
        query=load_challenge(1).query,
        options=RunOptions(interactive=False, mode=LIVE),
        output_dir=tmp_path,
        use_memory=False,
    )
    report = result.state["final_report"]
    assert report is not None
    assert report.markdown
    assert "replayed recorded provider responses" not in report.markdown
    assert result.state["mode"] == LIVE
    claims = {c.claim_id for c in result.state.get("verified_claims", ())}
    stated = [
        s.claim_id
        for node in report.sections
        for block in node.blocks
        for s in getattr(block, "statements", ())
    ]
    assert all(claim_id in claims for claim_id in stated)
    for name in ("report.md", "trace.jsonl", "state.json"):
        assert (tmp_path / name).stat().st_size > 0
    artefacts = "".join(
        p.read_text("utf-8", errors="ignore")
        for p in tmp_path.rglob("*")
        if p.suffix not in {".sqlite", ".png"} and p.is_file()
    )
    assert not re.search(r"(?i)authorization\s*[:=]\s*bearer\s+\S+", artefacts)
    for secret in (
        settings.groq_api_key,
        settings.google_api_key,
        settings.fmp_api_key,
        settings.tavily_api_key,
    ):
        if secret is not None:
            assert secret.get_secret_value() not in artefacts
