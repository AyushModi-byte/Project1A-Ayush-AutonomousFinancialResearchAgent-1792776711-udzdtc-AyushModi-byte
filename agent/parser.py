"""Parsing and validating the model's ReAct turn into a tool intent (P24; PRD §17).

The model replies with a :class:`ReActTurn`. Its shape is enforced by the provider adapter (strict
JSON schema); this module enforces what a schema cannot:

* a ``call_tool`` turn names a tool that is **a candidate of the current step** and **can be called
  now**, and carries arguments that are a JSON object satisfying **that tool's own input model**
  (so a malformed request is stopped before it spends a cache lookup, let alone quota);
* a ``finish`` turn states a finding, an ``abandon`` turn a reason.

Tool arguments travel as a JSON *string* (``tool_args_json``) because a free-form object cannot be
expressed in the strict schema providers require (every object closed, every field named). That
also makes "malformed JSON" a thing this module can detect and describe precisely.

:func:`parse_turn` never raises on a bad turn: it returns the problems, worded for the model, so the
executor can send them back for **one** repair and then fail the step with an error record.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import Field

from agent.exec_models import ToolIntent
from ara.errors import AraError
from ara.models.base import AraModel
from ara.models.planning import PlanStep

__all__ = ["ParsedTurn", "ReActTurn", "ToolContracts", "parse_turn"]


class ReActTurn(AraModel):
    """One turn as the model writes it (the structured-output schema)."""

    need: str = Field(max_length=300)
    action: Literal["call_tool", "finish", "abandon"]
    tool: str | None = Field(default=None, max_length=64)
    tool_args_json: str | None = Field(default=None, max_length=4000)
    alternatives_rejected: tuple[str, ...] = Field(default=(), max_length=5)
    expected_output: str = Field(max_length=300)
    finding: str | None = Field(default=None, max_length=1500)
    reason: str | None = Field(default=None, max_length=500)


class ToolContracts(Protocol):
    """What the parser needs from the tools (a :class:`~tools.tool_registry.ToolRegistry`)."""

    def available(self, name: str) -> bool:
        """Return True when ``name`` is registered, enabled and unlocked."""
        ...

    def validate_args(self, name: str, args: Mapping[str, Any]) -> object:
        """Validate arguments against the tool's input model.

        Raises:
            ara.errors.AraError: The arguments do not satisfy the contract.
        """
        ...


@dataclass(frozen=True, slots=True)
class ParsedTurn:
    """The result of parsing one turn: exactly one of intent / finding / reason, or problems."""

    action: Literal["call_tool", "finish", "abandon"]
    intent: ToolIntent | None = None
    finding: str | None = None
    reason: str | None = None
    issues: tuple[str, ...] = field(default=())

    @property
    def ok(self) -> bool:
        """Return True when the turn can be acted on."""
        return not self.issues


def _args(turn: ReActTurn, issues: list[str]) -> dict[str, Any] | None:
    """Decode ``tool_args_json`` into an object, recording what is wrong with it."""
    if turn.tool_args_json is None or not turn.tool_args_json.strip():
        issues.append("tool_args_json is missing: give the arguments as a JSON object string")
        return None
    try:
        decoded = json.loads(turn.tool_args_json)
    except json.JSONDecodeError as exc:
        issues.append(f"tool_args_json is not valid JSON: {exc.msg} at position {exc.pos}")
        return None
    if not isinstance(decoded, dict):
        issues.append(
            f"tool_args_json must be a JSON object, not {type(decoded).__name__}; "
            'for example {"ticker": "MSFT"}'
        )
        return None
    return decoded


def parse_turn(turn: ReActTurn, *, step: PlanStep, tools: ToolContracts) -> ParsedTurn:
    """Validate ``turn`` for ``step`` and return the intent, or the problems found.

    Args:
        turn: The model's turn.
        step: The step being executed; the tool must be one of its candidates.
        tools: Tool availability and argument contracts.
    """
    if turn.action == "finish":
        if not (turn.finding and turn.finding.strip()):
            return ParsedTurn(
                "finish", issues=("a finish turn needs a finding that cites evidence ids",)
            )
        return ParsedTurn("finish", finding=turn.finding.strip())
    if turn.action == "abandon":
        if not (turn.reason and turn.reason.strip()):
            return ParsedTurn("abandon", issues=("an abandon turn needs a reason",))
        return ParsedTurn("abandon", reason=turn.reason.strip())

    issues: list[str] = []
    tool = (turn.tool or "").strip()
    if not tool:
        issues.append("a call_tool turn needs a tool")
    elif tool not in step.tool_candidates:
        issues.append(
            f"tool {tool!r} is not a candidate of this step; choose one of: "
            f"{', '.join(step.tool_candidates)}"
        )
    elif not tools.available(tool):
        issues.append(
            f"tool {tool!r} cannot be called right now (disabled, locked or unregistered)"
        )
    args = _args(turn, issues)
    if not issues and args is not None:
        try:
            tools.validate_args(tool, args)
        except AraError as exc:
            issues.append(f"the arguments for {tool} are invalid: {exc.message[:300]}")
    rejected = tuple(a.strip()[:200] for a in turn.alternatives_rejected if a.strip())
    if issues or args is None:
        return ParsedTurn("call_tool", issues=tuple(issues))
    return ParsedTurn(
        "call_tool",
        intent=ToolIntent(
            tool=tool,
            args=args,
            need=turn.need,
            alternatives_rejected=rejected,
            expected_output=turn.expected_output,
        ),
    )
