"""Request intake and depth-scaled budgets (P21; PRD §7, FR-007).

Intake turns the raw words and options of a run into a :class:`~ara.models.planning.Request`:
the stakeholder, the urgency (which sets the SLA - 4 h, 1 h or 30 min, source B4.1, ledger B-16),
the output format, and the **deadline** the budget governor will enforce. It makes no model call and
reads no network; the only clock is the injected one.

:func:`plan_budget` then scales the run's allowance by *depth*. The base cap comes from the query
type (``config/budgets.yaml`` ``logical_call_caps``, ADR-007); a shorter deliverable and a tighter
SLA each take a share of it, so an urgent executive brief is not given the call budget of a full
report it could never finish in time. Scaling only ever reduces: the configured cap is a ceiling.
"""

from __future__ import annotations

import math
import re
from datetime import timedelta

from pydantic import BaseModel, ConfigDict

from agent.query_config import QueryAnalysisConfig
from ara.budget import TaskBudget
from ara.clock import Clock, SystemClock
from ara.config import BudgetsConfig
from ara.errors import InvalidRequestError
from ara.models.enums import QueryType, ReportFormat, Stakeholder, Urgency
from ara.models.planning import Budgets, Request

__all__ = ["MAX_QUERY_CHARS", "BudgetPlan", "build_request", "plan_budget"]

#: Matches ``Request.query``'s limit, checked here so the error names the cause.
MAX_QUERY_CHARS = 4000
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class BudgetPlan(BaseModel):
    """How a run's budget was derived, for the trace and the report's methodology section."""

    model_config = ConfigDict(frozen=True)

    report_type: str
    base_logical_calls: int
    depth_factor: float
    logical_calls: int
    max_attempts: int
    max_tokens: int
    sla_seconds: int


def build_request(
    query: str,
    *,
    config: QueryAnalysisConfig,
    budgets: BudgetsConfig,
    clock: Clock | None = None,
    stakeholder: Stakeholder | None = None,
    urgency: Urgency = Urgency.STANDARD,
    output_format: ReportFormat | None = None,
    interactive: bool = True,
) -> Request:
    """Build the :class:`Request` for a run.

    Args:
        query: The user's words. Control characters are removed and surrounding space trimmed.
        config: Supplies the stakeholder's usual format when none is given.
        budgets: Supplies the SLA for ``urgency``.
        clock: Injected time source (defaults to the system clock).
        stakeholder: Who asked; shapes emphasis and the default format, never the facts.
        urgency: Sets the SLA and therefore the deadline.
        output_format: Requested deliverable; defaults to the stakeholder's usual one, else a
            full report.
        interactive: False in non-interactive mode, where ambiguity is assumed rather than asked.

    Raises:
        InvalidRequestError: The query is empty after cleaning, or longer than the limit.
        ara.errors.ConfigError: ``urgency`` has no SLA in ``budgets.yaml``.
    """
    cleaned = _CONTROL.sub(" ", query).strip()
    if not cleaned:
        raise InvalidRequestError("The research query is empty; describe what you want researched.")
    if len(cleaned) > MAX_QUERY_CHARS:
        raise InvalidRequestError(
            f"The research query is {len(cleaned)} characters; the limit is {MAX_QUERY_CHARS}. "
            "Shorten it or split it into separate requests.",
            context={"length": len(cleaned)},
        )
    now = (clock or SystemClock()).now()
    fmt = output_format or (
        config.intake.stakeholder_default_format.get(stakeholder, ReportFormat.FULL_REPORT)
        if stakeholder
        else ReportFormat.FULL_REPORT
    )
    sla = budgets.sla_seconds(urgency.value)
    return Request(
        query=cleaned,
        stakeholder=stakeholder,
        urgency=urgency,
        output_format=fmt,
        received_at=now,
        deadline=now + timedelta(seconds=sla),
        interactive=interactive,
    )


def plan_budget(
    request: Request,
    query_type: QueryType,
    *,
    config: QueryAnalysisConfig,
    budgets: BudgetsConfig,
    clock: Clock | None = None,
) -> tuple[TaskBudget, BudgetPlan]:
    """Derive the run's budget from the query type, the format and the urgency.

    The logical-call cap and the token allowance are each scaled by
    ``format_factor x urgency_factor`` (never below the configured minimum, never above the base).
    Attempts keep the configured multiplier over calls; the deadline is the request's own.

    Raises:
        ara.errors.ConfigError: The report type or urgency has no entry in ``budgets.yaml``.
    """
    intake = config.intake
    report_type = intake.report_type[query_type]
    base = budgets.logical_call_cap(report_type)
    factor = round(
        intake.format_factor[request.output_format] * intake.urgency_factor[request.urgency], 4
    )
    calls = min(base, max(intake.min_logical_calls, math.ceil(base * factor)))
    tokens = min(
        budgets.task_token_budget, max(intake.min_tokens, int(budgets.task_token_budget * factor))
    )
    attempts = max(calls, int(calls * budgets.attempt_multiplier))
    state = Budgets(
        max_logical_calls=calls,
        max_attempts=attempts,
        max_tokens=tokens,
        deadline=request.deadline,
    )
    task_budget = TaskBudget(
        state, clock=clock or SystemClock(), max_attempts_per_call=budgets.max_attempts_per_call
    )
    plan = BudgetPlan(
        report_type=report_type,
        base_logical_calls=base,
        depth_factor=factor,
        logical_calls=calls,
        max_attempts=attempts,
        max_tokens=tokens,
        sla_seconds=budgets.sla_seconds(request.urgency.value),
    )
    return task_budget, plan
