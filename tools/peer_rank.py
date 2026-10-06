"""Ranking a metric across companies (T09): competition ranking, explicit ties, honest exclusions.

Pure functions over :class:`~tools.peer_models.MatrixCell`. The rules are the ones a reader would
check by hand:

* **Standard competition ranking** ("1, 2, 2, 4"): a company's rank is one more than the number of
  companies strictly better than it, so a tie shares a rank and the next rank is skipped. Ties are
  *exact* equality of the Decimal values (these are reported figures or ratios computed from them,
  not measurements with noise), and each tied company lists the others in ``tied_with``.
* **Direction is published.** Descending (1 = highest) unless the metric is one where a lower value
  is the better position; the row says which.
* **Only comparable cells are ranked.** A cell with no value is not ranked and says why. A currency
  amount reported in another currency than the reference is not ranked either - converting needs an
  exchange rate on a stated date, which this tool does not invent - and says so.
* **Statistics are descriptive** (minimum, median, maximum of the ranked values). Ratios *between*
  values - the subject versus the median, growth - are derived metrics and belong to the calculation
  engine (P14).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from decimal import Decimal

from ara.models.enums import Unit
from tools.peer_models import MatrixCell, RankEntry, RowStats

__all__ = ["rank_cells", "reference_currency"]


def reference_currency(cells: Sequence[MatrixCell], subject: str) -> str | None:
    """The currency ranked cells must share: the subject's, else the most common among cells."""
    valued = [c for c in cells if c.value is not None and c.currency]
    for cell in valued:
        if cell.ticker == subject:
            return cell.currency
    counts = Counter(c.currency for c in valued)
    return counts.most_common(1)[0][0] if counts else None


def _median(values: list[Decimal]) -> Decimal:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def rank_cells(
    cells: Sequence[MatrixCell], *, ascending: bool, subject: str
) -> tuple[tuple[RankEntry, ...], RowStats]:
    """Rank the cells of one metric.

    Returns:
        One :class:`RankEntry` per cell, in the cells' order, and the descriptive statistics of the
        values that were ranked.
    """
    currency = reference_currency(cells, subject)
    ranked: list[MatrixCell] = []
    excluded: dict[str, str] = {}
    for cell in cells:
        if cell.value is None:
            excluded[cell.ticker] = cell.reason or "no value"
        elif cell.unit is Unit.CURRENCY and cell.currency != currency:
            excluded[cell.ticker] = (
                f"reported in {cell.currency or 'an unstated currency'}; the ranked cells are in "
                f"{currency}, and no exchange-rate conversion is applied"
            )
        else:
            ranked.append(cell)

    values = [c.value for c in ranked if c.value is not None]
    entries: list[RankEntry] = []
    for cell in cells:
        if cell.ticker in excluded:
            entries.append(RankEntry(ticker=cell.ticker, reason=excluded[cell.ticker]))
            continue
        mine = cell.value
        assert mine is not None  # noqa: S101 - narrowed above: ranked cells all have a value
        better = sum(1 for v in values if (v < mine if ascending else v > mine))
        tied = tuple(c.ticker for c in ranked if c.value == mine and c.ticker != cell.ticker)
        entries.append(RankEntry(ticker=cell.ticker, rank=better + 1, tied_with=tied))
    stats = (
        RowStats(
            n_ranked=len(values), minimum=min(values), median=_median(values), maximum=max(values)
        )
        if values
        else RowStats(n_ranked=0)
    )
    return tuple(entries), stats
