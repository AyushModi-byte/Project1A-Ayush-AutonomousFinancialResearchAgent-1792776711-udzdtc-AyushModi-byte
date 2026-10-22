"""Deliberate failure injection for resilience rehearsal (PRD §73; Blueprint §11).

This module is **production-visible**, unlike the cassette engine next to it in ``tests/``, because
Challenge 8 is a real run of the real system under a 50% failure rate on ``financial_data_api`` and
``sec_filing_search``. A harness that only existed in the test suite could not produce the challenge
artefact the specification asks for.

Being production-visible, it is built so that it cannot fire by accident:

* The default :class:`FaultConfig` holds no rules and reports ``active=False``. An injector built
  from it delegates every call untouched.
* Constructing an *active* injector logs a warning at ``WARNING`` level naming every rule, so a run
  that is injecting faults says so in its own logs rather than looking like a broken system.
* Every injected failure emits its own :attr:`~ara.models.enums.SpanKind.INJECTED_FAULT` span, so a
  reader filtering a trace separates rehearsal from reality by span kind rather than by matching a
  string in an error message. The error text also carries :data:`INJECTED_MARKER`, for a result that
  has travelled away from its span.

**An injected fault is always a failure, never a fabricated success.** It would be easy to add a
"wrong number" fault that returned plausible financial data; that is precisely the fabrication
CLAUDE.md §0.2 forbids, and a report built on it would be indistinguishable from a real one. So
``EMPTY_RESULT`` and ``STALE_DATA`` are modelled as *quality* failures — the call completed and
returned nothing usable — rather than as invented payloads.

**The injector replaces the call; it does not corrupt a real one.** When a fault fires the wrapped
executor is never invoked, so no quota is spent discovering a failure we chose. That is also what
makes a seeded run reproducible: the fault sequence depends only on the seed and the order of
governed calls, not on what a provider happened to do.

Rates come from audited ledger rows, not from the source text directly: 10% baseline is ledger row
B-17 (source B4.1) and 50% for Challenge 8 is row B-09 (source B2.1), both resolved ``OK`` as
internally consistent parameters (``docs/ERROR_AUDIT_LEDGER.md``).
"""

from __future__ import annotations

import random
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ara.clock import Clock, SystemClock
from ara.errors import (
    AraError,
    ConfigError,
    DataQualityError,
    SchemaValidationError,
    StaleDataError,
    ToolAuthError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnavailableError,
)
from ara.logging import get_logger
from ara.models.enums import SpanKind
from ara.models.evidence import ToolResult
from ara.tracing import Tracer
from tools.executor import ToolRunner, failure_result

__all__ = [
    "INJECTED_MARKER",
    "FaultConfig",
    "FaultInjector",
    "FaultKind",
    "FaultRule",
    "load_fault_config",
]

#: Prefix on every injected error message. The span kind is the primary discriminator; this is the
#: secondary one, for a ``ToolResult`` that has travelled away from its span into a report.
INJECTED_MARKER: Final[str] = "[INJECTED FAULT]"

_LOGGER = get_logger("agent.fault_injection")


class FaultKind(StrEnum):
    """The failure modes that can be injected (PRD §73).

    Exactly the seven the specification names. Each maps to one typed exception, so the attempt
    record's ``outcome`` and ``error_class`` come out identical to the real thing — which is the
    point: a rehearsal that produced a differently-shaped failure would not rehearse anything.
    """

    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    """HTTP 429. Transient, and distinct from an exhausted quota: back off, do not abandon."""
    SERVER_ERROR = "server_error"
    """HTTP 503."""
    MALFORMED_JSON = "malformed_json"
    """A 200 whose body does not match the tool's output contract."""
    AUTH_ERROR = "auth_error"
    """HTTP 401/403. Permanent: retrying with the same key cannot help."""
    EMPTY_RESULT = "empty_result"
    """The call succeeded and returned nothing usable."""
    STALE_DATA = "stale_data"
    """The only data available is too old to cite."""


def _build_exception(kind: FaultKind, tool: str) -> AraError:
    """Return the typed exception that represents ``kind`` for ``tool``.

    A function rather than a mapping of pre-built instances, because each exception carries the tool
    name in its context and an instance shared between calls would attribute a fault to whichever
    tool happened to be injected first.
    """
    message = f"{INJECTED_MARKER} {kind.value} injected for {tool}"
    context: dict[str, object] = {"injected": True, "fault_kind": kind.value}
    if kind is FaultKind.TIMEOUT:
        return ToolTimeoutError(message, tool=tool, context=context)
    if kind is FaultKind.RATE_LIMITED:
        return ToolRateLimitError(message, tool=tool, status_code=429, context=context)
    if kind is FaultKind.SERVER_ERROR:
        return ToolUnavailableError(message, tool=tool, status_code=503, context=context)
    if kind is FaultKind.AUTH_ERROR:
        return ToolAuthError(message, tool=tool, status_code=401, context=context)
    if kind is FaultKind.MALFORMED_JSON:
        return SchemaValidationError(message, context={**context, "tool": tool})
    if kind is FaultKind.STALE_DATA:
        return StaleDataError(message, context={**context, "tool": tool})
    return DataQualityError(message, context={**context, "tool": tool})


class FaultRule(BaseModel):
    """How often, and with what, one tool should fail.

    Args:
        probability: Chance per logical call, in ``[0, 1]``. Zero disables the rule, which is a
            meaningful setting: it keeps a documented rule in the profile while turning it off.
        kinds: Fault kinds to choose between, uniformly. Defaults to every kind, because a rule
            that only produced timeouts would rehearse one recovery path while claiming seven.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    probability: float = Field(ge=0.0, le=1.0)
    kinds: tuple[FaultKind, ...] = tuple(FaultKind)

    @model_validator(mode="after")
    def _check_kinds(self) -> FaultRule:
        """Reject an empty or duplicated kind list."""
        if not self.kinds:
            raise ValueError("a fault rule must allow at least one fault kind")
        duplicates = sorted({k.value for k in self.kinds if self.kinds.count(k) > 1})
        if duplicates:
            raise ValueError(f"fault rule repeats {duplicates}, which skews the kind distribution")
        return self


class FaultConfig(BaseModel):
    """A named injection profile.

    Args:
        name: Profile name, for the warning line and the trace.
        seed: RNG seed. Required whenever any rule is active, because the acceptance criterion is a
            *reproducible* fault sequence and an unseeded run cannot provide one.
        default: Rule applied to any tool with no specific entry. ``None`` means "only the listed
            tools fail", which is the Challenge 8 shape.
        tools: Per-tool rules, overriding ``default``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(default="off", min_length=1, max_length=64)
    seed: int | None = None
    default: FaultRule | None = None
    tools: dict[str, FaultRule] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_seeded(self) -> FaultConfig:
        """An active profile must be seeded, or its run is not reproducible."""
        if self.active and self.seed is None:
            raise ValueError(
                f"fault profile {self.name!r} injects faults but sets no seed; an unseeded run "
                "cannot be reproduced, which is the whole point of the harness (PRD §73)"
            )
        return self

    @property
    def active(self) -> bool:
        """Return True when any rule could actually fire."""
        rules = [*self.tools.values(), *([self.default] if self.default else [])]
        return any(rule.probability > 0 for rule in rules)

    def rule_for(self, tool: str) -> FaultRule | None:
        """Return the rule governing ``tool``, or None when it is never injected."""
        rule = self.tools.get(tool, self.default)
        return rule if rule is not None and rule.probability > 0 else None

    def describe(self) -> str:
        """Return a one-line summary for the warning log and the trace."""
        parts = [f"{tool}={rule.probability:.0%}" for tool, rule in sorted(self.tools.items())]
        if self.default is not None:
            parts.append(f"*={self.default.probability:.0%}")
        return f"{self.name} (seed={self.seed}; {', '.join(parts) or 'no rules'})"


def load_fault_config(profile: str, *, path: Path | None = None) -> FaultConfig:
    """Load one named profile from ``config/faults.yaml``.

    Args:
        profile: Profile name, e.g. ``off``, ``baseline`` or ``challenge_8``.
        path: File to read. Defaults to the one shipped with the repository.

    Raises:
        ara.errors.ConfigError: If the file is missing or unreadable, or the profile is absent or
            invalid. A mistyped profile name must not silently fall back to ``off``: a Challenge 8
            run that quietly injected nothing would report resilience it never demonstrated.
    """
    target = path or _default_faults_path()
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(
            f"fault profile file {target} could not be read: {exc}.", context={"path": str(target)}
        ) from exc
    try:
        document: Any = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise ConfigError(
            f"fault profile file {target} is not valid YAML: {exc}.",
            context={"path": str(target)},
        ) from exc
    profiles = document.get("profiles") if isinstance(document, dict) else None
    if not isinstance(profiles, dict):
        raise ConfigError(
            f"fault profile file {target} has no 'profiles' mapping.",
            context={"path": str(target)},
        )
    if profile not in profiles:
        known = ", ".join(sorted(profiles))
        raise ConfigError(
            f"fault profile {profile!r} is not defined in {target}. Known profiles: {known}.",
            context={"profile": profile, "path": str(target)},
        )
    entry = dict(profiles[profile] or {})
    entry.setdefault("name", profile)
    try:
        return FaultConfig.model_validate(entry)
    except ValueError as exc:
        raise ConfigError(
            f"fault profile {profile!r} in {target} is invalid: {exc}",
            context={"profile": profile},
        ) from exc


def _default_faults_path() -> Path:
    """Return the shipped ``config/faults.yaml``."""
    return Path(__file__).resolve().parent.parent / "config" / "faults.yaml"


class FaultInjector:
    """Wraps a :class:`~tools.executor.ToolRunner`, failing a seeded fraction of its calls.

    Args:
        inner: The runner to wrap, normally a :class:`~tools.executor.ToolExecutor`.
        config: Which tools fail, how often, and with what. Defaults to an inactive profile.
        tracer: Emits the ``injected_fault`` span. ``None`` disables that span, which keeps the
            injector usable in a unit test that is not asserting on traces.
        clock: Injected time source, so a latency is measurable without waiting.
        rng: Overrides the RNG built from ``config.seed``. For a test that wants to force a fault.

    Satisfies :class:`~tools.executor.ToolRunner`, so inserting it is a constructor argument at the
    point the graph is assembled and no call site changes.
    """

    __slots__ = ("_attempts", "_clock", "_config", "_inner", "_log", "_rng", "_tracer")

    def __init__(
        self,
        inner: ToolRunner | None = None,
        *,
        config: FaultConfig | None = None,
        tracer: Tracer | None = None,
        clock: Clock | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._inner = inner
        self._config = config or FaultConfig()
        self._tracer = tracer
        self._clock = clock or SystemClock()
        # S311: a reproducible generator is the requirement here, not an unpredictable one - the
        # acceptance criterion is an identical fault sequence across runs at a fixed seed.
        self._rng = rng or random.Random(self._config.seed)  # noqa: S311
        self._log: list[tuple[str, FaultKind]] = []
        self._attempts: dict[str, int] = {}
        if self._config.active:
            # Loud on purpose (PRD §73): a run injecting failures must not be mistaken for a run
            # discovering them.
            _LOGGER.warning(
                "fault_injection_active",
                profile=self._config.name,
                seed=self._config.seed,
                rules=self._config.describe(),
            )

    @property
    def active(self) -> bool:
        """Return True when this injector can actually fail a call."""
        return self._config.active

    @property
    def config(self) -> FaultConfig:
        """Return the profile in force."""
        return self._config

    @property
    def injected(self) -> tuple[tuple[str, FaultKind], ...]:
        """Return the ``(tool, kind)`` sequence injected so far, in order.

        This is what the determinism test compares between two seeded runs.
        """
        return tuple(self._log)

    @property
    def attempts(self) -> dict[str, int]:
        """Physical attempts seen per governed tool (each one drew the RNG once)."""
        return dict(self._attempts)

    def strike(self, name: str) -> None:
        """Fail this physical attempt of ``name`` by raising, or return (the :class:`FaultGate`).

        Installed on the executor, so the exception passes through retry, breaker and fallback as a
        real provider failure would. One RNG draw per governed attempt, as in :meth:`execute`.
        """
        rule = self._config.rule_for(name)
        if rule is None:
            return
        self._attempts[name] = self._attempts.get(name, 0) + 1
        if self._rng.random() >= rule.probability:
            return
        kind = rule.kinds[self._rng.randrange(len(rule.kinds))]
        raise self._record(name, kind)

    async def execute(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        cache_class: str | None = None,
        bypass_cache: bool = False,
    ) -> ToolResult:
        """Either inject a fault for ``name`` or delegate to the wrapped runner.

        The RNG is drawn **once per call on a governed tool**, before anything else happens, so the
        fault sequence depends only on the seed and the order of governed calls. Drawing it after
        delegation, or for every tool whether governed or not, would make the sequence depend on
        unrelated traffic and break reproducibility.
        """
        if self._inner is None:
            raise ConfigError("this FaultInjector has no runner to wrap; it is installed as a gate")
        rule = self._config.rule_for(name)
        if rule is not None:
            self._attempts[name] = self._attempts.get(name, 0) + 1
            if self._rng.random() < rule.probability:
                kind = rule.kinds[self._rng.randrange(len(rule.kinds))]
                exc = self._record(name, kind)
                return failure_result(name, exc, latency_ms=0)
        return await self._inner.execute(
            name, args, cache_class=cache_class, bypass_cache=bypass_cache
        )

    def _record(self, name: str, kind: FaultKind) -> AraError:
        """Build the exception for ``kind``, log it and record it in the trace."""
        self._log.append((name, kind))
        exc = _build_exception(kind, name)
        _LOGGER.warning(
            "injected_fault", tool=name, fault_kind=kind.value, profile=self._config.name
        )
        if self._tracer is not None:
            with self._tracer.span(
                SpanKind.INJECTED_FAULT,
                name,
                component="agent.fault_injection",
                attrs={
                    "tool": name,
                    "fault_kind": kind.value,
                    "profile": self._config.name,
                    "seed": self._config.seed,
                    "injected": True,
                    "error_class": exc.error_class.value,
                },
            ) as span:
                self._tracer.record_error(span, exc)
        return exc
