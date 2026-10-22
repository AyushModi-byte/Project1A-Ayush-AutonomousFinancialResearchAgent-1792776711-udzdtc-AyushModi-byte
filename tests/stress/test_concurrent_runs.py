"""Whole-graph stress: concurrent runs, every API down, quota exhaustion mid-run (P50).

Each run here is a real offline-replay run of the full graph (recorded HTTP, no key). The runs share
one process and one HTTP patch but nothing else: the assertions are that they stay apart (state,
trace ids, logs, reports), that the scheduler holds the limits it promises, and that failure of
every kind ends in an honest report rather than a crash.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from agent.run_queue import RunScheduler, SchedulerConfig
from ara.errors import QueueFullError
from ara.models.enums import Urgency
from graph.challenges import load_challenge
from graph.runtime import OFFLINE_REPLAY, RunOptions
from scripts.offline_replay import offline_settings
from scripts.stress_runs import (
    BatchRun,
    RunOutcome,
    config_with_fmp_limit,
    isolation_findings,
    run_batch,
)

pytestmark = [pytest.mark.stress, pytest.mark.slow]

C1 = load_challenge(1).query
MSFT = "Describe Microsoft."
OPTIONS = RunOptions(interactive=False, mode=OFFLINE_REPLAY)
DOWN = RunOptions(interactive=False, mode=OFFLINE_REPLAY, fault_profile="all_down")


def runs(prefix: str, options: RunOptions, queries: tuple[str, ...]) -> list[BatchRun]:
    return [BatchRun(f"{prefix}{i}", q, options) for i, q in enumerate(queries)]


def reports(outcomes: list[RunOutcome]) -> list[RunOutcome]:
    assert all(o.error is None for o in outcomes), [str(o.error) for o in outcomes if o.error]
    assert all(o.report_markdown for o in outcomes)
    return outcomes


@pytest.fixture(scope="module")
def five(tmp_path_factory: pytest.TempPathFactory) -> tuple[list[RunOutcome], RunScheduler]:
    """One batch of five requests at once, shared by the tests (the runs are the slow part)."""
    scheduler = RunScheduler()
    batch = runs("five", OPTIONS, (C1, C1, C1, MSFT, "Describe Apple Inc."))
    outcomes = asyncio.run(run_batch(batch, tmp_path_factory.mktemp("five"), scheduler=scheduler))
    return outcomes, scheduler


async def test_five_concurrent_runs_all_finish_and_the_scheduler_ran_them_together(
    five: tuple[list[RunOutcome], RunScheduler],
) -> None:
    outcomes, scheduler = five
    reports(outcomes)
    snap = scheduler.snapshot()
    assert (snap.peak_running, snap.completed, snap.failed, snap.running) == (5, 5, 0, 0)
    assert snap.started_immediately == 5  # none had to wait: NFR-005


async def test_five_concurrent_runs_stay_apart(
    five: tuple[list[RunOutcome], RunScheduler],
) -> None:
    """Unique session and trace ids, each trace and log holding only its own run, each state its own
    query, and identical requests producing identical reports (replay is deterministic)."""
    assert isolation_findings(five[0]) == []


async def test_a_concurrent_run_matches_the_same_request_run_alone(
    five: tuple[list[RunOutcome], RunScheduler], tmp_path: Path
) -> None:
    solo = reports(await run_batch(runs("solo", OPTIONS, (C1,)), tmp_path))[0]
    together = five[0][0]
    assert together.run.query == solo.run.query
    from scripts.stress_runs import digest

    assert digest(together.report_markdown) == digest(solo.report_markdown)


async def test_different_requests_get_different_reports_with_their_own_subject(
    five: tuple[list[RunOutcome], RunScheduler],
) -> None:
    by_label = {o.run.label: o for o in five[0]}
    apple, msft = by_label["five4"].report_markdown, by_label["five3"].report_markdown
    assert apple != msft
    assert "Apple" in apple
    assert "Apple Inc" not in msft  # no text from the neighbouring run


async def test_a_request_that_arrives_when_everything_is_busy_waits_or_is_refused(
    tmp_path: Path,
) -> None:
    """Two slots, a line of two, five requests at once: four run (two at a time), one is refused."""
    scheduler = RunScheduler(
        SchedulerConfig(
            max_concurrent=2,
            max_queued=2,
            max_wait_s=600,
            priority=(Urgency.CRITICAL, Urgency.URGENT, Urgency.STANDARD),
        )
    )
    outcomes = await run_batch(runs("queue", OPTIONS, (MSFT,) * 5), tmp_path, scheduler=scheduler)
    refused = [o for o in outcomes if isinstance(o.error, QueueFullError)]
    served = [o for o in outcomes if o.result is not None]
    assert (len(served), len(refused)) == (4, 1)
    snap = scheduler.snapshot()
    assert (snap.peak_running, snap.peak_queued, snap.refused_full) == (2, 2, 1)
    assert isolation_findings(served) == []


async def test_five_concurrent_runs_with_every_api_down_end_in_honest_partial_reports(
    tmp_path: Path,
) -> None:
    outcomes = reports(
        await run_batch(runs("down", DOWN, (C1, MSFT, MSFT, "Describe Apple Inc.", C1)), tmp_path)
    )
    for o in outcomes:
        assert o.result is not None
        state = o.result.state
        assert not any(c.result.succeeded for c in state["tool_calls"])  # nothing was fetched
        assert not state.get("evidence")
        degradation = state["degradation"]
        assert degradation is not None
        assert degradation.gap_sections  # and the gaps are named
        assert "This report is incomplete." in o.report_markdown
    assert isolation_findings(outcomes) == []


async def test_a_provider_allowance_that_runs_out_mid_run_is_disclosed_and_the_run_finishes(
    tmp_path: Path,
) -> None:
    settings = offline_settings(config_with_fmp_limit(tmp_path, 1))
    batch = [BatchRun("quota", C1, OPTIONS, settings)]
    (outcome,) = reports(await run_batch(batch, tmp_path / "out"))
    assert outcome.result is not None
    errors = outcome.result.state["errors"]
    spent = [e for e in errors if "allowance" in (e.message or "")]
    assert spent, "the run should have hit the one-request allowance of fmp"
    assert all(e.disclosed for e in spent if not e.recovered)
    # the reader is told which source ran out, and what served the answer instead
    methodology = outcome.report_markdown.split("## Research Methodology")[1].split("\n## ")[0]
    assert "quota_exhausted: fmp requests allowance" in methodology
    assert "| financial_data_api | quota_exhausted | no |" in methodology
    assert "recovered (fallback:financial_data_api:sec_xbrl)" in methodology
    assert methodology.count("Confidence reduced by 0.05.") == 1
