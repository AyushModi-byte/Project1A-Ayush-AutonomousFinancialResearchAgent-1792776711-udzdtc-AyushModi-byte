"""The queueing policy for a request that arrives while others run (P50; ADR-137; source B4.1)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import pytest

from agent.run_queue import RunScheduler, SchedulerConfig, load_scheduler_config
from ara.errors import AdmissionError, ConfigError, QueueFullError, QueueTimeoutError
from ara.models.enums import Urgency

pytestmark = pytest.mark.stress


def scheduler(
    *, slots: int = 2, line: int = 3, wait_s: float = 5.0, config: SchedulerConfig | None = None
) -> RunScheduler:
    return RunScheduler(
        config
        or SchedulerConfig(
            max_concurrent=slots,
            max_queued=line,
            max_wait_s=wait_s,
            priority=(Urgency.CRITICAL, Urgency.URGENT, Urgency.STANDARD),
        )
    )


class Gate:
    """Jobs that record when they start and finish only when released."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.release = asyncio.Event()

    def job(self, name: str) -> Callable[[], Awaitable[str]]:
        async def run() -> str:
            self.started.append(name)
            await self.release.wait()
            return name

        return run


async def settle() -> None:
    """Let every ready task run (no real waiting)."""
    for _ in range(10):
        await asyncio.sleep(0)


def spawn(
    sched: RunScheduler, gate: Gate, name: str, urgency: Urgency = Urgency.STANDARD
) -> asyncio.Task[str]:
    return asyncio.create_task(sched.run(gate.job(name), urgency=urgency))


async def test_requests_within_capacity_start_at_once() -> None:
    sched, gate = scheduler(), Gate()
    tasks = [spawn(sched, gate, n) for n in "ab"]
    await settle()
    assert gate.started == ["a", "b"]
    assert sched.snapshot().running == 2
    gate.release.set()
    assert await asyncio.gather(*tasks) == ["a", "b"]
    assert sched.snapshot().running == 0


async def test_a_request_beyond_capacity_waits_and_starts_when_a_slot_frees_in_arrival_order() -> (
    None
):
    sched, gate = scheduler(slots=1), Gate()
    first = spawn(sched, gate, "first")
    await settle()
    second, third = spawn(sched, gate, "second"), spawn(sched, gate, "third")
    await settle()
    assert gate.started == ["first"]
    assert sched.snapshot().queued == 2
    gate.release.set()
    await asyncio.gather(first, second, third)
    assert gate.started == ["first", "second", "third"]


async def test_the_most_urgent_waiting_request_goes_first_then_the_earliest() -> None:
    sched, gate = scheduler(slots=1, line=4), Gate()
    running = spawn(sched, gate, "running")
    await settle()
    waiting = [
        spawn(sched, gate, "standard-1", Urgency.STANDARD),
        spawn(sched, gate, "urgent", Urgency.URGENT),
        spawn(sched, gate, "standard-2", Urgency.STANDARD),
        spawn(sched, gate, "critical", Urgency.CRITICAL),
    ]
    await settle()
    gate.release.set()
    await asyncio.gather(running, *waiting)
    assert gate.started == ["running", "critical", "urgent", "standard-1", "standard-2"]


async def test_a_running_request_is_never_preempted_by_a_more_urgent_arrival() -> None:
    sched, gate = scheduler(slots=1), Gate()
    standard = spawn(sched, gate, "standard")
    await settle()
    critical = spawn(sched, gate, "critical", Urgency.CRITICAL)
    await settle()
    assert gate.started == ["standard"]
    gate.release.set()
    assert list(await asyncio.gather(standard, critical)) == ["standard", "critical"]


async def test_a_full_line_refuses_the_next_request_at_once_and_leaves_the_others_alone() -> None:
    sched, gate = scheduler(slots=1, line=2), Gate()
    tasks = [spawn(sched, gate, n) for n in ("run", "w1", "w2")]
    await settle()
    with pytest.raises(QueueFullError) as refused:
        await sched.run(gate.job("late"))
    assert isinstance(refused.value, AdmissionError)
    assert refused.value.transient  # try again later
    assert refused.value.context == {"running": 1, "queued": 2}
    assert "late" not in gate.started
    gate.release.set()
    assert await asyncio.gather(*tasks) == ["run", "w1", "w2"]
    assert sched.snapshot().refused_full == 1


async def test_a_zero_length_line_refuses_whatever_cannot_start() -> None:
    sched, gate = scheduler(slots=1, line=0), Gate()
    running = spawn(sched, gate, "run")
    await settle()
    with pytest.raises(QueueFullError):
        await sched.run(gate.job("other"))
    gate.release.set()
    await running


async def test_a_request_that_waits_too_long_is_dropped_and_the_slot_count_is_unharmed() -> None:
    sched, gate = scheduler(slots=1, wait_s=0.01), Gate()
    running = spawn(sched, gate, "run")
    await settle()
    with pytest.raises(QueueTimeoutError):
        await sched.run(gate.job("waits"))
    snap = sched.snapshot()
    assert (snap.running, snap.queued, snap.timed_out) == (1, 0, 1)
    gate.release.set()
    await running
    after = spawn(sched, Gate(), "later")
    await settle()
    assert sched.snapshot().running == 1  # the slot is usable again
    after.cancel()


async def test_a_failing_run_gives_its_slot_back_and_does_not_disturb_the_others() -> None:
    sched, gate = scheduler(slots=1), Gate()

    async def boom() -> str:
        raise RuntimeError("the run crashed")

    crashed = asyncio.create_task(sched.run(boom))
    waiting = spawn(sched, gate, "after")
    await settle()
    with pytest.raises(RuntimeError, match="crashed"):
        await crashed
    gate.release.set()
    assert await waiting == "after"
    snap = sched.snapshot()
    assert (snap.failed, snap.completed, snap.running) == (1, 1, 0)


async def test_a_cancelled_waiting_request_leaves_the_line() -> None:
    sched, gate = scheduler(slots=1), Gate()
    running = spawn(sched, gate, "run")
    await settle()
    leaver, stayer = spawn(sched, gate, "leaver"), spawn(sched, gate, "stayer")
    await settle()
    leaver.cancel()
    await settle()
    assert sched.snapshot().queued == 1
    gate.release.set()
    await asyncio.gather(running, stayer)
    assert gate.started == ["run", "stayer"]
    assert sched.snapshot().cancelled_waiting == 1


async def test_a_cancelled_running_request_gives_its_slot_to_the_next_waiter() -> None:
    sched, gate = scheduler(slots=1), Gate()
    running = spawn(sched, gate, "run")
    await settle()
    waiting = spawn(sched, gate, "next")
    await settle()
    running.cancel()
    await settle()
    assert gate.started == ["run", "next"]
    gate.release.set()
    assert await waiting == "next"


async def test_a_slot_handed_to_a_request_that_then_gives_up_is_passed_on() -> None:
    sched, gate = scheduler(slots=1), Gate()
    running = spawn(sched, gate, "run")
    await settle()
    leaver, stayer = spawn(sched, gate, "leaver"), spawn(sched, gate, "stayer")
    await settle()
    gate.release.set()  # the first run ends: the slot is handed to "leaver"...
    leaver.cancel()  # ...which is cancelled in the same turn
    results = await asyncio.gather(running, leaver, stayer, return_exceptions=True)
    assert results[0] == "run"
    assert isinstance(results[1], asyncio.CancelledError)
    assert results[2] == "stayer"
    assert sched.snapshot().running == 0


async def test_concurrency_never_exceeds_the_limit_under_load() -> None:
    sched = scheduler(slots=5, line=40)
    live = peak = 0

    async def job() -> int:
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        for _ in range(5):
            await asyncio.sleep(0)
        live -= 1
        return 1

    done = await asyncio.gather(*(sched.run(job) for _ in range(40)))
    assert sum(done) == 40
    assert peak == 5
    snap = sched.snapshot()
    assert (snap.running, snap.queued, snap.completed, snap.peak_running) == (0, 0, 40, 5)


def test_the_shipped_policy_runs_five_at_once_and_ranks_every_urgency() -> None:
    config = load_scheduler_config()
    assert config.max_concurrent == 5  # NFR-005
    assert [config.rank(u) for u in (Urgency.CRITICAL, Urgency.URGENT, Urgency.STANDARD)] == [
        0,
        1,
        2,
    ]


def test_a_policy_that_omits_an_urgency_is_rejected() -> None:
    with pytest.raises(ValueError, match="every urgency"):
        SchedulerConfig(max_concurrent=1, max_queued=1, max_wait_s=1.0, priority=(Urgency.URGENT,))


def test_a_missing_policy_file_is_a_config_error(tmp_path: object) -> None:
    from pathlib import Path

    with pytest.raises(ConfigError):
        load_scheduler_config(Path(str(tmp_path)))
