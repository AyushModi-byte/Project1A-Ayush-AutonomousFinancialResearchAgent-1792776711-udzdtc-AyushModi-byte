"""Query analyzer: classify and structure an incoming request (P21; PRD §14, FR-002, FR-010).

The pipeline is *model proposes, rules and the SEC table dispose*:

1. A structured-output call asks the ``classify`` route for a
   :class:`~agent.query_models.QueryDraft`.
   A malformed reply gets **one** repair retry (the validation errors are fed back); a second
   failure, or an outage, drops to the deterministic classifier and says so in a flag.
2. Entities are validated against the SEC company-tickers table and the query text
   (:mod:`agent.query_entities`): the model cannot supply an identifier or add a company the request
   does not name, and an entity the table cannot identify is reported unresolved, not guessed.
3. The type is checked against the evidence, complexity against the rule value, and ambiguity is
   bounded by the rule score so a model cannot manufacture a clarifying question.
4. The temporal detector and the fiscal-period resolver add the as-of requirement and any periods
   that can be placed on the calendar.

Everything the model says that survives is recorded in the result; everything it says that does not
is recorded as a flag. The analyzer never recommends or predicts - it only reads the question.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel

from agent.entity_resolver import TickerTable
from agent.entity_scan import find_mentions
from agent.prompts import (
    QUERY_ANALYSIS_SYSTEM,
    QUERY_ANALYSIS_VERSION,
    render_query_analysis,
    render_repair,
)
from agent.query_config import QueryAnalysisConfig
from agent.query_entities import build_entity_set
from agent.query_heuristics import (
    Counts,
    classify_type,
    extract_metrics,
    parse_timeframe,
    reconcile_type,
    rule_ambiguity,
    rule_complexity,
    select_sections,
)
from agent.query_models import AnalysisFlag, AnalysisResult, FlagCode, QueryDraft
from agent.query_timeframe import resolve_periods
from agent.temporal_sensitivity import detect_temporal_sensitivity
from ara.budget import TaskBudget
from ara.clock import Clock, SystemClock
from ara.config import TaskClass
from ara.errors import LLMError, LLMResponseError
from ara.fiscal import FiscalCalendarProvider
from ara.models.enums import EntityKind, QueryType, ReportSection
from ara.models.planning import QueryProfile, Request
from ara.usage import TokenUsage

__all__ = ["QueryAnalyzer", "StructuredLLM", "response_problems"]

_ModelT = TypeVar("_ModelT", bound=BaseModel)
_ModelT_co = TypeVar("_ModelT_co", bound=BaseModel, covariant=True)
_SLUG = re.compile(r"[^a-z0-9]+")
_NOTE_LIMIT = 300
Method = Literal["llm", "llm_repaired", "heuristic"]


class _Result(Protocol[_ModelT_co]):
    """The part of :class:`~agent.llm.base.ModelResult` the analyzer reads."""

    @property
    def value(self) -> _ModelT_co:
        """The validated completion."""
        ...

    @property
    def provider(self) -> str:
        """Provider that answered."""
        ...

    @property
    def model(self) -> str:
        """Model that answered."""
        ...

    @property
    def usage(self) -> TokenUsage:
        """Token usage of the call."""
        ...


class StructuredLLM(Protocol):
    """What the analyzer needs from the model layer; :class:`~agent.llm.router.LLMRouter` fits."""

    async def generate_model(
        self,
        task: TaskClass,
        prompt: str,
        schema: type[_ModelT],
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
    ) -> _Result[_ModelT]:
        """Return a schema-validated completion for ``task``."""
        ...


class _Asked:
    """What the model step produced: a draft (or None), its provenance and any flags."""

    __slots__ = ("draft", "flags", "method", "model", "provider", "tokens")

    def __init__(self) -> None:
        self.draft: QueryDraft | None = None
        self.flags: list[AnalysisFlag] = []
        self.method: Method = "heuristic"
        self.provider: str | None = None
        self.model: str | None = None
        self.tokens = 0


class QueryAnalyzer:
    """Turns a :class:`~ara.models.planning.Request` into a validated profile.

    Args:
        llm: Structured-output client, or None to run the deterministic classifier only.
        table: The SEC company-tickers table (real data; see :class:`TickerTable`).
        config: Query-analysis policy.
        clock: Injected time source; its date is the as-of date of a time-sensitive request.
        fiscal: Optional source of fiscal calendars, to place "Q3 2024" on the calendar.
        budget: Optional task budget; model tokens are charged to it (TD-025) and a spent token
            allowance skips the model call rather than overrunning.
    """

    def __init__(
        self,
        *,
        llm: StructuredLLM | None,
        table: TickerTable,
        config: QueryAnalysisConfig,
        clock: Clock | None = None,
        fiscal: FiscalCalendarProvider | None = None,
        budget: TaskBudget | None = None,
    ) -> None:
        self._llm = llm
        self._table = table
        self._config = config
        self._clock = clock or SystemClock()
        self._fiscal = fiscal
        self._budget = budget

    async def analyze(self, request: Request) -> AnalysisResult:
        """Classify and structure ``request``.

        A model failure is a flag and the heuristic path, never an exception. A configuration or
        programming error still propagates.
        """
        query = request.query
        today = self._clock.now().date()
        asked = await self._ask_model(request, today.isoformat())
        draft = asked.draft
        flags = list(asked.flags)

        mentions = find_mentions(query, self._config, self._table)
        entities = build_entity_set(
            query, draft.entities if draft else (), mentions, self._table, self._config
        )
        flags += [AnalysisFlag(code=c, detail=d) for c, d in entities.flags]
        counts = entities.counts

        reading = classify_type(query, counts, self._config)
        query_type = reading.query_type
        if draft is not None:
            query_type, why = reconcile_type(draft.query_type, query, counts, self._config)
            if why:
                flags.append(AnalysisFlag(code=FlagCode.TYPE_OVERRIDDEN, detail=why))
        if reading.defaulted:
            flags.append(
                AnalysisFlag(
                    code=FlagCode.TYPE_DEFAULTED,
                    detail="no phrase in the request names an analysis; the type is the "
                    "default for the entities found",
                )
            )

        refs = tuple(item.entity for item in entities.resolved)
        timeframe = parse_timeframe(query)
        periods = await resolve_periods(timeframe, refs, self._fiscal)
        flags += [AnalysisFlag(code=c, detail=d) for c, d in periods.flags]

        has_window = timeframe.has_window or bool(draft and draft.timeframe_text)
        rule_score, rule_missing = rule_ambiguity(
            query,
            query_type,
            counts,
            has_window=has_window,
            defaulted=reading.defaulted,
            config=self._config,
        )
        ambiguity, missing = self._ambiguity(draft, rule_score, rule_missing, flags, query_type)

        temporal = detect_temporal_sensitivity(query, self._config.temporal, today=today)
        if temporal.sensitive and temporal.as_of_requirement:
            flags.append(
                AnalysisFlag(code=FlagCode.TEMPORAL_SENSITIVE, detail=temporal.as_of_requirement)
            )

        profile = QueryProfile(
            query_type=query_type,
            complexity=self._complexity(draft, query_type, counts, flags),
            entities=refs,
            periods=periods.periods,
            timeframe_note=self._timeframe_note(periods.note, draft, periods.convention),
            ambiguity=ambiguity,
            missing_dimensions=missing,
            temporal_sensitivity=temporal.sensitive,
            metric_focus=self._metrics(query, draft),
            requested_sections=self._sections(query_type, query, draft),
            unresolved_entities=tuple(
                item.entity.name
                for item in entities.resolved
                if item.entity.kind is EntityKind.COMPANY and item.entity.cik is None
            ),
            temporal_signals=temporal.signals,
            as_of_date=temporal.as_of,
        )
        return AnalysisResult(
            profile=profile,
            flags=tuple(flags),
            method=asked.method,
            resolutions=entities.resolved,
            provider=asked.provider,
            model=asked.model,
            tokens_used=asked.tokens,
            prompt_version=QUERY_ANALYSIS_VERSION,
        )

    # ------------------------------------------------------------------ model call
    async def _ask_model(self, request: Request, today: str) -> _Asked:
        """Ask the model, repairing a malformed reply once; fall back to rules on failure."""
        out = _Asked()
        if self._llm is None:
            return out
        if self._budget is not None and self._budget.budgets.tokens_remaining == 0:
            out.flags.append(_fallback("the task token allowance is spent"))
            return out
        fmt = request.output_format.value
        prompt = render_query_analysis(query=request.query, today=today, output_format=fmt)
        problems = ""
        for attempt in (1, 2):
            try:
                result = await self._llm.generate_model(
                    "classify", prompt, QueryDraft, system=QUERY_ANALYSIS_SYSTEM
                )
            except LLMResponseError as exc:
                problems = response_problems(exc)
                if attempt == 2:
                    out.flags.append(_fallback(f"the repair retry was also invalid: {problems}"))
                    return out
                prompt = render_repair(
                    query=request.query, today=today, output_format=fmt, problems=problems
                )
                continue
            except LLMError as exc:
                out.flags.append(_fallback(f"the model layer failed: {exc.message}"))
                return out
            out.tokens = result.usage.billed_tokens
            if self._budget is not None:
                self._budget.add_tokens(out.tokens)
            out.draft, out.provider, out.model = result.value, result.provider, result.model
            out.method = "llm" if attempt == 1 else "llm_repaired"
            if attempt == 2:
                out.flags.append(
                    AnalysisFlag(
                        code=FlagCode.LLM_REPAIRED,
                        detail=f"the first reply was malformed ({problems}); the retry was valid",
                    )
                )
            break
        return out

    # ------------------------------------------------------------------ field rules
    def _complexity(
        self,
        draft: QueryDraft | None,
        query_type: QueryType,
        counts: Counts,
        flags: list[AnalysisFlag],
    ) -> int:
        """Use the model's complexity when near the rule value, else the rule value."""
        rule = rule_complexity(query_type, counts, self._config)
        if draft is None or abs(draft.complexity - rule) <= self._config.complexity.llm_tolerance:
            return rule if draft is None else draft.complexity
        flags.append(
            AnalysisFlag(
                code=FlagCode.COMPLEXITY_OVERRIDDEN,
                detail=f"model said {draft.complexity}, rules say {rule} for a "
                f"{query_type.value} request; the rule value was used",
            )
        )
        return rule

    def _ambiguity(
        self,
        draft: QueryDraft | None,
        rule_score: float,
        rule_missing: tuple[str, ...],
        flags: list[AnalysisFlag],
        query_type: QueryType,
    ) -> tuple[float, tuple[str, ...]]:
        """Bound the model's ambiguity by the rule score.

        The headroom keeps the invariant ``QueryProfile`` enforces: a score of 0.5 or more needs a
        named dimension, and any rule score above zero names one, while a rule score of zero lets
        the model reach at most ``llm_headroom`` (< 0.5).
        """
        if draft is None:
            return rule_score, rule_missing
        ceiling = rule_score + self._config.ambiguity.llm_headroom
        score = max(rule_score, min(draft.ambiguity_score, ceiling))
        if draft.ambiguity_score > ceiling:
            flags.append(
                AnalysisFlag(
                    code=FlagCode.AMBIGUITY_ADJUSTED,
                    detail=f"model scored ambiguity {draft.ambiguity_score:.2f}; the rules "
                    f"support at most {ceiling:.2f}",
                )
            )
        # A request about earlier research takes its companies from memory, so the model's "no
        # entity set" does not apply to it (P48).
        skip = {"entity_set"} if query_type is QueryType.MEMORY_SYNTHESIS else set()
        stated = (m.strip()[:60] for m in draft.missing_dimensions if m.strip() not in skip)
        missing = tuple(dict.fromkeys([*rule_missing, *stated]))
        return round(score, 2), missing

    def _metrics(self, query: str, draft: QueryDraft | None) -> tuple[str, ...]:
        """Union of rule-matched and model-named metrics, as snake_case slugs."""
        named = (
            _SLUG.sub("_", m.lower()).strip("_")
            for m in (draft.metrics_of_interest if draft else ())
        )
        return tuple(
            dict.fromkeys([*extract_metrics(query, self._config), *(m for m in named if m)])
        )[:12]

    def _sections(
        self, query_type: QueryType, query: str, draft: QueryDraft | None
    ) -> tuple[ReportSection, ...]:
        """Default and cue sections, plus any the model asked for, in report order."""
        wanted = set(select_sections(query_type, query, self._config))
        if draft:
            wanted |= set(draft.requested_sections)
        return tuple(section for section in ReportSection if section in wanted)

    @staticmethod
    def _timeframe_note(
        note: str | None, draft: QueryDraft | None, convention: object
    ) -> str | None:
        """Describe the timeframe and fiscal-convention hint, bounded to the profile's limit."""
        hint = convention or (draft.fiscal_convention_hint if draft else None)
        parts = [note or (draft.timeframe_text if draft else None)]
        if hint:
            parts.append(f"fiscal convention: {getattr(hint, 'value', hint)}")
        return "; ".join(p for p in parts if p)[:_NOTE_LIMIT] or None


def _fallback(reason: str) -> AnalysisFlag:
    """Return the flag for dropping to the deterministic classifier."""
    return AnalysisFlag(
        code=FlagCode.LLM_FALLBACK_HEURISTIC, detail=f"classified by deterministic rules: {reason}"
    )


def response_problems(exc: LLMResponseError) -> str:
    """Summarise a malformed reply's validation problems for the repair prompt (no raw values)."""
    errors = exc.context.get("errors")
    if isinstance(errors, Sequence) and not isinstance(errors, str):
        return "; ".join(str(e) for e in errors[:6])
    return exc.message[:300]
