"""``run_research`` and ``resume_research`` end to end over the recordings (P25 validation)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import SecretStr

from ara.config import Settings
from ara.errors import ConfigError, InvalidRequestError
from ara.models.enums import SpanKind, StepStatus, Urgency
from ara.tracing import Span
from graph.runtime import LIVE, OFFLINE_REPLAY, TEST, RunOptions
from scripts.research_run import RunResult, default_output_dir, resume_research, run_research
from tests.unit.disambig_support import MARKETS
from tests.unit.graph_support import MICROSOFT

OFFLINE = RunOptions(interactive=False, mode=OFFLINE_REPLAY)


async def offline_run(
    tmp_path: Path, query: str = MICROSOFT, options: RunOptions = OFFLINE, **kw: object
) -> RunResult:
    return await run_research(query, options=options, output_dir=tmp_path, use_memory=False, **kw)  # type: ignore[arg-type]


# ------------------------------------------------------------------- the P25 validation run
async def test_the_microsoft_query_runs_on_cassettes_and_produces_a_valid_trace(
    tmp_path: Path,
) -> None:
    updates: list[str] = []
    result = await offline_run(tmp_path, on_update=lambda node, _: updates.append(node))

    assert updates[0] == "intake"
    assert updates[-1] == "memory_writer"
    # The artefacts exist.
    assert result.summary_path == tmp_path / "run_summary.md"
    assert result.state_path == tmp_path / "state.json"
    assert (tmp_path / "checkpoints.sqlite").exists()
    assert (tmp_path / "run.log").stat().st_size > 0
    # The trace is valid JSONL, one Blueprint-§12 span per line.
    assert result.trace_path is not None
    spans = [
        Span.from_line(line) for line in Path(result.trace_path).read_text("utf-8").splitlines()
    ]
    assert spans[0].kind is SpanKind.QUERY
    assert {s.kind for s in spans} >= {SpanKind.TOOL_CALL, SpanKind.THOUGHT, SpanKind.PLAN}
    assert all(s.ts_end is not None for s in spans)
    ids = {s.span_id for s in spans}
    assert all(s.parent_id is None or s.parent_id in ids for s in spans)
    # Real recorded data answered at least one step.
    statuses = dict(result.state["step_status"])
    assert StepStatus.DONE in statuses.values()
    assert result.state["tool_calls"]


async def test_the_summary_is_bannered_as_a_replay_and_points_at_the_report(tmp_path: Path) -> None:
    result = await offline_run(tmp_path)
    text = result.summary_path.read_text("utf-8")
    assert "OFFLINE REPLAY" in text
    assert "This is the run record, not the report" in text
    assert "no language model" in text
    assert MICROSOFT in text
    assert result.state["mode"] == OFFLINE_REPLAY


async def test_requests_with_no_recording_are_listed_not_hidden(tmp_path: Path) -> None:
    result = await offline_run(tmp_path)
    text = result.summary_path.read_text("utf-8")
    assert result.replay_misses
    assert "Requests with no recording" in text
    assert all(miss in text for miss in set(result.replay_misses))


async def test_the_state_dump_matches_the_summary_and_holds_no_secret(tmp_path: Path) -> None:
    result = await offline_run(tmp_path)
    raw = result.state_path.read_text("utf-8")
    data = json.loads(raw)
    assert data["session_id"] == result.session_id
    assert "offline-replay-placeholder" not in raw  # the placeholder key never reaches artefacts
    log = (tmp_path / "run.log").read_text("utf-8")
    assert "offline-replay-placeholder" not in log


async def test_a_run_writes_nothing_outside_its_output_directory(tmp_path: Path) -> None:
    before = {p for p in Path.cwd().glob("*") if p.is_file()}
    await offline_run(tmp_path)
    assert {p for p in Path.cwd().glob("*") if p.is_file()} == before


# ---------------------------------------------------------------------------- options
async def test_urgency_reaches_the_request_and_the_deadline(tmp_path: Path) -> None:
    urgent = RunOptions(interactive=False, mode=OFFLINE_REPLAY, urgency=Urgency.URGENT)
    result = await offline_run(tmp_path, options=urgent)
    request = result.state["request"]
    assert request.urgency is Urgency.URGENT
    assert request.deadline is not None
    assert (request.deadline - request.received_at).total_seconds() == 3600


async def test_a_clarifying_question_is_asked_once_and_the_answer_used(tmp_path: Path) -> None:
    asked: list[str] = []

    async def answer(question: str, options: list[str]) -> str:
        asked.append(question)
        return "3"

    interactive = RunOptions(interactive=True, mode=OFFLINE_REPLAY)
    result = await offline_run(tmp_path, MARKETS, interactive, answer=answer)
    assert len(asked) == 1
    decision = result.state["decision"]
    assert decision is not None
    assert decision.chosen == "Crypto-asset markets"


async def test_non_interactive_mode_assumes_instead_of_asking(tmp_path: Path) -> None:
    result = await offline_run(tmp_path, MARKETS)
    decision = result.state["decision"]
    assert decision is not None
    assert decision.would_have_asked
    assert result.state["assumptions"]


async def test_an_empty_query_is_refused_with_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(InvalidRequestError, match="empty"):
        await offline_run(tmp_path, "   ")


async def test_fault_injection_runs_to_the_end_and_marks_injected_failures(tmp_path: Path) -> None:
    faulty = RunOptions(interactive=False, mode=OFFLINE_REPLAY, fault_profile="challenge_8")
    result = await offline_run(tmp_path, options=faulty)
    spans = [
        Span.from_line(line) for line in Path(result.trace_path or "").read_text().splitlines()
    ]
    injected = [s for s in spans if s.kind is SpanKind.INJECTED_FAULT]
    calls = result.state["tool_calls"]
    # An injected fault either surfaces as a failed call or, when the fallback chain recovers it,
    # as a served fallback whose disclosure names the failure; none is invisible.
    surfaced = [c for c in calls if "injected" in (c.result.error or "").lower()]
    recovered = [c for c in calls if "injected" in (c.result.disclosure or "").lower()]
    assert len(injected) >= len(surfaced) + len(recovered)
    assert injected


# ---------------------------------------------------------------------------- modes and paths
async def test_a_live_run_with_no_model_key_is_refused_before_any_call(tmp_path: Path) -> None:
    keyless = Settings(
        sec_contact_email="a@example.invalid", google_api_key=None, groq_api_key=None
    )
    with pytest.raises(ConfigError, match="LLM provider key"):
        await run_research(
            "Describe Microsoft.",
            options=RunOptions(mode=LIVE),
            output_dir=tmp_path,
            settings=keyless,
        )


async def test_a_run_mode_the_cli_cannot_run_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not runnable"):
        await run_research("q", options=RunOptions(mode=TEST), output_dir=tmp_path)


def test_the_default_output_directory_is_under_results_runs() -> None:
    settings = Settings(sec_contact_email="a@example.invalid", fmp_api_key=SecretStr("k"))
    path = default_output_dir(settings, "ses_abc")
    assert path.parts[-3:] == ("results", "runs", "ses_abc")
    assert path.is_absolute()


# ---------------------------------------------------------------------------- resume
async def test_resuming_a_finished_run_returns_its_state_without_repeating_it(
    tmp_path: Path,
) -> None:
    first = await offline_run(tmp_path)
    spans_before = Path(first.trace_path or "").read_text("utf-8").count("\n")
    again = await resume_research(
        first.session_id, output_dir=tmp_path, mode=OFFLINE_REPLAY, use_memory=False
    )
    assert again.state["step_status"] == first.state["step_status"]
    assert again.state["query_raw"] == MICROSOFT
    assert Path(again.trace_path or "").read_text("utf-8").count("\n") == spans_before


async def test_resuming_with_no_checkpoint_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="No checkpoint"):
        await resume_research("ses_nothing", output_dir=tmp_path, mode=OFFLINE_REPLAY)


async def test_resuming_an_unknown_session_is_a_configuration_error(tmp_path: Path) -> None:
    await offline_run(tmp_path)
    with pytest.raises(ConfigError, match="has no run"):
        await resume_research("ses_unknown", output_dir=tmp_path, mode=OFFLINE_REPLAY)
