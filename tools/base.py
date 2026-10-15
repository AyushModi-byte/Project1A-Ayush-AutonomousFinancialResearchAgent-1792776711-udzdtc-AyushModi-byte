"""The contract every ARA-1 tool implements (PRD §18-§21; Blueprint §6 "Common contract").

A tool is four things and no more: a name, a description the model reads, a Pydantic model for its
arguments and one for its result. Everything else — caching, quota, pacing, retries, the breaker,
provenance, tracing — belongs to the execution pipeline, so that twelve tools do not each
re-implement it twelve slightly different ways.

Two deliberate choices are worth stating, because both cost something:

**Schemas are classes, not dictionaries.** The JSON Schema a provider is shown is *generated* from
the same Pydantic model the pipeline validates against (:mod:`ara.schema`). A hand-written schema
beside a hand-written validator is two contracts that drift; here there is one, and a mismatch is
a type error rather than a production surprise.

**Operational metadata is a default, not a law.** A tool declares its provider, cache class,
timeout and fallbacks in code, and ``tools/manifest.yaml`` may override any of them. That is what
makes PRD §18's "capabilities unlock without code changes" true rather than aspirational: the
registry resolves code defaults against manifest data into a :class:`ToolSpec`, and nothing in the
pipeline reads the class attributes directly.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ara.errors import ConfigError
from ara.models.evidence import ToolResult
from ara.schema import json_schema, strict_json_schema

__all__ = [
    "BaseTool",
    "RunMode",
    "ToolSpec",
]

#: Attributes a concrete tool must declare. Checked at class-definition time, so a missing one is
#: an import error with a useful message rather than an ``AttributeError`` mid-run.
_REQUIRED_ATTRIBUTES: tuple[str, ...] = ("name", "description", "input_model", "output_model")


class RunMode(StrEnum):
    """How the registry treats ``unlock_after`` (ADR-012, ERROR_LOG E7).

    The source document unlocks tools *after* the very challenges that are told to use them, which
    cannot both hold. ARA-1 keeps both requirements by making availability a run mode rather than
    a hard gate.
    """

    ALL_ENABLED = "all_enabled"
    """Every enabled tool is available regardless of ``unlock_after``. The default, so each
    challenge is satisfiable exactly as the source specifies it."""

    PROGRESSION = "progression"
    """``unlock_after`` is enforced against the number of completed challenges, which is what
    demonstrates the dynamic-registry requirement (FR-008)."""


class ToolSpec(BaseModel):
    """A tool's resolved operational metadata: code defaults overridden by manifest data.

    Args:
        name: Registry id, e.g. ``sec_filing_search``.
        description: Text the model sees. Treated as prompt engineering and versioned
            (Blueprint §6), which is why the manifest may override it without a code change.
        provider: Budget/rate-limit key from ``config/budgets.yaml``; ``None`` for a local tool
            that spends no external quota.
        cache_class: Key into ``config/ttl.yaml``; ``None`` means "never cache", which is correct
            for deterministic local operations and for anything whose staleness would be unsafe.
        timeout_s: Per-call ceiling (Blueprint §6 "Limits/timeout").
        connect_timeout_s: How long a connection may take to open (PRD §50); a host that has not
            answered in a few seconds is dead, and the fallback chain should start at once.
        read_timeout_s: How long the response may take once connected; ``None`` means the whole
            per-call ceiling.
        enabled: Whether the tool may run at all.
        unlock_after_challenge: Challenge number after which the tool unlocks in
            :attr:`RunMode.PROGRESSION`; ``None`` means always unlocked.
        fallbacks: Ordered fallback tool ids (ERR-002 requires at least two per primary tool; the
            registry does not enforce the count here because the chain itself lands in P34).
        cost_requests: Provider requests one call spends.
        cost_credits: Provider credits one call spends — Tavily bills credits, not requests
            (ERROR_LOG R8).
    """

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    description: str = Field(min_length=10, max_length=2000)
    provider: str | None = Field(default=None, max_length=32)
    cache_class: str | None = Field(default=None, max_length=64)
    timeout_s: float = Field(default=30.0, gt=0.0, le=600.0)
    connect_timeout_s: float = Field(default=5.0, gt=0.0, le=60.0)
    read_timeout_s: float | None = Field(default=None, gt=0.0, le=600.0)
    enabled: bool = True
    unlock_after_challenge: int | None = Field(default=None, ge=1, le=8)
    fallbacks: tuple[str, ...] = ()
    cost_requests: int = Field(default=1, ge=0)
    cost_credits: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _check_chain(self) -> ToolSpec:
        """A tool may not fall back to itself, directly or by appearing twice in its own chain."""
        if self.name in self.fallbacks:
            raise ValueError(
                f"tool {self.name!r} lists itself in its fallback chain; a chain that loops back "
                "cannot terminate"
            )
        duplicates = sorted({item for item in self.fallbacks if self.fallbacks.count(item) > 1})
        if duplicates:
            raise ValueError(
                f"tool {self.name!r} repeats {duplicates} in its fallback chain; a repeated link "
                "spends an attempt on a source already tried"
            )
        return self

    @property
    def is_local(self) -> bool:
        """Return True when the tool spends no external provider quota."""
        return self.provider is None

    def unlocked_at(self, challenges_completed: int, mode: RunMode) -> bool:
        """Return True when this tool is unlocked for the given progress and run mode."""
        if mode is RunMode.ALL_ENABLED or self.unlock_after_challenge is None:
            return True
        return challenges_completed >= self.unlock_after_challenge


class BaseTool(ABC):
    """Abstract base for every tool in the registry.

    Subclasses declare four class attributes and implement :meth:`run`::

        class Echo(BaseTool):
            name = "echo"
            description = "Return the message it was given."
            input_model = EchoArgs
            output_model = EchoData

            async def run(self, args: EchoArgs) -> ToolResult: ...

    Intermediate abstract bases pass ``abstract=True`` in their class header to skip the
    declaration check.

    :meth:`run` receives an already-validated model and must return a
    :class:`~ara.models.evidence.ToolResult` whose ``data`` matches :attr:`output_model` and whose
    ``provenance`` names every source consulted — the pipeline validates both, so a tool that
    returns an unsourced payload fails loudly rather than producing an uncitable claim
    (Blueprint §5).
    """

    #: Registry id. Lower snake case, matching the names in Blueprint §6.
    name: ClassVar[str]
    #: Description shown to the model. Prompt engineering; versioned (Blueprint §6).
    description: ClassVar[str]
    #: Argument contract.
    input_model: ClassVar[type[BaseModel]]
    #: Result contract, validated against ``ToolResult.data``.
    output_model: ClassVar[type[BaseModel]]

    #: Budget key from ``config/budgets.yaml``; None for a local tool.
    provider: ClassVar[str | None] = None
    #: TTL class from ``config/ttl.yaml``; None means "never cache".
    cache_class: ClassVar[str | None] = None
    #: Per-call timeout in seconds (Blueprint §6).
    timeout_s: ClassVar[float] = 30.0
    #: Challenge after which the tool unlocks in progression mode (source B4.4, ERROR_LOG E7).
    unlock_after_challenge: ClassVar[int | None] = None
    #: Default fallback chain. The manifest may replace it; :meth:`fallback_chain` may compute it.
    fallbacks: ClassVar[tuple[str, ...]] = ()
    #: Provider requests one call spends.
    cost_requests: ClassVar[int] = 1
    #: Provider credits one call spends (Tavily).
    cost_credits: ClassVar[int] = 0

    def __init_subclass__(cls, *, abstract: bool = False, **kwargs: Any) -> None:
        """Reject a tool class that forgot to declare its identity or its schemas.

        Raises:
            ara.errors.ConfigError: If a required class attribute is missing, or a schema
                attribute is not a Pydantic model.
        """
        super().__init_subclass__(**kwargs)
        if abstract:
            return
        missing = [attr for attr in _REQUIRED_ATTRIBUTES if getattr(cls, attr, None) is None]
        if missing:
            raise ConfigError(
                f"tool class {cls.__name__} does not declare {', '.join(missing)}; a tool without "
                "a name or a schema cannot be registered or published to a model.",
                context={"tool_class": cls.__name__, "missing": missing},
            )
        for attr in ("input_model", "output_model"):
            model = getattr(cls, attr)
            if not (isinstance(model, type) and issubclass(model, BaseModel)):
                raise ConfigError(
                    f"tool class {cls.__name__}.{attr} must be a Pydantic model, got {model!r}.",
                    context={"tool_class": cls.__name__, "attribute": attr},
                )

    @abstractmethod
    async def run(self, args: BaseModel) -> ToolResult:
        """Execute the tool against already-validated ``args``.

        Implementations do **not** handle retries, caching, quota or timeouts: the pipeline in
        :mod:`tools.executor` owns all of those, so that behaviour is uniform and testable in one
        place. What an implementation owns is the call itself, the mapping of the response onto
        :attr:`output_model`, and the :class:`~ara.models.primitives.Provenance` for every source
        it consulted.

        Raises:
            ara.errors.ToolError: For anything the pipeline should classify and possibly recover
                from. Raising a bare exception is not wrong, but it loses the error class that
                decides whether a retry is even attempted (PRD §46).
        """

    # ----------------------------------------------------------------- declaration hooks
    def cache_class_for(self, args: BaseModel) -> str | None:
        """Return the cache class for *these* arguments, or None to use the spec's.

        One tool can return data with different lifetimes: an annual statement changes only on
        restatement, a quarterly one sooner (TD-021). The executor consults this hook after
        validation, so the caller does not have to know the tool's caching rules; an explicit
        ``cache_class`` passed to :meth:`~tools.executor.ToolExecutor.execute` still wins.
        """
        return None

    def fallback_chain(self) -> tuple[str, ...]:
        """Return this tool's declared fallbacks (ERR-002).

        A hook rather than a plain attribute because some chains depend on configuration — the
        financial-data chain drops Alpha Vantage when no key is present — and a chain that lists a
        link it cannot use would spend an attempt discovering that.
        """
        return self.fallbacks

    @classmethod
    def default_spec(cls) -> ToolSpec:
        """Return the spec implied by the class attributes, before manifest overrides."""
        return ToolSpec(
            name=cls.name,
            description=cls.description,
            provider=cls.provider,
            cache_class=cls.cache_class,
            timeout_s=cls.timeout_s,
            unlock_after_challenge=cls.unlock_after_challenge,
            fallbacks=tuple(cls.fallbacks),
            cost_requests=cls.cost_requests,
            cost_credits=cls.cost_credits,
        )

    # ----------------------------------------------------------------- schemas
    @classmethod
    def argument_schema(cls) -> dict[str, Any]:
        """Return the JSON Schema used to *validate* arguments.

        Keeps Pydantic's own notion of which properties are required, so a field with a default
        stays optional.
        """
        return json_schema(cls.input_model)

    @classmethod
    def published_schema(cls) -> dict[str, Any]:
        """Return the JSON Schema *published* to a provider.

        Tightened for strict function-calling modes: every object forbids extra properties and
        lists every property as required (TD-014). This is the body of the ``parameters`` or
        ``input_schema`` field in each provider envelope.
        """
        return strict_json_schema(cls.input_model)

    @classmethod
    def result_schema(cls) -> dict[str, Any]:
        """Return the JSON Schema for the tool's result payload."""
        return json_schema(cls.output_model)
