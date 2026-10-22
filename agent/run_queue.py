"""Admission and queueing of research requests (P50; ADR-137; PRD NFR-005, source B4.1).

A request that arrives while others are running is handled by a fixed policy, in the order:

1. **Run now** when fewer than ``max_concurrent`` runs are in flight.
2. **Wait** in a line of at most ``max_queued`` otherwise. When a slot frees the most urgent waiting
   request goes first (``priority``), the earliest arrival among equals; nothing running is
   preempted.
3. **Refuse** at once with :class:`~ara.errors.QueueFullError` when the line is full.
4. **Drop** a request that has waited ``max_wait_s`` with :class:`~ara.errors.QueueTimeoutError`.

A run that fails, or is cancelled, always gives its slot back, so one bad request cannot shrink the
capacity. A waiting request that is cancelled leaves the line. The scheduler owns slots only: each
run has its own state, trace, budget and output directory, and the shared quota store is what
keeps the runs together inside a provider's allowance.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, TypeVar

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError, QueueFullError, QueueTimeoutError
from ara.models.base import AraModel
from ara.models.enums import Urgency

__all__ = ["RunScheduler", "SchedulerConfig", "SchedulerSnapshot", "load_scheduler_config"]

SCHEDULER_FILE: Final[str] = "scheduler.yaml"
T = TypeVar("T")


class SchedulerConfig(AraModel):
    """``config/scheduler.yaml``."""

    version: int = 1
    max_concurrent: int = Field(ge=1, le=64)
    max_queued: int = Field(ge=0, le=1000)
    max_wait_s: float = Field(gt=0)
    priority: tuple[Urgency, ...]

    @model_validator(mode="after")
    def _every_urgency_is_ranked(self) -> SchedulerConfig:
        if set(self.priority) != set(Urgency) or len(self.priority) != len(Urgency):
            raise ValueError("priority must list every urgency exactly once")
        return self

    def rank(self, urgency: Urgency) -> int:
        """Return 0 for the most urgent."""
        return self.priority.index(urgency)


def load_scheduler_config(config_dir: Path | None = None) -> SchedulerConfig:
    """Load and validate ``config/scheduler.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / SCHEDULER_FILE
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        return SchedulerConfig.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"file": SCHEDULER_FILE}) from exc
    except (ValidationError, ValueError) as exc:
        raise ConfigError(
            f"{path.name} is invalid: {str(exc)[:400]}", context={"file": SCHEDULER_FILE}
        ) from exc


class SchedulerSnapshot(AraModel):
    """What the scheduler holds and has done, for the stress report."""

    running: int
    queued: int
    admitted: int
    started_immediately: int
    completed: int
    failed: int
    refused_full: int
    timed_out: int
    cancelled_waiting: int
    peak_running: int
    peak_queued: int


@dataclass(order=True, slots=True)
class _Waiter:
    rank: int
    seq: int
    grant: asyncio.Future[None] = field(compare=False)


class RunScheduler:
    """Runs jobs under the admission policy above.

    Args:
        config: The policy; ``config/scheduler.yaml`` by default.
    """

    def __init__(self, config: SchedulerConfig | None = None) -> None:
        self._config = config or load_scheduler_config()
        self._running = 0
        self._line: list[_Waiter] = []
        self._seq = itertools.count()
        self._counts = dict.fromkeys(SchedulerSnapshot.model_fields, 0)
        for key in ("running", "queued"):
            del self._counts[key]

    @property
    def config(self) -> SchedulerConfig:
        """The policy in force."""
        return self._config

    def snapshot(self) -> SchedulerSnapshot:
        """Return the current occupancy and the counts so far."""
        return SchedulerSnapshot(running=self._running, queued=len(self._line), **self._counts)

    async def run(
        self, job: Callable[[], Awaitable[T]], *, urgency: Urgency = Urgency.STANDARD
    ) -> T:
        """Wait for a slot if need be, run ``job``, and give the slot back.

        Raises:
            ara.errors.QueueFullError: No slot and no room in the line.
            ara.errors.QueueTimeoutError: The wait for a slot exceeded ``max_wait_s``.
            Exception: Whatever ``job`` raises; the slot is released first.
        """
        await self._acquire(urgency)
        try:
            result = await job()
        except BaseException:
            self._counts["failed"] += 1
            raise
        finally:
            self._release()
        self._counts["completed"] += 1
        return result

    async def _acquire(self, urgency: Urgency) -> None:
        if self._running < self._config.max_concurrent and not self._line:
            self._take()
            self._counts["started_immediately"] += 1
            return
        if len(self._line) >= self._config.max_queued:
            self._counts["refused_full"] += 1
            raise QueueFullError(
                f"all {self._config.max_concurrent} run slots are busy and {len(self._line)} "
                "requests are already waiting; try again shortly",
                context={"running": self._running, "queued": len(self._line)},
            )
        waiter = _Waiter(
            self._config.rank(urgency),
            next(self._seq),
            asyncio.get_running_loop().create_future(),
        )
        heapq.heappush(self._line, waiter)
        self._counts["peak_queued"] = max(self._counts["peak_queued"], len(self._line))
        try:
            await asyncio.wait_for(asyncio.shield(waiter.grant), self._config.max_wait_s)
        except TimeoutError:
            self._leave(waiter)
            self._counts["timed_out"] += 1
            raise QueueTimeoutError(
                f"waited {self._config.max_wait_s:g} s for a run slot; try again shortly",
                context={"waited_s": self._config.max_wait_s},
            ) from None
        except asyncio.CancelledError:
            self._leave(waiter)
            self._counts["cancelled_waiting"] += 1
            raise

    def _take(self) -> None:
        self._running += 1
        self._counts["admitted"] += 1
        self._counts["peak_running"] = max(self._counts["peak_running"], self._running)

    def _leave(self, waiter: _Waiter) -> None:
        """Drop a waiter that gave up; if a slot had just been handed to it, pass the slot on."""
        if waiter.grant.done() and not waiter.grant.cancelled():
            self._release()  # the grant had been made: it holds a slot that nobody will use
            return
        waiter.grant.cancel()
        if waiter in self._line:
            self._line.remove(waiter)
            heapq.heapify(self._line)

    def _release(self) -> None:
        """Free a slot and hand it to the next waiting request, if any."""
        self._running -= 1
        while self._line:
            nxt = heapq.heappop(self._line)
            if nxt.grant.done():
                continue
            self._take()
            nxt.grant.set_result(None)
            return
