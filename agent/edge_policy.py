"""Edge-case policy handlers (P22; PRD §15, FR-009, FR-010).

Five situations change what a research run may claim, and each is handled the same way: it is
**recognised from evidence**, it **removes tools or lowers confidence** (never adds a source), and
it produces a **disclosure** the report must carry.

- **private company**: recognised from a named company the SEC table cannot identify. SEC tools
  are dropped, web and news preferred, confidence capped, nothing cited as a filing.
- **recent IPO**: recognised from the profile tool's listing status (or months since the first
  filing). S-1 / 424B4 first, no long trend, CO-3 exempt with disclosure.
- **insufficient history**: recognised from years of filed history below the minimum. The trend
  length is limited and CO-3 is exempt with disclosure.
- **rapidly changing events**: recognised from the analyzer's ``temporal_sensitivity``. As-of
  stamps are required and the searches are repeated before finalising.
- **incomplete API results**: recognised from gaps reported by tools. Each gap is named and
  confidence is capped.

The handlers are pure functions of their inputs. They make no tool call: whether a company is a
recent IPO is known only after the profile tool has run, so that result is *passed in*.
"""

from __future__ import annotations

from collections.abc import Sequence

from agent.disambig_config import DisambiguationConfig
from agent.edge_models import (
    CompanyHistory,
    DataGap,
    PolicyEffects,
    PolicyKind,
    PolicyNote,
)
from agent.query_models import AnalysisResult
from ara.models.planning import Assumption

__all__ = ["apply_edge_policies", "combined_confidence_cap"]


def _private_notes(analysis: AnalysisResult, config: DisambiguationConfig) -> list[PolicyNote]:
    """One note per named company the SEC table could not identify."""
    cfg = config.edge_cases.private_company
    notes: list[PolicyNote] = []
    unresolved = [i for i in analysis.resolutions if i.resolution == "unresolved"]
    for n, item in enumerate(unresolved, start=1):
        name = item.entity.name
        claim = {
            "private": "appears to be privately held (the model's unverified reading)",
            "foreign": "appears to be listed outside the US (the model's unverified reading)",
            "public_us": "was described as US-listed by the model, but is not in the SEC table",
        }.get(item.listing_hint, "is not an SEC registrant in the company-tickers table")
        notes.append(
            PolicyNote(
                kind=PolicyKind.PRIVATE_COMPANY,
                subject=name,
                disclosure=(
                    f"{name} {claim}, so there are no SEC filings to cite: no 10-K, 10-Q or "
                    "8-K was or will be presented for it. Statements about it rest on news and web "
                    "sources (lower reliability tiers), and report confidence is capped at "
                    f"{config.confidence_caps.private_company:.0%}."
                ),
                effects=PolicyEffects(
                    exclude_tools=cfg.exclude_tools,
                    prefer_tools=cfg.prefer_tools,
                    confidence_cap=config.confidence_caps.private_company,
                ),
                forbidden=(
                    f"cite an SEC filing for {name}",
                    f"present web-sourced figures for {name} as reported financial statements",
                ),
                assumption=Assumption(
                    assumption_id=f"P-PRIVATE-{n}",
                    dimension="entity_identifier",
                    chosen=f"proceed on {name} using non-SEC sources only",
                    alternatives=(
                        "ask for a ticker or CIK",
                        "stop and report that no filings exist",
                    ),
                    rationale=(
                        "Refusing would answer nothing; proceeding is useful if the limits are "
                        "stated. The table is the only identifier source, so none is invented."
                    ),
                    confidence=0.5,
                ),
            )
        )
    return notes


def _history_notes(
    histories: Sequence[CompanyHistory], config: DisambiguationConfig
) -> list[PolicyNote]:
    """Recent-IPO and short-history notes."""
    edge = config.edge_cases
    notes: list[PolicyNote] = []
    for h in histories:
        months = h.months_since_first_filing
        recent = h.status == "recent_ipo" or (
            months is not None and months < edge.recent_ipo_months
        )
        years = h.years_of_history
        if recent:
            record = "no annual report yet" if h.has_annual_report is False else "a short record"
            span = (
                f"about {months:.0f} months of filings"
                if months is not None
                else "very little filed history"
            )
            notes.append(
                PolicyNote(
                    kind=PolicyKind.RECENT_IPO,
                    subject=h.name,
                    disclosure=(
                        f"{h.name} listed recently ({span}); it has "
                        f"{record}. "
                        "Registration statements (S-1, 424B4) are used in place of annual reports, "
                        "no multi-year trend is claimed, and the 3-year temporal-coverage metric "
                        "(CO-3) is exempt for this company, not failed."
                    ),
                    effects=PolicyEffects(
                        prefer_forms=edge.recent_ipo.prefer_forms,
                        exempt_metrics=edge.recent_ipo.exempt_metrics,
                        confidence_cap=config.confidence_caps.recent_ipo,
                        max_trend_years=max(years, 0.1) if years is not None else 0.5,
                    ),
                    forbidden=(f"state a multi-year growth trend for {h.name}",),
                )
            )
        elif years is not None and years < edge.min_history_years:
            notes.append(
                PolicyNote(
                    kind=PolicyKind.INSUFFICIENT_HISTORY,
                    subject=h.name,
                    disclosure=(
                        f"{h.name} has about {years:.1f} years of filed history, below the "
                        f"{edge.min_history_years:g} years the temporal-coverage metric (CO-3) "
                        "expects; trends are limited to the years available and CO-3 is exempt "
                        "for this company."
                    ),
                    effects=PolicyEffects(
                        exempt_metrics=edge.insufficient_history.exempt_metrics,
                        confidence_cap=config.confidence_caps.insufficient_history,
                        max_trend_years=years,
                    ),
                    forbidden=(f"state a trend longer than {years:.1f} years for {h.name}",),
                )
            )
    return notes


def _rapid_change_note(analysis: AnalysisResult, config: DisambiguationConfig) -> list[PolicyNote]:
    """A note when the analyzer flagged the request as fast-moving."""
    profile = analysis.profile
    if not profile.temporal_sensitivity or profile.as_of_date is None:
        return []
    cues = ", ".join(profile.temporal_signals)
    return [
        PolicyNote(
            kind=PolicyKind.RAPID_CHANGE,
            subject="the request",
            disclosure=(
                f"The subject is changing quickly ({cues}). Every figure and news item carries the "
                f"date it was true; the report is current as of {profile.as_of_date.isoformat()}, "
                "and the news and web searches are repeated just before it is finalised. Anything "
                "that changed in between is not reflected."
            ),
            effects=PolicyEffects(
                require_as_of=True,
                as_of_date=profile.as_of_date,
                recheck_tools=config.edge_cases.rapid_change.recheck_tools,
                confidence_cap=config.confidence_caps.rapid_change,
            ),
        )
    ]


def _gap_notes(gaps: Sequence[DataGap], config: DisambiguationConfig) -> list[PolicyNote]:
    """One note per incomplete tool result."""
    return [
        PolicyNote(
            kind=PolicyKind.INCOMPLETE_DATA,
            subject=f"{gap.tool}: {gap.subject}",
            disclosure=(
                f"{gap.tool} returned incomplete data for {gap.subject}: missing "
                f"{', '.join(gap.missing)} ({gap.reason}). These items are reported as "
                "unavailable, not estimated."
            ),
            effects=PolicyEffects(confidence_cap=config.confidence_caps.incomplete_data),
            forbidden=tuple(f"state a value for {m} of {gap.subject}" for m in gap.missing),
        )
        for gap in gaps
    ]


def apply_edge_policies(
    analysis: AnalysisResult,
    config: DisambiguationConfig,
    *,
    histories: Sequence[CompanyHistory] = (),
    gaps: Sequence[DataGap] = (),
) -> tuple[PolicyNote, ...]:
    """Recognise every edge case present and return one note each.

    Args:
        analysis: The query analysis (supplies unresolved companies and temporal sensitivity).
        config: Thresholds, caps and tool lists.
        histories: Filed history per company, from the profile tool (empty before it has run).
        gaps: Incomplete tool results (empty before any tool has run).
    """
    return (
        *_private_notes(analysis, config),
        *_history_notes(histories, config),
        *_rapid_change_note(analysis, config),
        *_gap_notes(gaps, config),
    )


def combined_confidence_cap(notes: Sequence[PolicyNote]) -> float | None:
    """Return the lowest confidence ceiling any note imposes, or None when none does."""
    caps = [n.effects.confidence_cap for n in notes if n.effects.confidence_cap is not None]
    return min(caps) if caps else None
