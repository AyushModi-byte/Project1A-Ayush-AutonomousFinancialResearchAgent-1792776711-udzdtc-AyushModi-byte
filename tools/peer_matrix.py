"""Building the metric matrix from ``financial_data_api`` results (T09).

Also flags fiscal misalignment.

One company's column is assembled from one or more T04 results (one per statement type). Each
metric becomes a :class:`~tools.peer_models.MatrixCell` carrying the period it describes, the
provider and source field behind it, that provider's tier and the retrieval time - or ``None`` with
the reason, which is always one of: T04 failed for that company (and how), the provider returned no
such metric, or the company has no period for the requested fiscal year.

**Alignment is stated, not assumed.** Companies with different fiscal year ends report different
twelve months (Microsoft June, Apple September, NVIDIA January), so a matrix of "latest fiscal year"
compares different calendar spans. Each company's period end is reported with its distance in days
from the subject's, and a gap over ``alignment.tolerance_days`` makes the matrix ``misaligned``.
**No adjustment is applied**: calendarising needs quarterly data and arithmetic that belong to the
calculation engine (P14, TD-069); the flag is what keeps a reader from comparing them as like for
like.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from ara.errors import AraError
from tools.fin_metrics import RATIO_METRICS, metrics_for
from tools.fin_models import DataPoint, FinancialData, PeriodRecord, ProviderReport, StatementType
from tools.peer_config import PeerPolicy
from tools.peer_models import Alignment, CompanyPeriod, MatrixCell, MatrixRow, SkippedMetric
from tools.peer_rank import rank_cells

__all__ = [
    "Column",
    "MetricPlan",
    "build_alignment",
    "build_rows",
    "extract_column",
    "plan_metrics",
]

_STATEMENTS: tuple[StatementType, ...] = ("income", "balance", "cashflow")


@dataclass(frozen=True, slots=True)
class MetricPlan:
    """What to fetch from T04, what to show, what the engine derives, what is skipped.

    ``by_statement`` is the fetch list and includes inputs a derived metric needs even when the
    caller did not ask for them; ``display`` is only what was asked for; ``derived`` are the
    requested metrics the calculation engine computes (empty without an engine).
    """

    by_statement: dict[StatementType, tuple[str, ...]]
    display: tuple[str, ...]
    derived: tuple[str, ...]
    skipped: tuple[SkippedMetric, ...]


def plan_metrics(requested: Sequence[str], policy: PeerPolicy, *, engine: bool) -> MetricPlan:
    """Split the requested metrics by the T04 statement that supplies them.

    A derived metric (growth, segment margin) is the calculation engine's: with no engine it is
    skipped with the reason and the dependency named, never approximated here.
    """
    by_statement: dict[StatementType, list[str]] = {}
    skipped: list[SkippedMetric] = []
    display: list[str] = []
    derived: list[str] = []
    known = {m.name: m.statement for st in _STATEMENTS for m in metrics_for(st)}

    def fetch(name: str) -> bool:
        statement: StatementType | None = "ratios" if name in RATIO_METRICS else known.get(name)
        if statement is None:
            return False
        if name not in by_statement.setdefault(statement, []):
            by_statement[statement].append(name)
        return True

    for name in dict.fromkeys(requested):
        spec = policy.matrix.derived_metrics.get(name)
        if spec is not None:
            if not engine:
                skipped.append(
                    SkippedMetric(
                        metric=name,
                        reason="derived metric: needs the calculation engine (P14), which is not "
                        "available, so it is not computed here",
                        depends_on="calculation_engine",
                    )
                )
            else:
                derived.append(name)
                display.append(name)
                for needed in spec.inputs:
                    fetch(
                        needed
                    )  # segment inputs are not T04 metrics; the segment path supplies them
            continue
        if fetch(name):
            display.append(name)
        else:
            skipped.append(
                SkippedMetric(
                    metric=name,
                    reason=f"{name!r} is not a metric financial_data_api provides; see "
                    "docs/tools/financial_data_api.md for the canonical names",
                )
            )
    return MetricPlan(
        {k: tuple(v) for k, v in by_statement.items()},
        tuple(display),
        tuple(derived),
        tuple(skipped),
    )


# ================================================================================== a column
@dataclass(slots=True)
class Column:
    """One company's cells, keyed by metric, and the period they describe."""

    ticker: str
    cells: dict[str, MatrixCell] = field(default_factory=dict)
    prior: dict[str, MatrixCell] = field(default_factory=dict)
    period_end: date | None = None
    fiscal_label: str | None = None


def _pick_period(
    periods: Sequence[PeriodRecord], fiscal_year: int | None
) -> tuple[PeriodRecord | None, str | None]:
    """The period to compare and, if none matches, what the company does have.

    A requested fiscal year matches the annual label (``FY2025``) or, for quarterly data, its
    quarters (``FY2025Q1``...), of which the latest is taken.
    """
    ordered = sorted(periods, key=lambda p: p.period.end, reverse=True)
    if fiscal_year is None:
        return (ordered[0] if ordered else None), None
    prefix = f"FY{fiscal_year}"
    wanted = [
        p
        for p in ordered
        if p.period.fiscal_label == prefix or p.period.fiscal_label.startswith(prefix + "Q")
    ]
    if wanted:
        return wanted[0], None
    have = ", ".join(p.period.fiscal_label for p in ordered) or "none"
    return None, f"no period labelled {prefix} (has {have})"


def _cell(
    ticker: str, point: DataPoint, report: ProviderReport | None, period_end: date
) -> MatrixCell:
    quantity = point.quantity
    return MatrixCell(
        ticker=ticker,
        value=quantity.value,
        unit=quantity.unit,
        currency=quantity.currency,
        period_end=period_end,
        fiscal_label=point.fiscal_label,
        provider=point.provider,
        source_field=point.source_field,
        tier=report.tier if report else None,
        derived=point.derived,
        gaap=point.gaap,
        accession=point.accession,
        url=report.url if report else None,
        retrieved_at=report.retrieved_at if report else None,
    )


def extract_column(
    ticker: str,
    results: Mapping[StatementType, FinancialData | AraError],
    plan: MetricPlan,
    *,
    fiscal_year: int | None,
) -> Column:
    """Build one company's column from its T04 results (or the errors that replaced them)."""
    column = Column(ticker)
    for statement, metrics in plan.by_statement.items():
        outcome = results.get(statement)
        if isinstance(outcome, AraError) or outcome is None:
            why = (
                f"financial_data_api failed for {ticker} ({type(outcome).__name__}: "
                f"{outcome.message[:140]})"
                if isinstance(outcome, AraError)
                else f"no {statement} data was requested for {ticker}"
            )
            column.cells.update({m: MatrixCell(ticker=ticker, reason=why) for m in metrics})
            continue
        period, problem = _pick_period(outcome.periods, fiscal_year)
        if period is None:
            why = problem or f"{ticker} has no reporting period in the {statement} data"
            column.cells.update({m: MatrixCell(ticker=ticker, reason=why) for m in metrics})
            continue
        end = period.period.end
        reports = {r.provider: r for r in outcome.providers}
        order = {r.provider: i for i, r in enumerate(outcome.providers)}
        earlier = [p for p in outcome.periods if p.period.end < end]
        before = max(earlier, key=lambda p: p.period.end).period.end if earlier else None
        for metric in metrics:
            for target, store in ((end, column.cells), (before, column.prior)):
                points = [
                    p for p in outcome.datapoints if p.metric == metric and p.period_end == target
                ]
                if target is None or not points:
                    if store is column.cells:
                        store[metric] = MatrixCell(
                            ticker=ticker,
                            reason=f"the provider returned no {metric} for "
                            f"{period.period.fiscal_label}",
                        )
                    continue
                best = min(points, key=lambda p: order.get(p.provider, 99))
                store[metric] = _cell(ticker, best, reports.get(best.provider), target)
        if column.period_end is None:
            column.period_end, column.fiscal_label = end, period.period.fiscal_label
    return column


# ==================================================================================== rows
def build_rows(
    columns: Sequence[Column],
    metrics: Sequence[str],
    policy: PeerPolicy,
    subject: str,
) -> tuple[MatrixRow, ...]:
    """One ranked row per metric, cells in column order."""
    rows: list[MatrixRow] = []
    for metric in metrics:
        cells = tuple(
            c.cells.get(metric)
            or MatrixCell(ticker=c.ticker, reason="not requested for this company")
            for c in columns
        )
        ascending = metric in policy.matrix.ascending_metrics
        ranks, stats = rank_cells(cells, ascending=ascending, subject=subject)
        unit = next((c.unit for c in cells if c.unit is not None), None)
        notes: list[str] = []
        if any(c.derived for c in cells if c.value is not None):
            notes.append(
                "includes values ARA-1 derived from reported lines (source_field names the formula)"
            )
        rows.append(
            MatrixRow(
                metric=metric,
                unit=unit,
                rank_basis="ascending" if ascending else "descending",
                cells=cells,
                ranks=ranks,
                stats=stats,
                notes=tuple(notes),
            )
        )
    return tuple(rows)


# ================================================================================= alignment
def build_alignment(
    columns: Sequence[Column],
    fiscal_year_ends: Mapping[str, str | None],
    subject: str,
    tolerance_days: int,
) -> Alignment:
    """Per-company distance from the subject's period end, and the matrix's overall verdict."""
    base = next((c.period_end for c in columns if c.ticker == subject), None)
    companies: list[CompanyPeriod] = []
    for c in columns:
        gap = abs((c.period_end - base).days) if base and c.period_end else None
        companies.append(
            CompanyPeriod(
                ticker=c.ticker,
                period_end=c.period_end,
                fiscal_label=c.fiscal_label,
                fiscal_year_end=fiscal_year_ends.get(c.ticker),
                gap_days_vs_subject=gap,
                aligned=None if gap is None else gap <= tolerance_days,
            )
        )
    known = [c for c in companies if c.aligned is not None]
    status: Literal["aligned", "misaligned", "unknown"]
    if base is None or len(known) < 2:
        status = "unknown"
    else:
        status = "aligned" if all(c.aligned for c in known) else "misaligned"
    return Alignment(
        status=status,
        tolerance_days=tolerance_days,
        companies=tuple(companies),
        note=_note(companies, status, subject, tolerance_days),
    )


def _note(companies: Sequence[CompanyPeriod], status: str, subject: str, tolerance: int) -> str:
    if status == "unknown":
        return "At least one company has no known period end, so alignment cannot be judged."
    if status == "aligned":
        return f"All period ends are within {tolerance} days of {subject}'s."
    off = [
        f"{c.ticker} {c.fiscal_label} ends {c.period_end} "
        f"({c.gap_days_vs_subject} days from {subject})"
        for c in companies
        if c.aligned is False
    ]
    return (
        f"Fiscal periods are misaligned (tolerance {tolerance} days): "
        + "; ".join(off)
        + ". These columns describe different twelve-month spans, so differences may reflect "
        "timing rather than performance. No calendarisation is applied (needs the calculation "
        "engine, P14)."
    )[:800]
