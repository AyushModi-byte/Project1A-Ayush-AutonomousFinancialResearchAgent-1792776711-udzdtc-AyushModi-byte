"""Report-building helpers for ``peer_comparison`` (T09): subject, provenance, disclosures.

Pure functions split from :mod:`tools.peer_comparison` so the tool file holds orchestration only.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

from ara.errors import AraError
from ara.models.enums import DocType
from ara.models.primitives import Provenance
from tools.fin_models import FinancialData, StatementType
from tools.peer_choose import Chosen
from tools.peer_matrix import Column, MetricPlan
from tools.peer_models import PeerComparisonArgs, SubjectInfo
from tools.profile_models import CompanyProfileData, Sourced

__all__ = ["dedupe", "disclosures_for", "selection_provenance", "subject_of"]

TOOL_NAME = "peer_comparison"


def subject_of(profile: CompanyProfileData) -> SubjectInfo:
    """The subject as the profile tool described it."""
    cap = profile.market_cap
    return SubjectInfo(
        ticker=profile.ticker,
        name=profile.name.value,
        cik=profile.cik.value,
        sic=profile.sic.value if profile.sic else None,
        market_cap=Sourced[float](value=cap.value, origin=cap.origin) if cap else None,
        sector=profile.sector.value if profile.sector else None,
        industry=profile.industry.value if profile.industry else None,
        fiscal_year_end=profile.fiscal_year_end.value.mmdd if profile.fiscal_year_end else None,
    )


def selection_provenance(chosen: Chosen, now: datetime) -> list[Provenance]:
    """Provenance for each selected peer's SIC and market cap."""
    items: list[Provenance] = []
    for cand in chosen.selection.candidates:
        if cand.status != "selected":
            continue
        for sourced, tier in ((cand.sic, 1), (cand.market_cap, 2)):
            if sourced is not None:
                o = sourced.origin
                items.append(
                    Provenance(
                        tool=TOOL_NAME,
                        doc_type=DocType.COMPANY_PROFILE,
                        tier=tier,
                        url=o.url,
                        retrieved_at=o.retrieved_at or now,
                        as_of=o.as_of,
                        snippet=f"{cand.ticker}: {o.note or o.source}"[:300],
                    )
                )
    return items


def dedupe(items: list[Provenance]) -> tuple[Provenance, ...]:
    """Drop provenance entries that repeat the same source, date and snippet."""
    seen: set[tuple[object, ...]] = set()
    out: list[Provenance] = []
    for p in items:
        key = (p.url, p.accession, p.as_of, p.snippet)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return tuple(out)


def disclosures_for(
    notes: tuple[str, ...],
    plan: MetricPlan,
    columns: list[Column],
    fetched: Mapping[str, Mapping[StatementType, FinancialData | AraError]],
    args: PeerComparisonArgs,
) -> list[str]:
    """Everything a reader must be told: source notes, skipped metrics, who FMP did not serve."""
    out = list(notes)
    out.extend(f"{s.metric} not computed: {s.reason}" for s in plan.skipped)
    for ticker, by_statement in fetched.items():
        for statement, data in by_statement.items():
            if not isinstance(data, FinancialData):
                continue
            used = {r.provider for r in data.providers if r.status != "error"}
            if used and "fmp" not in used:
                out.append(
                    f"{ticker} ({statement}): FMP did not serve this company; figures are from "
                    f"{', '.join(sorted(used))}"
                )
    if args.fiscal_year is not None:
        out.append(
            f"each company's FY{args.fiscal_year} was compared; other year ends are flagged "
            "in alignment"
        )
    return out
