"""Assembling the planner's context from run state (P23; PRD §16 inputs).

The planner reads a :class:`~agent.plan_models.PlanContext` and nothing else, so this module is the
one place that knows where each input comes from: the tool registry and circuit states give the
catalog, the disambiguator's decision record gives the assumptions, the policy effects and the
entities of an assumed reading (the six banks), the recall step gives memory hits, episodic memory
gives hints, and the budget gives the call allowance.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from agent.disambig_models import DecisionRecord
from agent.plan_config import PlanningConfig
from agent.plan_models import BudgetView, PlanContext, ToolCatalog, ToolInfo
from ara.models.enums import BreakerState, EntityKind, QueryType, ReportFormat
from ara.models.memory import MemoryHit
from ara.models.planning import Budgets, QueryProfile, Request
from ara.models.primitives import EntityRef
from memory.episodic_hints import budget_multiplier
from memory.episodic_models import RankedHint
from tools.manifest import load_manifest
from tools.report_config import ReportTemplate, load_template
from tools.tool_registry import ToolRegistry

__all__ = ["build_context", "catalog_from_registry", "scope_entities", "select_template_id"]


def catalog_from_registry(
    registry: ToolRegistry, breakers: Mapping[str, BreakerState] | None = None
) -> ToolCatalog:
    """Describe every tool the manifest declares: available or not, fallbacks, circuit state."""
    states = breakers or {}
    tools: dict[str, ToolInfo] = {}
    for name in load_manifest().names:
        usable = registry.available(name)
        tools[name] = ToolInfo(
            name=name,
            available=usable,
            fallbacks=registry.fallbacks_for(name) if usable else (),
            breaker=states.get(name, BreakerState.CLOSED),
        )
    return ToolCatalog(tools=tools)


def select_template_id(
    query_type: QueryType, output_format: ReportFormat, config: PlanningConfig
) -> str:
    """Pick the report template: the format's own when it is not a full report, else the type's."""
    if output_format is not ReportFormat.FULL_REPORT:
        return config.templates.by_format[output_format]
    return config.templates.by_query_type[query_type]


def scope_entities(profile: QueryProfile, record: DecisionRecord | None) -> tuple[EntityRef, ...]:
    """Return the entities to research: the profile's, plus those of the reading assumed.

    "What's happening with the banks?" names only a sector; the assumed reading supplies the six
    banks. Only companies with an identifier are added from a reading, and none twice.
    """
    entities = list(profile.entities)
    if record is not None and record.chosen:
        reading = next((i for i in record.report.interpretations if i.label == record.chosen), None)
        if reading is not None:
            have = {e.cik or e.name.lower() for e in entities}
            for entity in reading.entities:
                key = entity.cik or entity.name.lower()
                if key not in have and (entity.kind is not EntityKind.COMPANY or entity.cik):
                    entities.append(entity)
                    have.add(key)
    return tuple(entities)


def build_context(
    *,
    request: Request,
    profile: QueryProfile,
    config: PlanningConfig,
    catalog: ToolCatalog,
    budgets: Budgets,
    record: DecisionRecord | None = None,
    memory_hits: Sequence[MemoryHit] = (),
    hints: Sequence[RankedHint] = (),
    episodic_multiplier: float = 1.0,
    template: ReportTemplate | None = None,
) -> PlanContext:
    """Assemble the planning context.

    Args:
        request: The request (its format selects the template).
        profile: The query analysis.
        config: Planning policy.
        catalog: Tool availability and circuit states (:func:`catalog_from_registry`).
        budgets: The run budget; its remaining calls and step limit bound the plan.
        record: The disambiguation decision, if any (assumptions, policy effects, assumed reading).
        memory_hits: What semantic recall returned for this request.
        hints: Ranked episodic hints.
        episodic_multiplier: The configured factor a ``raise_budget`` hint applies (1 = ignore).
        template: Override for the template (tests); otherwise chosen from the type and format.
    """
    chosen = template or load_template(
        select_template_id(profile.query_type, request.output_format, config)
    )
    return PlanContext(
        request=request,
        profile=profile,
        assumptions=record.assumptions if record else (),
        scope_entities=scope_entities(profile, record),
        memory_hits=tuple(memory_hits),
        hints=tuple(hints),
        policy=tuple(n.effects for n in record.policy_notes) if record else (),
        catalog=catalog,
        budget=BudgetView(
            calls_remaining=budgets.calls_remaining,
            max_steps=budgets.max_steps,
            tokens_remaining=max(0, budgets.max_tokens - budgets.tokens_used),
        ),
        template=chosen,
        budget_multiplier=budget_multiplier(hints, episodic_multiplier),
    )
