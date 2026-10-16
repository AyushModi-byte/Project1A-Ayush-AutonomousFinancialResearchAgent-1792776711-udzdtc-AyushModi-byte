"""End to end: a finished run finalises long-term memory and records its episode (P37 req. 3).

Offline replay of the Challenge 1 query with memory **on** (a temporary store, the local embedder):
evidence the run wrote is stored unverified while it runs, and only the records behind a claim the
verifier accepted are upgraded to ``verified=True`` at the end; the episode of the run is written to
episodic memory. Slow because every evidence record is embedded.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from ara.models.enums import Verdict
from ara.tracing import Span
from graph.challenges import load_challenge
from graph.runtime import OFFLINE_REPLAY, RunOptions
from scripts.research_run import RunResult
from scripts.run_challenge import run_challenge

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def remembered(tmp_path_factory: pytest.TempPathFactory) -> RunResult:
    options = RunOptions(interactive=False, mode=OFFLINE_REPLAY)
    return asyncio.run(
        run_challenge(
            query=load_challenge(1).query,
            options=options,
            output_dir=tmp_path_factory.mktemp("memory_on"),
            use_memory=True,
        )
    )


def vector_flags(path: Path) -> list[bool]:
    """The ``verified`` flag of every record in the vector store (read from Chroma's own file)."""
    found = rows(
        path / "chroma.sqlite3", "select bool_value from embedding_metadata where key = 'verified'"
    )
    return [bool(row[0]) for row in found]


def finalize_span(result: RunResult) -> Span:
    lines = (result.output_dir / "trace.jsonl").read_text("utf-8").splitlines()
    [span] = [s for s in map(Span.from_line, lines) if s.name == "memory_finalize"]
    return span


def rows(path: Path, sql: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(path)) as db:
        return db.execute(sql).fetchall()


def test_only_records_behind_accepted_claims_are_upgraded_to_verified(
    remembered: RunResult,
) -> None:
    state = remembered.state
    accepted = [
        r
        for r in state["verification_results"]
        if r.verdict in {Verdict.VERIFIED, Verdict.CORRECTED}
    ]
    assert accepted, "the run accepted no claim, so there is nothing to write back"
    span = finalize_span(remembered)
    assert span.attrs["claims_accepted"] > 0
    assert span.attrs["records_verified"] > 0

    store = remembered.output_dir / "data" / "statements.sqlite"
    flags = [
        json.loads(str(row[0]))["verified"]
        for row in rows(store, "select record_json from statements")
    ]
    # Numeric statements live in the structured store, text records in the vector store.
    vectors = vector_flags(remembered.output_dir / "data" / "chroma")
    assert sum(flags) + sum(vectors) == span.attrs["records_verified"]
    assert not all(flags), "evidence no accepted claim rests on must stay unverified"
    assert any(flags)


def test_the_run_s_episode_is_recorded_once_with_its_tools(remembered: RunResult) -> None:
    episodic = remembered.output_dir / "data" / "episodic.sqlite"
    episodes = rows(episodic, "select episode_id, session_id, episode_json from episodes")
    assert [(e[0], e[1]) for e in episodes] == [
        (f"ep-{remembered.session_id}", remembered.session_id)
    ]
    episode = json.loads(str(episodes[0][2]))
    used = {call.tool for call in remembered.state["tool_calls"]}
    assert set(episode["tool_sequence"]) == used
    assert finalize_span(remembered).attrs["episode_id"] == episodes[0][0]


def test_the_report_states_that_memory_was_consulted_first(remembered: RunResult) -> None:
    md = (remembered.output_dir / "report.md").read_text("utf-8")
    method = md.split("## Research Methodology\n", 1)[1].split("\n## ", 1)[0]
    assert "**Memory.**" in method
    assert "consulted before any external call" in method
    assert "disabled" not in method
