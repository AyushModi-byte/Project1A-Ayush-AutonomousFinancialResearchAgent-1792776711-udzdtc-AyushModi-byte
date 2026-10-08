"""Deterministic query reading: type, complexity, ambiguity, timeframe, metrics, sections (P21).

These rules do two jobs. They are the **fallback** when no valid model reply can be obtained
(PRD §14 error handling), and they are the **check** on a model reply that came back valid but
contradicts the evidence - a "comparison" with one company in it, a single-company "earnings"
request that names nobody. The thresholds and cue lists are data in ``config/query_analysis.yaml``;
the functions here only apply them.

Nothing in this module touches the network or a model, so every function is a plain function of its
arguments and the tests need no doubles.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agent.query_config import AmbiguityConfig, QueryAnalysisConfig
from agent.text_norm import straighten_apostrophes
from ara.models.enums import QueryType, ReportSection

__all__ = [
    "Counts",
    "Timeframe",
    "TypeReading",
    "classify_type",
    "extract_metrics",
    "parse_timeframe",
    "reconcile_type",
    "rule_ambiguity",
    "rule_complexity",
    "select_sections",
]

#: Query types that are about one or more specific companies and so are meaningless without one.
_NEEDS_COMPANY = frozenset(
    {
        QueryType.COMPANY_PROFILE,
        QueryType.EARNINGS,
        QueryType.RISK,
        QueryType.CONTRADICTION_INVESTIGATION,
        QueryType.FULL_REPORT,
    }
)


def _norm(text: str) -> str:
    """Lower-case a query and straighten typographic apostrophes."""
    return straighten_apostrophes(text.lower())


def contains_phrase(text: str, phrases: tuple[str, ...]) -> str | None:
    """Return the first phrase found on word boundaries, else None."""
    for phrase in phrases:
        if re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text):
            return phrase
    return None


@dataclass(frozen=True, slots=True)
class Counts:
    """How many entities of each kind a query names (after resolution)."""

    companies: int = 0
    segments: int = 0
    sectors_or_indices: int = 0
    unresolved: int = 0
    """Companies counted in ``companies`` that the SEC table could not identify."""
    company_names: tuple[str, ...] = ()

    @property
    def comparable(self) -> int:
        """Entities a comparison can set side by side."""
        return self.companies + self.segments + self.sectors_or_indices


@dataclass(frozen=True, slots=True)
class TypeReading:
    """A query type and how it was reached."""

    query_type: QueryType
    cue: str | None
    """The phrase that decided it; None when the type is a default."""
    defaulted: bool


# ---------------------------------------------------------------------------- type
def classify_type(query: str, counts: Counts, config: QueryAnalysisConfig) -> TypeReading:
    """Classify a query from its cue phrases and the entities it names.

    A comparison cue counts only with two or more comparable entities, because "Compare actual
    results to consensus" is a request about one company, not a comparison of companies. A cue for
    an analysis of a company (profile, earnings, risk ...) counts only when a company is named, so
    "Tell me about the banks" stays an ambiguous market question.
    """
    text = _norm(query)
    for cue in config.type_cues:
        if cue.type is QueryType.COMPARISON and counts.comparable < 2:
            continue
        if cue.type in _NEEDS_COMPANY and counts.companies == 0:
            continue
        phrase = contains_phrase(text, cue.phrases)
        if phrase is not None:
            return TypeReading(cue.type, phrase, defaulted=False)
    if counts.companies == 0:
        return TypeReading(QueryType.AMBIGUOUS_MARKET, None, defaulted=True)
    if counts.comparable >= 2:
        return TypeReading(QueryType.COMPARISON, None, defaulted=True)
    return TypeReading(QueryType.COMPANY_PROFILE, None, defaulted=True)


def reconcile_type(
    proposed: QueryType, query: str, counts: Counts, config: QueryAnalysisConfig
) -> tuple[QueryType, str | None]:
    """Check a model-proposed type against the evidence; return the type to use and why changed.

    Only two contradictions are overridden, both checkable without judgement: a comparison with
    fewer than two comparable entities, and a company-specific type with no company named. Any
    other disagreement with the rules is left to the model, which has read the whole sentence.
    """
    if proposed is QueryType.COMPARISON and counts.comparable < 2:
        rule = classify_type(query, counts, config).query_type
        return rule, (
            f"model said comparison but the query names {counts.comparable} comparable "
            f"entit{'y' if counts.comparable == 1 else 'ies'}; rules chose {rule.value}"
        )
    if proposed in _NEEDS_COMPANY and counts.companies == 0:
        return QueryType.AMBIGUOUS_MARKET, (
            f"model said {proposed.value} but no company is named or identifiable; "
            "treated as an ambiguous market question"
        )
    return proposed, None


def rule_complexity(query_type: QueryType, counts: Counts, config: QueryAnalysisConfig) -> int:
    """Return the rule-based complexity 1-5: the type's base plus a bonus for many companies."""
    rule = config.complexity
    extra = max(counts.companies - rule.extra_companies_after, 0) * rule.extra_company_bonus
    return min(rule.base[query_type] + extra, 5)


# ---------------------------------------------------------------------------- timeframe
_QUARTER = re.compile(r"\bq([1-4])\s*(?:of\s+)?(?:fy\s*)?'?(\d{4}|\d{2})\b", re.IGNORECASE)
_FISCAL_YEAR = re.compile(r"\b(?:fy|fiscal(?:\s+year)?)\s*'?(\d{4})\b", re.IGNORECASE)
_CALENDAR_YEAR = re.compile(r"\b(?:cy|calendar(?:\s+year)?)\s*(\d{4})\b", re.IGNORECASE)
_BARE_YEAR = re.compile(r"(?<![\d$.,])\b(19|20)(\d{2})\b(?![\d%])")
_RELATIVE = re.compile(
    r"\b(?:most recent|latest|last|past|previous|current|this)\s+(?:\d+\s+)?"
    r"(?:fiscal\s+)?(?:quarters?|years?|months?|weeks?|days?)\b"
    r"|\bytd\b|\byear[- ]to[- ]date\b|\brecent(?:ly)?\b|\blately\b|\bcurrent(?:ly)?\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Timeframe:
    """What a query says about time, before any company's fiscal calendar is applied."""

    quarters: tuple[tuple[int, int], ...] = ()
    """(year, quarter) pairs written ``Q3 2024``; fiscal or calendar is not stated."""
    fiscal_years: tuple[int, ...] = ()
    """Years written ``FY2024``: a fiscal year in the company's own convention."""
    calendar_years: tuple[int, ...] = ()
    """Years written ``CY2023`` / ``calendar 2023``: unambiguous January-December."""
    bare_years: tuple[int, ...] = ()
    """Years written plainly (``2023``): calendar or fiscal is not stated."""
    relative: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def has_window(self) -> bool:
        """Return True when the query bounds time at all."""
        return bool(
            self.quarters
            or self.fiscal_years
            or self.calendar_years
            or self.bare_years
            or self.relative
        )

    @property
    def needs_fiscal_calendar(self) -> bool:
        """Return True when a period is named whose meaning depends on the company's year-end."""
        return bool(self.quarters or self.fiscal_years or self.bare_years)

    def describe(self) -> str | None:
        """Return a short human-readable description (for ``timeframe_note``), or None."""
        parts: list[str] = []
        parts += [f"Q{q} {year}" for year, q in self.quarters]
        parts += [f"FY{year}" for year in self.fiscal_years]
        parts += [f"calendar {year}" for year in self.calendar_years]
        parts += [str(year) for year in self.bare_years]
        if self.relative:
            parts.append(self.relative)
        return ", ".join(parts) or None


def _year(raw: str) -> int:
    """Expand a two-digit year to 20xx."""
    return int(raw) if len(raw) == 4 else 2000 + int(raw)


def parse_timeframe(query: str) -> Timeframe:
    """Read the time references in a query without applying any fiscal calendar."""
    text = _norm(query)
    quarters = tuple((_year(y), int(q)) for q, y in _QUARTER.findall(text))
    stripped = _QUARTER.sub(" ", text)
    fiscal = tuple(int(y) for y in _FISCAL_YEAR.findall(stripped))
    stripped = _FISCAL_YEAR.sub(" ", stripped)
    calendar = tuple(int(y) for y in _CALENDAR_YEAR.findall(stripped))
    stripped = _CALENDAR_YEAR.sub(" ", stripped)
    bare = tuple(int(a + b) for a, b in _BARE_YEAR.findall(stripped))
    relative = _RELATIVE.search(stripped)
    notes: list[str] = []
    if quarters:
        notes.append(
            "a quarter written 'Qn YYYY' is a fiscal quarter for some issuers and a calendar "
            "quarter for others; it is placed using the company's own fiscal year-end"
        )
    if bare:
        notes.append("a bare year does not say whether it is a fiscal or a calendar year")
    return Timeframe(
        quarters=quarters,
        fiscal_years=fiscal,
        calendar_years=calendar,
        bare_years=bare,
        relative=relative.group(0) if relative else None,
        notes=notes,
    )


# ---------------------------------------------------------------------------- ambiguity
def rule_ambiguity(
    query: str,
    query_type: QueryType,
    counts: Counts,
    *,
    has_window: bool,
    defaulted: bool,
    config: QueryAnalysisConfig,
) -> tuple[float, tuple[str, ...]]:
    """Return the rule-based ambiguity (0-1) and the PRD §15 dimensions that are missing.

    Each cause adds its configured weight; the sum is capped at 1. Dimension names follow PRD §15:
    ``entity_set``, ``geography``, ``time_window``, ``metric_focus``, ``audience`` (audience is the
    stakeholder, which intake records, so it is never reported missing here), plus
    ``entity_identifier`` and ``entity_interpretation``.
    """
    cfg: AmbiguityConfig = config.ambiguity
    weights = cfg.weights
    text = _norm(query)
    score = 0.0
    missing: list[str] = []
    memory = query_type is QueryType.MEMORY_SYNTHESIS

    if not memory and counts.companies + counts.segments == 0:
        score += weights["no_comparable_entity"]
        missing.append("entity_set")
    if not memory and counts.sectors_or_indices and counts.companies == 0:
        score += weights["sector_or_index_only"]
        missing.append("geography")
    open_ended = contains_phrase(text, config.vague_scope_phrases)
    if open_ended and (defaulted or query_type is QueryType.AMBIGUOUS_MARKET):
        score += weights["vague_scope"]
        missing.append("metric_focus")
    # A second company in the query settles which sense of a bare name is meant ("Apple and
    # Microsoft"), so the penalty applies to a lone name only.
    meanings = [n for n in counts.company_names if n.lower() in config.multi_meaning]
    if defaulted and meanings and counts.companies == 1:
        score += weights["multi_meaning"]
        missing.append("entity_interpretation")
    if query_type in cfg.time_window_types and not has_window:
        score += weights["no_time_window"]
        missing.append("time_window")
    if counts.unresolved:
        score += weights["unresolved_company"] * min(counts.unresolved, 2)
        missing.append("entity_identifier")
    return round(min(score, 1.0), 2), tuple(dict.fromkeys(missing))


# ---------------------------------------------------------------------------- metrics, sections
def extract_metrics(query: str, config: QueryAnalysisConfig) -> tuple[str, ...]:
    """Return the metric names whose cue phrases appear in the query, in catalogue order."""
    text = _norm(query)
    return tuple(name for name, phrases in config.metrics.items() if contains_phrase(text, phrases))


def select_sections(
    query_type: QueryType, query: str, config: QueryAnalysisConfig
) -> tuple[ReportSection, ...]:
    """Return the type's default sections plus any a phrase in the query adds, in report order."""
    text = _norm(query)
    wanted = set(config.default_sections[query_type])
    for section, phrases in config.section_cues.items():
        if contains_phrase(text, phrases):
            wanted.add(section)
    return tuple(section for section in ReportSection if section in wanted)
