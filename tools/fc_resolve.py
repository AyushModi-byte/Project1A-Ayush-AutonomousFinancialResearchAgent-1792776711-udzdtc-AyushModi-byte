"""Finding the evidence a claim is checked against (T11).

Numeric claims are resolved against figures, never prose: the run's evidence store first (free, and
already cited), then ``financial_data_api`` (T04), which owns the SEC XBRL path and the structured
providers. Qualitative claims are resolved against passages from the evidence store and
``web_search`` (T02). A source that fails is *disclosed* in the notes, never dropped silently - a
single-source verdict caused by an outage must say so.

This module only gathers. It never decides: the comparison and the independence rule live in
:mod:`tools.fc_compare`, so what counts as evidence is separate from what the evidence proves.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

from pydantic import BaseModel

from ara.errors import AraError
from ara.models.evidence import Evidence, ToolResult
from ara.models.primitives import Provenance
from tools.fc_compare import Candidate
from tools.fc_config import FactCheckConfig, OriginMap, ResolvedOrigin
from tools.fc_parse import NumericClaim, QualitativeClaim
from tools.fin_models import MAX_YEARS, DataPoint, FinancialData, FinancialDataArgs
from tools.search_models import WebSearchArgs, WebSearchData

__all__ = [
    "EvidenceStoreAPI",
    "Gathered",
    "Passage",
    "Runner",
    "gather_numeric",
    "gather_passages",
    "providers_for",
]

T04_PROVIDERS = frozenset({"sec_xbrl", "fmp", "yahoo", "alphavantage"})


class Runner(Protocol):
    """A tool the fact checker calls through: ``financial_data_api`` or ``web_search``."""

    async def run(self, args: BaseModel) -> ToolResult:
        """Run the tool."""
        ...


class EvidenceStoreAPI(Protocol):
    """The run's evidence store, as the fact checker reads it (read-only)."""

    async def numeric(self, *, ticker: str, metric: str) -> Sequence[Evidence]:
        """Return numeric evidence for a company's metric, any period."""
        ...

    async def passages(self, *, ticker: str | None, query: str) -> Sequence[Evidence]:
        """Return textual evidence relevant to ``query``."""
        ...


@dataclass(frozen=True, slots=True)
class Passage:
    """A piece of text a qualitative claim is judged against."""

    text: str
    origin: ResolvedOrigin
    source: str
    url: str | None = None
    evidence_id: str | None = None
    retrieved_at: datetime | None = None


@dataclass(slots=True)
class Gathered:
    """Candidates found, with the periods other than the claimed one kept for period-slip checks."""

    targets: list[Candidate] = field(default_factory=list)
    others: dict[str, list[Candidate]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def providers_for(
    sources: Sequence[str] | None, origins: OriginMap, cfg: FactCheckConfig
) -> tuple[list[str], set[str] | None, list[str]]:
    """Resolve the caller's ``sources`` to (T04 providers, allowed origin ids, unresolved names).

    ``allowed`` is ``None`` when the caller named none, meaning every origin may be used.
    """
    if not sources:
        return list(cfg.default_providers), None, []
    allowed: set[str] = set()
    unresolved: list[str] = []
    for name in sources:
        origin = origins.by_name(name)
        if origin is None:
            unresolved.append(name)
        else:
            allowed.add(origin.id)
    providers = [
        p for oid in sorted(allowed) for p in origins.providers_of(oid) if p in T04_PROVIDERS
    ]
    return providers, allowed, unresolved


def _years_back(claim: NumericClaim, today: date) -> int:
    return max(1, min(MAX_YEARS, today.year - claim.fiscal_year + 2))


def _candidate(
    dp: DataPoint, origin: ResolvedOrigin, retrieved: datetime, url: str | None
) -> Candidate:
    q = dp.quantity
    return Candidate(
        origin=origin,
        source=dp.provider,
        value=q.base_value,
        unit=q.unit,
        currency=q.currency,
        period_label=dp.fiscal_label,
        period_end=dp.period_end,
        url=url,
        accession=dp.accession,
        retrieved_at=retrieved,
    )


def _file(gathered: Gathered, cand: Candidate, label: str) -> None:
    if cand.period_label == label:
        gathered.targets.append(cand)
    else:
        gathered.others.setdefault(cand.origin.id, []).append(cand)


def _from_financial(
    data: FinancialData, claim: NumericClaim, origins: OriginMap, out: Gathered
) -> None:
    for report in data.providers:
        origin = origins.for_provider(report.provider)
        name = origin.label if origin else report.provider
        if report.status == "error":
            out.notes.append(f"{name} could not be consulted: {report.error or report.error_class}")
        elif report.limited_by:
            out.notes.append(f"{name}: {report.limited_by}")
    urls = {r.provider: r.url for r in data.providers}
    seen: set[str] = set()
    for dp in data.datapoints:
        origin = origins.for_provider(dp.provider)
        if dp.metric != claim.metric.name or origin is None:
            continue
        _file(
            out,
            _candidate(dp, origin, data.retrieved_at, urls.get(dp.provider)),
            claim.period_label,
        )
        if dp.fiscal_label == claim.period_label:
            seen.add(dp.provider)
    for report in data.providers:
        if report.status != "error" and report.provider not in seen:
            out.notes.append(
                f"{report.label} had no {claim.metric.name} figure for {claim.period_label}"
            )


def _store_origin(src: Provenance, origins: OriginMap) -> ResolvedOrigin:
    """The origin of a stored record: its URL's host, else SEC for an accession, else its tool."""
    if src.url and (by_url := origins.for_url(src.url, tier=src.tier)):
        return by_url
    if src.accession and (sec := origins.by_name("sec_edgar")):
        return sec
    return ResolvedOrigin(
        id=f"tool:{src.tool}", label=src.tool, kind="publisher", tier=src.tier, listed=False
    )


def _from_store(
    records: Sequence[Evidence], claim: NumericClaim, origins: OriginMap, out: Gathered
) -> None:
    skipped = 0
    for rec in records:
        if rec.quantity is None or rec.period is None:
            continue
        if (rec.entity_id or "").upper() != claim.ticker or rec.metric != claim.metric.name:
            skipped += 1
            continue
        src = rec.source
        origin = _store_origin(src, origins)
        q = rec.quantity
        _file(
            out,
            Candidate(
                origin, f"evidence_store:{src.tool}", q.base_value, q.unit, q.currency,
                rec.period.fiscal_label, rec.period.end, rec.evidence_id, src.url,
                src.accession, src.retrieved_at,
            ),
            claim.period_label,
        )  # fmt: skip
    if skipped:
        out.notes.append(
            f"{skipped} evidence-store record(s) for another company or metric ignored"
        )


async def gather_numeric(
    claim: NumericClaim,
    *,
    financial: Runner,
    store: EvidenceStoreAPI | None,
    origins: OriginMap,
    providers: Sequence[str],
    allowed: set[str] | None,
    today: date,
) -> Gathered:
    """Collect every origin's figure for the claimed metric, as targets and other-period figures."""
    out = Gathered()
    if store is not None:
        try:
            _from_store(
                await store.numeric(ticker=claim.ticker, metric=claim.metric.name),
                claim,
                origins,
                out,
            )
        except AraError as exc:
            out.notes.append(f"the evidence store could not be read: {exc.message}")
    if providers:
        args = FinancialDataArgs(
            ticker=claim.ticker,
            statement_type=claim.metric.statement,
            period="quarterly" if claim.quarter else "annual",
            years=_years_back(claim, today),
            providers=list(providers),  # type: ignore[arg-type]
            metrics=[claim.metric.name],
            reconcile=False,
        )
        try:
            result = await financial.run(args)
            _from_financial(FinancialData.model_validate(result.data), claim, origins, out)
        except AraError as exc:
            out.notes.append(f"financial_data_api failed ({type(exc).__name__}): {exc.message}")
    if allowed is not None:
        out.targets = [c for c in out.targets if c.origin.id in allowed]
    return out


async def gather_passages(
    claim: str,
    parsed: QualitativeClaim,
    *,
    search: Runner | None,
    store: EvidenceStoreAPI | None,
    origins: OriginMap,
    allowed: set[str] | None,
    cfg: FactCheckConfig,
) -> tuple[list[Passage], list[str]]:
    """Collect passages for a qualitative claim from the evidence store and the web."""
    passages: list[Passage] = []
    notes: list[str] = []
    if store is not None:
        try:
            for rec in await store.passages(ticker=parsed.ticker, query=claim):
                src = rec.source
                origin = origins.for_url(src.url, tier=src.tier) if src.url else None
                if rec.text and origin:
                    passages.append(
                        Passage(rec.text, origin, f"evidence_store:{src.tool}", src.url,
                                rec.evidence_id, src.retrieved_at)
                    )  # fmt: skip
        except AraError as exc:
            notes.append(f"the evidence store could not be read: {exc.message}")
    if search is not None:
        who = parsed.company or parsed.ticker or ""
        try:
            args = WebSearchArgs(
                query=f"{who} {claim}"[:400], num_results=cfg.qualitative.search_results
            )
            data = WebSearchData.model_validate((await search.run(args)).data)
        except AraError as exc:
            notes.append(f"web_search failed ({type(exc).__name__}): {exc.message}")
        else:
            for hit in data.results:
                origin = origins.for_url(hit.canonical_url, tier=hit.tier)
                if origin:
                    passages.append(
                        Passage(f"{hit.title}. {hit.snippet}", origin, f"web_search:{hit.provider}",
                                hit.canonical_url, None, hit.retrieved_at)
                    )  # fmt: skip
    if allowed is not None:
        passages = [p for p in passages if p.origin.id in allowed]
    passages.sort(key=lambda p: p.origin.tier)
    return passages[: cfg.qualitative.max_passages], notes
