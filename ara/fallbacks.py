"""Fallback chains and the confidence each step costs (``config/fallbacks.yaml``; PRD §52).

A fallback is disclosed, never silent, and costs confidence by a configured penalty
(``ToolResult.confidence_penalty``). This module only reads and validates the configuration. Two
tables live in the file:

* ``chains`` - the penalty of each step a *tool* walks internally (a transcript's web page, a
  sentiment model); the tool applies it itself;
* ``tool_chains`` (P34) - the chain of each registered tool as ``agent.fallback_chains`` walks it
  when a whole call fails: same-tool *variants* (other arguments, same output model), the memory
  gate, and the steps a tool runs internally or does not implement yet, so the Blueprint §6 chain
  is stated in full and what is unbuilt is stated as such.

The penalties are policy defaults awaiting calibration (TD-049), and the file says so.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any, Self

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = [
    "FallbackStep",
    "FallbacksConfig",
    "StepKind",
    "ToolChain",
    "ToolFallbackStep",
    "WalkPolicy",
    "load_fallbacks",
]


class FallbackStep(AraModel):
    """One step of a chain: the confidence it costs and what it is."""

    penalty: float = Field(ge=0.0, le=1.0)
    note: str = Field(min_length=1)


class StepKind(StrEnum):
    """How a step of a tool's chain is executed."""

    VARIANT = "variant"
    """The same tool, called again with different arguments (another provider, no document
    download). It returns the tool's own output model, so nothing needs translating."""
    MEMORY = "memory"
    """Answered from memory by the step executor's memory gate, which runs before the call."""
    INTERNAL = "internal"
    """Walked inside the tool, which reports it itself; listed so the chain is whole."""
    UNIMPLEMENTED = "unimplemented"
    """In the Blueprint chain, not built; names the technical-debt entry. Never executed."""


class ToolFallbackStep(AraModel):
    """One link of a tool's chain."""

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")
    kind: StepKind
    penalty: float = Field(ge=0.0, le=1.0)
    note: str = Field(min_length=1)
    material: bool = False
    """True when the substitute is of materially lower quality: the section is disclosed."""
    requires: tuple[str, ...] = ()
    """Arguments that must be non-empty on the original call, or the step does not apply."""
    override: dict[str, Any] = Field(default_factory=dict)
    """Arguments the variant replaces (``null`` clears one)."""
    minus_tried: tuple[str, ...] = ()
    """List arguments from which values already tried (by the call or a step) are removed."""
    debt: str | None = Field(default=None, pattern=r"^TD-\d+$")

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.kind is StepKind.VARIANT:
            if not (self.override or self.minus_tried):
                raise ValueError(f"variant step {self.id!r} changes nothing")
            if self.penalty <= 0:
                raise ValueError(f"variant step {self.id!r} must cost confidence (penalty > 0)")
        if self.kind is StepKind.UNIMPLEMENTED and self.debt is None:
            raise ValueError(f"unimplemented step {self.id!r} must name its technical-debt entry")
        if self.kind is not StepKind.VARIANT and (
            self.override or self.requires or self.minus_tried
        ):
            raise ValueError(f"only a variant step carries arguments ({self.id!r})")
        return self


class ToolChain(AraModel):
    """The chain of one tool, in the order it is tried."""

    steps: tuple[ToolFallbackStep, ...] = ()
    pure_local: bool = False
    justification: str | None = None
    """Why a pure local tool needs no chain (required with ``pure_local``)."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        ids = [s.id for s in self.steps]
        if len(set(ids)) != len(ids):
            raise ValueError("a chain repeats a step id")
        if self.pure_local and (self.steps or not self.justification):
            raise ValueError("a pure local tool has no steps and must say why")
        if not self.pure_local and not self.steps:
            raise ValueError("a tool with no chain must be declared pure_local with a reason")
        return self


class WalkPolicy(AraModel):
    """When a failed call walks its chain, and how far."""

    skip_actions: tuple[str, ...] = ()
    """Recovery actions (``config/error_policy.yaml``) whose failures never walk a chain."""
    max_steps_by_kind: dict[str, int] = Field(default_factory=dict)
    """Cap on variants tried for a failure kind (a missing entity is tried once elsewhere)."""
    max_steps: int = Field(default=4, ge=1, le=10)


class FallbacksConfig(AraModel):
    """``config/fallbacks.yaml``."""

    version: int
    chains: dict[str, dict[str, FallbackStep]] = Field(min_length=1)
    tool_chains: dict[str, ToolChain] = Field(default_factory=dict)
    walk: WalkPolicy = Field(default_factory=WalkPolicy)

    def chain_for(self, tool: str) -> ToolChain | None:
        """Return the chain of ``tool``, or None when the file does not describe it."""
        return self.tool_chains.get(tool)

    def wired_steps(self, tool: str) -> tuple[ToolFallbackStep, ...]:
        """Return the steps of ``tool`` the walker can execute (variants), in order."""
        chain = self.tool_chains.get(tool)
        if chain is None:
            return ()
        return tuple(s for s in chain.steps if s.kind is StepKind.VARIANT)

    def penalty(self, chain: str, step: str) -> float:
        """Return the confidence penalty of ``step`` in ``chain``.

        Raises:
            ara.errors.ConfigError: The chain or step is not configured. A fallback with no
                configured penalty would silently cost nothing, which is the error to prevent.
        """
        found = self.chains.get(chain)
        if found is None or step not in found:
            raise ConfigError(
                f"config/fallbacks.yaml has no penalty for step {step!r} of chain {chain!r}",
                context={"chain": chain, "step": step},
            )
        return found[step].penalty


def load_fallbacks(path: Path | None = None) -> FallbacksConfig:
    """Load and validate ``config/fallbacks.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    target = path or project_root() / "config" / "fallbacks.yaml"
    try:
        document = yaml.safe_load(target.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(
            f"cannot read the fallback configuration at {target}: {exc}",
            context={"path": str(target)},
        ) from exc
    try:
        return FallbacksConfig.model_validate(document)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise ConfigError(
            f"{target} is invalid at {where}: {first['msg']}", context={"path": str(target)}
        ) from exc
