"""Prompt assembly for the ReAct executor (P24; source A7.1, PRD §17).

Two things are assembled here and nowhere else:

* the **system prompt**: the source's A7.1 structure (role, capabilities with the *tool registry
  injected*, constraints, output format) with the constraints adapted to this project - no
  fabrication, cite evidence ids, cross-reference numbers, report conflicts, no recommendations or
  predictions, and a call budget taken from the run's ``Budgets`` instead of the source's flat "20",
  which ADR-007 replaced;
* the **step prompt** for one iteration: the objective, success criteria, candidate tools, what has
  been observed so far (size-bounded), and any guard feedback.

Only tools that can be called (registered, enabled, unlocked) are injected, with their descriptions
and argument names, so the model cannot be offered - or invent - a tool the run cannot use.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from agent.exec_config import ExecutorConfig
from agent.prompts import EXECUTOR_SYSTEM, render_executor_step
from ara.models.evidence import ToolResult
from ara.models.planning import PlanStep
from ara.schema import json_schema
from tools.tool_registry import ToolRegistry

__all__ = ["build_step_prompt", "build_system_prompt", "render_tools", "summarize_result"]


def _type_of(prop: dict[str, Any]) -> str:
    """Return a short type label for a JSON-Schema property, listing any fixed choices.

    The allowed values of an enum (also as the items of an array) are part of the label: without
    them a model guesses (live Challenge 1: ``web_search`` was called with provider names it
    invented, twice, and the step failed).
    """
    choices = prop.get("enum") or (prop.get("items") or {}).get("enum")
    if choices:
        listed = "|".join(str(c) for c in choices)
        return f"[{listed}]" if "enum" not in prop else f"one of {listed}"
    if "type" in prop:
        return str(prop["type"])
    options = prop.get("anyOf") or prop.get("oneOf") or []
    names = [str(o.get("type", "object")) for o in options if o.get("type") != "null"]
    return "|".join(dict.fromkeys(names)) or "any"


def _nested_choices(schema: dict[str, Any]) -> str:
    """List the enum types the arguments refer to (``unit``, ``calculation_type``), if any.

    A nested value such as ``inputs.<name>.unit`` is an enum defined elsewhere in the schema; unless
    its choices are shown the model guesses them (live Challenge 1: ``calculation_engine`` rejected
    twice for a unit it invented).
    """
    found = [
        f"{name} is one of {'|'.join(str(c) for c in spec['enum'])}"
        for name, spec in schema.get("$defs", {}).items()
        if isinstance(spec, dict) and spec.get("enum")
    ]
    return f" Allowed values: {'; '.join(found)}." if found else ""


def render_tools(registry: ToolRegistry, only: Sequence[str] | None = None) -> str:
    """Render the callable tools: name, required (*) and optional arguments, and description.

    Args:
        registry: Source of the tool list (only callable tools are listed).
        only: When given, list just these tools (the callable ones), in registry order.
    """
    lines: list[str] = []
    for name in registry.available_names():
        if only is not None and name not in only:
            continue
        schema = json_schema(registry.tool(name).input_model)
        required = set(schema.get("required", ()))
        args = ", ".join(
            f"{key}{'*' if key in required else ''}: {_type_of(prop)}"
            for key, prop in schema.get("properties", {}).items()
        )
        lines.append(
            f"- {name}({args}): {registry.spec(name).description}{_nested_choices(schema)}"
        )
    return "\n".join(lines) if lines else "(no tools are available)"


def build_system_prompt(
    registry: ToolRegistry,
    *,
    calls_left: int | None,
    max_iterations: int,
    only: Sequence[str] | None = None,
) -> str:
    """Assemble the system prompt with the registry injected.

    Args:
        registry: Source of the tool list (only callable tools are listed).
        calls_left: Logical calls remaining in the run budget, or None when no budget is enforced.
        max_iterations: The loop bound for a step.
        only: The step's candidate tools. The prompt already says the model must pick one, so
            the others are not listed (P51: the full list was resent on every iteration).
    """
    line = (
        f"at most {calls_left} logical tool calls remain for the whole task."
        if calls_left is not None
        else "no call budget is enforced for this run, but spend calls sparingly."
    )
    return EXECUTOR_SYSTEM.format(
        tools=render_tools(registry, only), budget_line=line, max_iterations=max_iterations
    )


def summarize_result(result: ToolResult, max_chars: int) -> str:
    """Summarise a tool result for the model: status line, then the payload, bounded.

    Used when no context manager is attached; with one, the manager's digest line replaces the
    payload. A failure is stated plainly with its redacted message, never replaced by prose.
    """
    head = f"[{result.tool}] status={result.status.value}"
    if result.served_by:
        head += f" served_by={result.served_by}"
    if result.cache_hit:
        head += " (cached)"
    if result.disclosure:
        head += f"\nNOTE: {result.disclosure}"
    if result.error:
        return f"{head} error: {result.error}"
    body = str(result.data)
    if len(body) > max_chars:
        body = f"{body[:max_chars]}... [truncated, {len(body)} characters]"
    return f"{head}\n{body}"


def build_step_prompt(
    step: PlanStep,
    *,
    today: str,
    iteration: int,
    config: ExecutorConfig,
    observations: Sequence[str],
    feedback: Sequence[str] = (),
    scope: Sequence[str] = (),
) -> str:
    """Assemble the user prompt for one iteration of ``step``.

    Args:
        step: The step being executed.
        today: ISO date, so the model can state what "recent" means.
        iteration: 1-based iteration number.
        config: Loop bounds.
        observations: Earlier observations of this step, oldest first (the last few are shown).
        feedback: Guard and parser messages for the model (a blocked duplicate, a rejected finish).
        scope: Tickers the whole run is about, told to the model when the step names none.
    """
    shown = (
        list(observations)[-config.loop.history_observations :]
        if config.loop.history_observations
        else []
    )
    notes = ""
    if step.satisfiable_from_memory and step.memory_rationale:
        notes += (
            f"Memory note: {step.memory_rationale}. Memory is checked automatically before every "
            "call, so give the arguments that identify the document (ticker, year, section).\n"
        )
    if scope and not step.subject_tickers:
        companies = ", ".join(scope)
        notes += f"This step names no company; the research is about {companies}.\n"
    if step.tool_rationale:
        notes += f"Tool note: {step.tool_rationale}\n"
    if feedback:
        notes += "Feedback on your last turn:\n" + "\n".join(f"- {m}" for m in feedback) + "\n"
    return render_executor_step(
        today=today,
        step_id=step.step_id,
        priority=step.priority,
        iteration=iteration,
        max_iterations=config.loop.max_iterations,
        objective=step.objective,
        expected=step.expected_output,
        criteria=step.success_criteria,
        candidates=", ".join(step.tool_candidates),
        subjects=", ".join(step.subject_tickers) or "none named",
        notes=notes,
        observations="\n---\n".join(shown) if shown else "(none yet)",
    )
