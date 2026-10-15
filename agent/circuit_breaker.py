"""The per-tool circuit breaker: CLOSED, OPEN, HALF_OPEN (P35; PRD §53; Blueprint §9; ERR-003).

:class:`CircuitBreakerRegistry` implements the :class:`~ara.resilience.CircuitBreaker` seam the tool
executor already consults, replacing the always-closed placeholder (TD-002). The executor asks
:meth:`~CircuitBreakerRegistry.allows` *before* the budget, the limiter and the retry loop, so an
open circuit costs no quota, no logical call and no retry: the step goes straight to its other
options. It reports each logical call's outcome back (only the kinds ``config/error_policy.yaml``
marks ``breaker: true``).

**States.** CLOSED passes calls and OPENS on N consecutive failures or when more than a ratio of a
full window failed. OPEN refuses until the cooldown has elapsed; the next call is then the single
probe (HALF_OPEN). A probe's success closes the circuit with a clean history; its failure
re-opens it for another cooldown. A probe that never reports is abandoned after
``probe_timeout_s``.

**Safety.** All state changes happen under a lock and contain no ``await``, so concurrent tasks and
threads see one consistent machine; exactly one probe is ever granted at a time. Time comes from the
injected clock, never from ``time``.

**Records.** Every transition is a :class:`BreakerTransition`, a log line and a ``breaker`` span.
:meth:`~CircuitBreakerRegistry.states` is what goes into ``ResearchState.circuit_state`` for the
planner; :meth:`~CircuitBreakerRegistry.cascade` says when so many different tools are open that the
run should degrade. State is written to a per-session file after each transition and restored on
resume (the remaining cooldown is recomputed from wall time).
"""

from __future__ import annotations

import json
import os
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pydantic import Field, ValidationError

from agent.breaker_config import BreakerSettings, load_breaker_config
from ara.clock import Clock, SystemClock
from ara.logging import get_logger
from ara.models.base import AraModel
from ara.models.enums import BreakerState, SpanKind
from ara.tracing import Tracer

__all__ = [
    "BreakerTransition",
    "CascadeSignal",
    "CircuitBreakerRegistry",
    "ToolBreakerSnapshot",
]

_LOGGER = get_logger("agent.circuit_breaker")


class BreakerTransition(AraModel):
    """One change of state."""

    tool: str
    from_state: BreakerState
    to_state: BreakerState
    reason: str
    at: datetime


class CascadeSignal(AraModel):
    """Whether so many tools are open at once that the run should degrade."""

    active: bool
    open_tools: tuple[str, ...] = ()
    threshold: int = Field(ge=1)

    @property
    def reason(self) -> str:
        """A sentence for the degradation note."""
        return (
            f"{len(self.open_tools)} tools are failing at once ({', '.join(self.open_tools)}); "
            "the environment, not one source, is the likely problem"
        )


class ToolBreakerSnapshot(AraModel):
    """What is persisted for one tool."""

    tool: str
    state: BreakerState
    consecutive_failures: int = Field(ge=0)
    recent: tuple[bool, ...] = ()
    """The last outcomes, oldest first; True is a failure."""
    opened_at: datetime | None = None
    probe_started_at: datetime | None = None


@dataclass(slots=True)
class _Entry:
    state: BreakerState = BreakerState.CLOSED
    consecutive: int = 0
    recent: deque[bool] = field(default_factory=deque)
    opened_mono: float = 0.0
    opened_wall: datetime | None = None
    probe_mono: float | None = None
    probe_wall: datetime | None = None


class CircuitBreakerRegistry:
    """One breaker per tool, behind the executor's :class:`~ara.resilience.CircuitBreaker` seam.

    Args:
        config: Thresholds; ``config/breaker.yaml`` by default.
        clock: Injected time source.
        tracer: Emits a ``breaker`` span per transition.
        store_path: Where to persist the session's breaker state; ``None`` keeps it in memory.
    """

    def __init__(
        self,
        config: BreakerSettings | None = None,
        *,
        clock: Clock | None = None,
        tracer: Tracer | None = None,
        store_path: Path | None = None,
    ) -> None:
        self._config = config or load_breaker_config()
        self._clock = clock or SystemClock()
        self._tracer = tracer
        self._store = store_path
        self._entries: dict[str, _Entry] = {}
        self._transitions: list[BreakerTransition] = []
        self._lock = threading.RLock()
        if store_path is not None:
            self._load(store_path)

    # ------------------------------------------------------------------ the executor's seam
    def allows(self, tool: str) -> bool:
        """Return True when a call on ``tool`` may be made; grant the single probe when due."""
        with self._lock:
            entry = self._entry(tool)
            params = self._config.for_tool(tool)
            now = self._clock.monotonic()
            if entry.state is BreakerState.CLOSED:
                return True
            if entry.state is BreakerState.OPEN:
                if now - entry.opened_mono < params.cooldown_s:
                    return False
                self._move(tool, entry, BreakerState.HALF_OPEN, "the cooldown elapsed; one probe")
                self._grant_probe(entry, now)
                return True
            # HALF_OPEN: a probe is in flight unless it was lost.
            if entry.probe_mono is not None and now - entry.probe_mono < params.probe_timeout_s:
                return False
            self._grant_probe(entry, now)
            return True

    def state(self, tool: str) -> BreakerState:
        """Return the state a call would meet now, without changing it."""
        with self._lock:
            entry = self._entries.get(tool)
            if entry is None:
                return BreakerState.CLOSED
            if (
                entry.state is BreakerState.OPEN
                and self._clock.monotonic() - entry.opened_mono
                >= self._config.for_tool(tool).cooldown_s
            ):
                return BreakerState.HALF_OPEN
            return entry.state

    def record_success(self, tool: str) -> None:
        """Record a successful call: a probe's success closes the circuit."""
        with self._lock:
            entry = self._entry(tool)
            if entry.state is BreakerState.HALF_OPEN:
                self._move(tool, entry, BreakerState.CLOSED, "the probe succeeded")
                return
            if entry.state is BreakerState.OPEN:
                return  # a late result from before it opened; the cooldown stands
            entry.consecutive = 0
            self._push(tool, entry, failed=False)

    def record_failure(self, tool: str) -> None:
        """Record a failed call: it may open the circuit, or re-open it after a failed probe."""
        with self._lock:
            entry = self._entry(tool)
            params = self._config.for_tool(tool)
            if entry.state is BreakerState.HALF_OPEN:
                self._move(tool, entry, BreakerState.OPEN, "the probe failed")
                return
            if entry.state is BreakerState.OPEN:
                return
            entry.consecutive += 1
            self._push(tool, entry, failed=True)
            if entry.consecutive >= params.consecutive_failures:
                self._move(
                    tool, entry, BreakerState.OPEN, f"{entry.consecutive} consecutive failures"
                )
                return
            failures = sum(entry.recent)
            if (
                len(entry.recent) >= params.window
                and failures / len(entry.recent) > params.failure_ratio
            ):
                self._move(
                    tool,
                    entry,
                    BreakerState.OPEN,
                    f"{failures} of the last {len(entry.recent)} calls failed",
                )

    # ------------------------------------------------------------------ reading
    def states(self) -> dict[str, BreakerState]:
        """Return the state of every tool seen, for ``ResearchState.circuit_state``."""
        with self._lock:
            return {tool: self.state(tool) for tool in self._entries}

    def cascade(self) -> CascadeSignal:
        """Return whether enough different tools are open to call it a cascade."""
        with self._lock:
            opened = tuple(
                sorted(t for t in self._entries if self.state(t) is not BreakerState.CLOSED)
            )
        need = self._config.cascade.min_open_tools
        return CascadeSignal(active=len(opened) >= need, open_tools=opened, threshold=need)

    @property
    def transitions(self) -> tuple[BreakerTransition, ...]:
        """Every transition so far, in order."""
        with self._lock:
            return tuple(self._transitions)

    # ------------------------------------------------------------------ persistence
    def snapshots(self) -> tuple[ToolBreakerSnapshot, ...]:
        """Return the persistable state of every tool."""
        with self._lock:
            return tuple(
                ToolBreakerSnapshot(
                    tool=tool,
                    state=e.state,
                    consecutive_failures=e.consecutive,
                    recent=tuple(e.recent),
                    opened_at=e.opened_wall,
                    probe_started_at=e.probe_wall,
                )
                for tool, e in sorted(self._entries.items())
            )

    def restore(self, snapshots: tuple[ToolBreakerSnapshot, ...]) -> None:
        """Replace the state with ``snapshots``; cooldowns are recomputed from wall time."""
        with self._lock:
            now_wall, now_mono = self._clock.now(), self._clock.monotonic()
            self._entries = {}
            for snap in snapshots:
                window = self._config.for_tool(snap.tool).window
                entry = _Entry(
                    state=snap.state,
                    consecutive=snap.consecutive_failures,
                    recent=deque(snap.recent[-window:], maxlen=window),
                    opened_wall=snap.opened_at,
                    probe_wall=snap.probe_started_at,
                )
                if snap.opened_at is not None:
                    entry.opened_mono = now_mono - (now_wall - snap.opened_at).total_seconds()
                if snap.probe_started_at is not None:
                    entry.probe_mono = now_mono - (now_wall - snap.probe_started_at).total_seconds()
                self._entries[snap.tool] = entry

    # ------------------------------------------------------------------ internals
    def _entry(self, tool: str) -> _Entry:
        entry = self._entries.get(tool)
        if entry is None:
            window = self._config.for_tool(tool).window
            entry = self._entries[tool] = _Entry(recent=deque(maxlen=window))
        return entry

    def _push(self, tool: str, entry: _Entry, *, failed: bool) -> None:
        del tool
        entry.recent.append(failed)

    def _grant_probe(self, entry: _Entry, now: float) -> None:
        entry.probe_mono = now
        entry.probe_wall = self._clock.now()
        self._save()  # a restart must not grant a second probe while this one is in flight

    def _move(self, tool: str, entry: _Entry, new: BreakerState, reason: str) -> None:
        old = entry.state
        entry.state = new
        if new is BreakerState.OPEN:
            entry.opened_mono = self._clock.monotonic()
            entry.opened_wall = self._clock.now()
            entry.probe_mono = entry.probe_wall = None
        elif new is BreakerState.CLOSED:
            entry.consecutive = 0
            entry.recent.clear()
            entry.opened_wall = entry.probe_mono = entry.probe_wall = None
        transition = BreakerTransition(
            tool=tool, from_state=old, to_state=new, reason=reason, at=self._clock.now()
        )
        self._transitions.append(transition)
        attrs = transition.model_dump(mode="json")
        _LOGGER.info("breaker_transition", **attrs)
        if self._tracer is not None:
            with self._tracer.span(SpanKind.BREAKER, tool, component="agent", attrs=attrs):
                pass
        self._save()

    def _save(self) -> None:
        if self._store is None:
            return
        payload = {"version": 1, "tools": [s.model_dump(mode="json") for s in self.snapshots()]}
        tmp = self._store.with_suffix(".tmp")
        try:
            self._store.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(tmp, self._store)
        except OSError as exc:
            # A breaker that cannot persist must not break the run; the state is still in memory.
            _LOGGER.warning("breaker_state_not_saved", path=str(self._store), error=str(exc)[:200])

    def _load(self, path: Path) -> None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            snaps = tuple(ToolBreakerSnapshot.model_validate(t) for t in raw["tools"])
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, ValidationError) as exc:
            _LOGGER.warning("breaker_state_unreadable", path=str(path), error=str(exc)[:200])
            return
        self.restore(snaps)
