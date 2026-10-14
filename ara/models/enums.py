"""Closed vocabularies shared by every ARA-1 model (Blueprint §3, §5, §12).

Every value a model may take from a fixed set lives here, so a vocabulary is defined once and a
typo becomes a validation error rather than a silently unmatched string. Members use
:class:`~enum.StrEnum` so a value serialises as its own string in JSON and in a trace line, and
compares equal to that string in a filter expression.

Vocabularies that are *policy* rather than *domain* — source tiers, cache classes, budget
providers — stay in `config/` instead, because they must be changeable without a code release
(ADR-009).
"""

from __future__ import annotations

from enum import StrEnum

__all__ = [
    "AttemptOutcome",
    "BreakerState",
    "CalcType",
    "ClaimKind",
    "ConflictCause",
    "ConflictKind",
    "CoverageState",
    "DocType",
    "EntityKind",
    "ErrorClass",
    "EvidenceKind",
    "FiscalConvention",
    "InsightKind",
    "MetricID",
    "ReportFormat",
    "ReportSection",
    "ResolutionMethod",
    "Scale",
    "SpanKind",
    "SpanStatus",
    "Stakeholder",
    "StepStatus",
    "ToolStatus",
    "Unit",
    "Urgency",
    "Verdict",
]


class Urgency(StrEnum):
    """Request urgency, which sets the SLA (PRD §7, source B4.1)."""

    STANDARD = "standard"
    """Four-hour SLA."""
    URGENT = "urgent"
    """One-hour SLA."""
    CRITICAL = "critical"
    """Thirty-minute SLA."""


class Stakeholder(StrEnum):
    """Who asked (source B4.1). Shapes emphasis and format, never the facts."""

    PORTFOLIO_MANAGER = "portfolio_manager"
    RISK_OFFICER = "risk_officer"
    CLIENT_RELATIONSHIP_MANAGER = "client_relationship_manager"


class ReportFormat(StrEnum):
    """Requested deliverable shape (PRD §7)."""

    FULL_REPORT = "full_report"
    EXECUTIVE_BRIEF = "executive_brief"
    DATA_TABLE = "data_table"
    RISK_ALERT = "risk_alert"


class QueryType(StrEnum):
    """Research request classification (PRD §14)."""

    COMPANY_PROFILE = "company_profile"
    EARNINGS = "earnings"
    RISK = "risk"
    COMPARISON = "comparison"
    CONTRADICTION_INVESTIGATION = "contradiction_investigation"
    AMBIGUOUS_MARKET = "ambiguous_market"
    MEMORY_SYNTHESIS = "memory_synthesis"
    FULL_REPORT = "full_report"


class EntityKind(StrEnum):
    """What an :class:`~ara.models.primitives.EntityRef` points at (Blueprint §3)."""

    COMPANY = "company"
    SEGMENT = "segment"
    SECTOR = "sector"
    INDEX = "index"
    PERSON = "person"
    PRODUCT = "product"


class FiscalConvention(StrEnum):
    """Fiscal-year convention a period is expressed in (PRD §36).

    A period is meaningless without it: "Q3 2024" denotes different months for a January-December
    filer than for an April-March one, and conflating the two is the temporal-confusion failure
    FA-3 exists to catch.
    """

    CALENDAR_JAN_DEC = "calendar_jan_dec"
    FISCAL_APR_MAR = "fiscal_apr_mar"
    """India and several UK-domiciled issuers."""
    FISCAL_OCT_SEP = "fiscal_oct_sep"
    """US federal government and some issuers."""
    FISCAL_JUL_JUN = "fiscal_jul_jun"
    FISCAL_52_53_WEEK = "fiscal_52_53_week"
    """Retail-style calendars whose quarters are not whole months."""
    OTHER = "other"
    """Any convention not listed; `Period.convention_note` must then say which."""


class Unit(StrEnum):
    """What a numeric value measures (PRD §32).

    Keeping currency separate from ratio and percent is what makes a unit mismatch detectable
    rather than a silent wrong answer.
    """

    CURRENCY = "currency"
    PERCENT = "percent"
    BASIS_POINTS = "basis_points"
    RATIO = "ratio"
    COUNT = "count"
    SHARES = "shares"
    DAYS = "days"
    PER_SHARE = "per_share"
    """Currency per share, e.g. EPS; carries a currency like CURRENCY does."""


class Scale(StrEnum):
    """Multiplier a reported figure is expressed in (PRD §32, source A4.2 "unit confusion")."""

    UNITS = "units"
    THOUSANDS = "thousands"
    MILLIONS = "millions"
    BILLIONS = "billions"


class DocType(StrEnum):
    """Kind of source document a piece of evidence came from (Blueprint §5)."""

    FILING_10K = "10-K"
    FILING_10Q = "10-Q"
    FILING_8K = "8-K"
    FILING_DEF14A = "DEF 14A"
    FILING_10KA = "10-K/A"
    FILING_S1 = "S-1"
    XBRL_FACTS = "xbrl_companyfacts"
    EARNINGS_RELEASE = "earnings_release"
    EARNINGS_TRANSCRIPT = "earnings_transcript"
    ANALYST_ESTIMATES = "analyst_estimates"
    FINANCIAL_STATEMENT = "financial_statement"
    COMPANY_PROFILE = "company_profile"
    NEWS_ARTICLE = "news_article"
    WEB_PAGE = "web_page"
    MEMORY_RECORD = "memory_record"
    CALCULATION = "calculation"
    """A derived figure produced by the calculation engine, not retrieved from anywhere."""
    REPORT = "report"
    """A document ARA-1 composed from cited sources (T10); not retrieved from anywhere."""


class ToolStatus(StrEnum):
    """Outcome of a logical tool call (Blueprint §5 ToolResult)."""

    OK = "ok"
    PARTIAL = "partial"
    """Some requested data returned; the gap is disclosed, never filled in."""
    ERROR = "error"
    FALLBACK = "fallback"
    """Served by a fallback source, which costs confidence (`config/fallbacks.yaml`)."""


class AttemptOutcome(StrEnum):
    """Outcome of one physical attempt inside a logical call (Blueprint §12 attempt span)."""

    SUCCESS = "success"
    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    SERVER_ERROR = "server_error"
    AUTH_ERROR = "auth_error"
    MALFORMED = "malformed"
    CONNECTION_ERROR = "connection_error"
    CIRCUIT_OPEN = "circuit_open"
    BUDGET_EXHAUSTED = "budget_exhausted"
    DATA_QUALITY = "data_quality"
    """The call completed but returned nothing usable - no results, or data too old to cite. Kept
    distinct from MALFORMED because the response was well-formed; the *content* was the problem, and
    conflating them would make a source that is merely empty look like one that is broken."""


class BreakerState(StrEnum):
    """Circuit-breaker state per tool (Blueprint §9)."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class StepStatus(StrEnum):
    """Progress of one plan step (Blueprint §3 step_status)."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    SATISFIED_BY_MEMORY = "satisfied_by_memory"
    """Answered from semantic memory instead of an external call; counts toward AB-4."""


class CoverageState(StrEnum):
    """Whether a report section has what it needs (Blueprint §3 coverage).

    The premature-termination guard (ERR-005) refuses to finish while a required section is
    ``MISSING``, and records ``DISCLOSED_GAP`` when it legitimately cannot be filled.
    """

    MISSING = "missing"
    PARTIAL = "partial"
    COMPLETE = "complete"
    DISCLOSED_GAP = "disclosed_gap"
    NOT_APPLICABLE = "not_applicable"


class ClaimKind(StrEnum):
    """Statement tag required on every report claim (CLAUDE.md §0.8, PRD §44)."""

    FACT = "FACT"
    CALCULATION = "CALCULATION"
    INTERPRETATION = "INTERPRETATION"
    UNCERTAINTY = "UNCERTAINTY"


class EvidenceKind(StrEnum):
    """What an evidence record carries (PRD §32)."""

    NUMERIC = "numeric"
    TEXTUAL = "textual"
    SENTIMENT = "sentiment"
    EVENT = "event"


class Verdict(StrEnum):
    """Verification outcome per claim (Blueprint §5 VerifResult)."""

    VERIFIED = "verified"
    CORRECTED = "corrected"
    REMOVED = "removed"
    DOWNGRADED = "downgraded"
    UNVERIFIABLE = "unverifiable"


class ConflictCause(StrEnum):
    """Why two sources disagree (PRD §38, Blueprint §8).

    Order matters operationally: everything before ``TRUE_DISAGREEMENT`` is a reconcilable
    difference, and the resolution protocol must rule those out before preferring a tier.
    """

    UNIT_OR_SCALE = "unit_or_scale"
    DEFINITION = "definition"
    """Different scope or basis: consolidated vs segment, GAAP vs non-GAAP."""
    TEMPORAL = "temporal"
    RESTATEMENT = "restatement"
    TRUE_DISAGREEMENT = "true_disagreement"
    UNKNOWN = "unknown"


class ConflictKind(StrEnum):
    """What a conflict is about (PRD §35)."""

    QUANTITATIVE = "quantitative"
    """Two figures for one entity, metric and period that differ by more than the tolerance."""
    STANCE = "stance"
    """Two sources take opposite positions on the same topic at about the same time."""


class ResolutionMethod(StrEnum):
    """How a conflict was settled (PRD §38)."""

    RECONCILED_UNITS = "reconciled_units"
    SCOPE_SEPARATED = "scope_separated"
    """Not a conflict after all: both values kept, each labelled with its scope."""
    PERIOD_SEPARATED = "period_separated"
    RESTATEMENT_LATEST = "restatement_latest"
    HIGHEST_TIER = "highest_tier"
    RANGE_REPORTED = "range_reported"
    """Sources disagree irreconcilably: report the range with reasons. Never average."""
    UNRESOLVED = "unresolved"


class TriangulationOutcome(StrEnum):
    """What independent corroboration of one figure came to (PRD §39)."""

    HIGH = "high"
    """Two or more independent origins agree within tolerance."""
    RANGE = "range"
    """At least two independent origins and no two agree: report the range, with reasons."""
    SINGLE_SOURCE = "single_source"
    """Fewer than two independent origins: flagged, and confidence is capped."""


class InsightKind(StrEnum):
    """Category of a non-obvious observation (PRD §40, AD-1)."""

    SENTIMENT_FACT_DIVERGENCE = "sentiment_fact_divergence"
    TREND_INFLECTION = "trend_inflection"
    CROSS_SOURCE_SYNTHESIS = "cross_source_synthesis"
    PEER_OUTLIER = "peer_outlier"
    RISK_EMERGENCE = "risk_emergence"
    GUIDANCE_DELTA = "guidance_delta"
    SEGMENT_MIX_SHIFT = "segment_mix_shift"


class CalcType(StrEnum):
    """Deterministic calculation the engine supports (PRD §42, TOOL-012)."""

    GROWTH_YOY = "growth_yoy"
    GROWTH_QOQ = "growth_qoq"
    CAGR = "cagr"
    MARGIN = "margin"
    ROE = "roe"
    ROA = "roa"
    ROIC = "roic"
    EBITDA = "ebitda"
    EBITDA_MARGIN = "ebitda_margin"
    FREE_CASH_FLOW = "free_cash_flow"
    LEVERAGE = "leverage"
    COVERAGE = "coverage"
    PE_RATIO = "pe_ratio"
    EV_EBITDA = "ev_ebitda"
    DCF = "dcf"
    EFFICIENCY_RATIO = "efficiency_ratio"
    BASIS_POINT_DELTA = "basis_point_delta"
    SUMMARY_STATISTICS = "summary_statistics"
    PEER_RANKING = "peer_ranking"
    RATIO = "ratio"
    """Generic quotient of two same-unit quantities, e.g. a segment margin (T09)."""


class ReportSection(StrEnum):
    """Full-report sections in order (PRD §44)."""

    EXECUTIVE_SUMMARY = "executive_summary"
    SCOPE_AND_ASSUMPTIONS = "scope_and_assumptions"
    COMPANY_OVERVIEW = "company_overview"
    FINANCIAL_ANALYSIS = "financial_analysis"
    KEY_DEVELOPMENTS = "key_developments"
    RISK_ASSESSMENT = "risk_assessment"
    COMPETITIVE_POSITION = "competitive_position"
    CROSS_SOURCE_FINDINGS = "cross_source_findings"
    QUANTITATIVE_ANALYSIS = "quantitative_analysis"
    OUTLOOK_SCENARIOS = "outlook_scenarios"
    """Labelled INTERPRETATION with stated assumptions; never a recommendation (CLAUDE.md §0.7)."""
    RESEARCH_METHODOLOGY = "research_methodology"
    DATA_LIMITATIONS = "data_limitations"
    SOURCES = "sources"
    CONFIDENCE_AND_VERIFICATION = "confidence_and_verification"


class ErrorClass(StrEnum):
    """Error taxonomy from PRD §46 (source A4.2), used for recovery routing.

    The retry policy acts on ``TRANSIENT`` only (PRD §47). ``QUOTA`` is transient in principle but
    not worth retrying inside a run, since the window is longer than the run.
    """

    TRANSIENT = "transient"
    PERMANENT = "permanent"
    QUOTA = "quota"
    QUALITY = "quality"
    """The call succeeded but the data is stale, missing or contradictory."""
    REASONING = "reasoning"
    """The agent itself went wrong: hallucination, circular reasoning, premature stop."""


class SpanKind(StrEnum):
    """Trace span kinds (Blueprint §12)."""

    QUERY = "query"
    ANALYSIS = "analysis"
    DISAMBIGUATION = "disambiguation"
    PLAN = "plan"
    PLAN_REVISION = "plan_revision"
    STEP = "step"
    THOUGHT = "thought"
    TOOL_CALL = "tool_call"
    ATTEMPT = "attempt"
    INJECTED_FAULT = "injected_fault"
    """A fault deliberately injected by ``agent/fault_injection.py`` (PRD §73).

    Not in the Blueprint §12 kind list, which enumerates the kinds a *production* run emits. A
    distinct kind is what makes an injected failure separable from a real one by filtering the trace
    rather than by matching a string in an error message, which is the Challenge 8 requirement."""
    FALLBACK = "fallback"
    BREAKER = "breaker"
    GUARD = "guard"
    """A loop guard acted (P24): a duplicate call blocked, a replan requested, a premature finish
    turned back (PRD §56, §57). Separate from ``tool_call`` so a blocked call, which never reached
    a tool, is not counted as one by the tool-efficiency metric (AB-1)."""
    NODE = "node"
    """One visit to a graph node that has no kind of its own (P25): the step selector, the executor
    wrapper and the gap checker. The executor's own ``step`` spans nest inside it, so a metric that
    counts steps is not doubled by the wrapper."""
    MEMORY_READ = "memory_read"
    MEMORY_WRITE = "memory_write"
    EVIDENCE = "evidence"
    CONFLICT = "conflict"
    RESOLUTION = "resolution"
    VERIFICATION = "verification"
    REPORT = "report"
    METRIC = "metric"


class SpanStatus(StrEnum):
    """Terminal status of a span (Blueprint §12)."""

    OK = "ok"
    ERROR = "error"
    DEGRADED = "degraded"
    """Completed, but with a disclosed loss of quality or coverage."""


class MetricID(StrEnum):
    """The 22 evaluation metrics (PRD §62) plus the judge and scoring additions."""

    FA_1 = "FA-1"
    FA_2 = "FA-2"
    FA_3 = "FA-3"
    FA_4 = "FA-4"
    FA_5 = "FA-5"
    CO_1 = "CO-1"
    CO_2 = "CO-2"
    CO_3 = "CO-3"
    CO_4 = "CO-4"
    AD_1 = "AD-1"
    AD_2 = "AD-2"
    AD_3 = "AD-3"
    AD_4 = "AD-4"
    CS_1 = "CS-1"
    CS_2 = "CS-2"
    CS_3 = "CS-3"
    CS_4 = "CS-4"
    AB_1 = "AB-1"
    AB_2 = "AB-2"
    AB_3 = "AB-3"
    AB_4 = "AB-4"
    AB_5 = "AB-5"


#: Multiplier for each :class:`Scale`, as Decimal-safe integers (PRD §42: no float arithmetic).
SCALE_FACTORS: dict[Scale, int] = {
    Scale.UNITS: 1,
    Scale.THOUSANDS: 1_000,
    Scale.MILLIONS: 1_000_000,
    Scale.BILLIONS: 1_000_000_000,
}

#: Units that require a currency code; every other unit must not carry one.
CURRENCY_UNITS: frozenset[Unit] = frozenset({Unit.CURRENCY, Unit.PER_SHARE})

#: Causes that a reconciliation step can resolve without preferring one source over another.
RECONCILABLE_CAUSES: frozenset[ConflictCause] = frozenset(
    {
        ConflictCause.UNIT_OR_SCALE,
        ConflictCause.DEFINITION,
        ConflictCause.TEMPORAL,
        ConflictCause.RESTATEMENT,
    }
)
