"""Segment-level comparison for ``peer_comparison`` (T09; Challenge 4: AWS / Azure / Google Cloud).

For each member of a segment group (``config/peer_segments.yaml``) the latest 10-K's segment note
is fetched through ``sec_filing_search`` (T01: its section finder, SEC pacing and cache are
reused, not re-implemented), the member's segment is read by :mod:`tools.peer_segment_parse`, and
its revenue and operating income become matrix cells with the filing's accession and URL.

**Comparability is carried on every cell, not buried in a footnote.** A ``proxy`` member (Microsoft:
Azure is not a segment, "Intelligent Cloud" is the nearest one and contains other businesses) has
``comparability="proxy"`` and a ``reason`` on its cell saying so, and the result's
``like_for_like`` is False whenever any member is a proxy. The caveats are the configured ones,
rendered per member and for the group; nothing about comparability is inferred.

A member whose note cannot be fetched or parsed is ``unavailable`` with the reason - the others
are still compared - and market share is a disclosed absence, never an estimate.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol

from pydantic import BaseModel

from ara.errors import AraError, DataQualityError
from ara.models.enums import DocType, Unit
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from tools.peer_config import SegmentGroup, SegmentMember
from tools.peer_matrix import Column
from tools.peer_models import MatrixCell, SegmentComparison, SegmentMemberInfo
from tools.peer_segment_parse import SegmentFigures, parse_segment
from tools.profile_models import Origin
from tools.sec_models import FilingInfo, SecFilingArgs, SecFilingData

__all__ = ["FilingRunner", "SegmentRun", "run_segments"]

REVENUE = "SegmentRevenue"
OPERATING_INCOME = "SegmentOperatingIncome"
_SEGMENT_NOTE_CHARS = 120_000
_Outcome = tuple[SegmentMemberInfo, Column, list[Provenance], str | None]


class FilingRunner(Protocol):
    """The slice of ``sec_filing_search`` this module uses."""

    async def run(self, args: BaseModel) -> ToolResult:
        """Run a ``sec_filing_search`` call."""
        ...


@dataclass(slots=True)
class SegmentRun:
    """Everything a segment comparison produced."""

    comparison: SegmentComparison
    columns: list[Column]
    provenance: list[Provenance] = field(default_factory=list)
    fiscal_year_ends: dict[str, str | None] = field(default_factory=dict)
    disclosures: list[str] = field(default_factory=list)


async def run_segments(
    group_name: str, group: SegmentGroup, filings: FilingRunner, now: datetime
) -> SegmentRun:
    """Fetch and read every member's segment, concurrently."""
    outcomes = await asyncio.gather(*(_member(m, filings, now) for m in group.members))
    members = tuple(o[0] for o in outcomes)
    run = SegmentRun(
        comparison=SegmentComparison(
            group=group_name,
            title=group.title,
            like_for_like=all(
                m.comparability == "reported_segment" and m.status == "ok" for m in members
            ),
            members=members,
            caveats=_caveats(group, members),
        ),
        columns=[o[1] for o in outcomes],
    )
    for info, column, provenance, year_end in outcomes:
        run.provenance.extend(provenance)
        run.fiscal_year_ends[column.ticker] = year_end
        if info.status == "unavailable":
            run.disclosures.append(
                f"{info.ticker} ({info.segment}) could not be read: {info.detail}"
            )
    if not run.comparison.like_for_like:
        run.disclosures.append(
            "this is not a like-for-like comparison: at least one member is a proxy segment or "
            "unavailable, and even reported segments follow each company's own definitions"
        )
    return run


def _caveats(group: SegmentGroup, members: tuple[SegmentMemberInfo, ...]) -> tuple[str, ...]:
    lines = [f"Group: {c}" for c in group.common_caveats]
    for m in members:
        kind = (
            "PROXY - not the business itself" if m.comparability == "proxy" else "reported segment"
        )
        lines.append(f"{m.ticker} ({m.segment}; {kind}):")
        lines.extend(f"  - {c}" for c in m.caveats)
    return tuple(lines)


async def _member(member: SegmentMember, filings: FilingRunner, now: datetime) -> _Outcome:
    base: dict[str, Any] = {
        "ticker": member.ticker,
        "segment": member.segment,
        "comparability": member.comparability,
        "caveats": member.caveats,
    }
    column = Column(member.ticker)
    try:
        result = await filings.run(
            SecFilingArgs(
                ticker=member.ticker,
                filing_type="10-K",
                section="segment_note",
                max_chars=_SEGMENT_NOTE_CHARS,
            )
        )
        data = SecFilingData.model_validate(result.data)
        figures = parse_segment(_note_text(data), member)
    except AraError as exc:
        return _unavailable(base, column, f"{type(exc).__name__}: {exc.message[:300]}")
    filing = data.filing
    if filing.period_of_report is None or filing.url is None:
        return _unavailable(base, column, "the filing gives no period-of-report date or URL")
    year = figures.latest_year
    labels = {
        REVENUE: member.revenue_label or member.revenue_heading or "",
        OPERATING_INCOME: member.operating_income_label or member.operating_income_heading or "",
    }
    for metric, values in (
        (REVENUE, figures.revenue),
        (OPERATING_INCOME, figures.operating_income),
    ):
        args = (member, metric, filing, figures, labels[metric])
        column.cells[metric] = _cell(*args, value=values.get(year), year=year, latest=True)
        column.prior[metric] = _cell(*args, value=values.get(year - 1), year=year - 1, latest=False)
    column.period_end, column.fiscal_label = filing.period_of_report, f"FY{year}"
    info = SegmentMemberInfo(
        **base,
        company=data.company.name,
        accession=filing.accession,
        url=filing.url,
        fiscal_year=year,
        period_end=filing.period_of_report,
        scale_note=f"in {figures.scale_label}; converted to base units",
        revenue_prior=figures.revenue.get(year - 1),
        operating_income_prior=figures.operating_income.get(year - 1),
        origin=Origin(
            source="sec_10k",
            as_of=filing.period_of_report,
            url=filing.url,
            accession=filing.accession,
            retrieved_at=now,
            note=f"{member.segment}: segment note table, in {figures.scale_label}",
        ),
    )
    provenance = Provenance(
        tool="peer_comparison",
        doc_type=DocType.FILING_10K,
        tier=1,
        url=filing.url,
        accession=filing.accession,
        retrieved_at=now,
        as_of=filing.period_of_report,
        snippet=f"{member.segment} segment, in {figures.scale_label}: "
        f"revenue {figures.revenue.get(year)}"[:300],
    )
    return info, column, [provenance], data.company.fiscal_year_end


def _note_text(data: SecFilingData) -> str:
    if data.section is None:
        raise DataQualityError(
            "; ".join(data.notes) or "no segment note was found in the latest 10-K"
        )
    return "\n".join(chunk.text for chunk in data.section.chunks)


def _unavailable(base: dict[str, Any], column: Column, detail: str) -> _Outcome:
    reason = f"segment figures unavailable: {detail}"[:400]
    ticker = str(base["ticker"])
    column.cells = {
        m: MatrixCell(ticker=ticker, reason=reason) for m in (REVENUE, OPERATING_INCOME)
    }
    return SegmentMemberInfo(**base, status="unavailable", detail=detail[:400]), column, [], None


def _one_year_earlier(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return day.replace(year=day.year - 1, day=28)


def _cell(
    member: SegmentMember,
    metric: str,
    filing: FilingInfo,
    figures: SegmentFigures,
    label: str,
    *,
    value: Decimal | None,
    year: int,
    latest: bool,
) -> MatrixCell:
    if value is None or filing.period_of_report is None:
        return MatrixCell(
            ticker=member.ticker,
            reason=f"{member.segment} {metric} for FY{year} is not in the segment table",
            comparability=member.comparability,
        )
    notes = []
    if member.comparability == "proxy":
        notes.append(f"proxy: {member.caveats[0]}")
    if not latest:
        notes.append(
            "period end estimated as one year before the latest; the table gives years, not dates"
        )
    return MatrixCell(
        ticker=member.ticker,
        value=value,
        unit=Unit.CURRENCY,
        currency="USD" if figures.in_dollars else None,
        period_end=filing.period_of_report
        if latest
        else _one_year_earlier(filing.period_of_report),
        fiscal_label=f"FY{year}",
        provider="sec_filing_search",
        source_field=f"10-K segment note: {member.segment} / {label}",
        tier=1,
        accession=filing.accession,
        url=filing.url,
        reason="; ".join(notes) or None,
        comparability=member.comparability,
    )
