"""Descriptive statistics and ranking over labelled entries (T12; PRD §42).

Inputs are labelled entries (``{"AAPL": ..., "MSFT": ...}``), each with its own evidence id. The
percentile uses linear interpolation between closest ranks (NumPy's default and Excel's
``PERCENTILE.INC``), the standard deviation is the *sample* deviation (n - 1), and ranks use
competition ranking (1, 2, 2, 4), so a tie is visible rather than broken arbitrarily.
"""

from __future__ import annotations

from decimal import Decimal

from ara.errors import CalcError
from ara.models.enums import Unit
from tools.calc_support import Calc, Outcome, fmt

__all__ = [
    "peer_rank",
    "stat_max",
    "stat_mean",
    "stat_median",
    "stat_min",
    "stat_percentile",
    "stat_stdev",
]

_HUNDRED = Decimal(100)


def _values(c: Calc) -> list[Decimal]:
    return sorted(c.values.values())


def _unit(c: Calc) -> Unit:
    """Statistics keep the unit of their inputs; the engine passes it in through ``c``."""
    return c.result_unit


def _count(c: Calc, minimum: int, name: str) -> list[Decimal]:
    values = _values(c)
    if len(values) < minimum:
        raise CalcError(f"{name} needs at least {minimum} values; got {len(values)}")
    c.step("count", f"n = {len(values)}", Decimal(len(values)))
    return values


def _mean_of(values: list[Decimal]) -> Decimal:
    return sum(values, Decimal(0)) / Decimal(len(values))


def stat_mean(c: Calc, formula_id: str) -> Outcome:
    """Arithmetic mean."""
    values = _count(c, 1, "mean")
    total = c.step(
        "sum",
        " + ".join(fmt(v) for v in values[:8]) + (" + ..." if len(values) > 8 else ""),
        sum(values, Decimal(0)),
    )
    result = c.step("mean", f"{fmt(total)} / {len(values)}", _mean_of(values))
    return Outcome(result, _unit(c), formula_id)


def stat_median(c: Calc, formula_id: str) -> Outcome:
    """Median: the middle value, or the mean of the two middle values."""
    values = _count(c, 1, "median")
    mid = len(values) // 2
    if len(values) % 2:
        result = c.step("median", f"sorted[{mid}]", values[mid])
    else:
        result = c.step(
            "median",
            f"(sorted[{mid - 1}] + sorted[{mid}]) / 2",
            (values[mid - 1] + values[mid]) / 2,
        )
    return Outcome(result, _unit(c), formula_id)


def stat_stdev(c: Calc, formula_id: str) -> Outcome:
    """Sample standard deviation (n - 1 in the denominator)."""
    values = _count(c, 2, "sample standard deviation")
    mean = c.step("mean", f"sum / {len(values)}", _mean_of(values))
    squares = sum(((v - mean) ** 2 for v in values), Decimal(0))
    variance = c.step(
        "sample variance",
        f"sum((x - mean) ** 2) / (n - 1) = {fmt(squares)} / {len(values) - 1}",
        squares / Decimal(len(values) - 1),
    )
    result = c.step("standard deviation", f"sqrt({fmt(variance)})", variance.sqrt())
    return Outcome(result, _unit(c), formula_id)


def stat_percentile(c: Calc, formula_id: str) -> Outcome:
    """Percentile with linear interpolation between closest ranks."""
    q = c.decimal_param("percentile")
    values = _count(c, 1, "percentile")
    position = c.step(
        "rank position", f"{fmt(q)} / 100 x (n - 1)", q / _HUNDRED * Decimal(len(values) - 1)
    )
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    fraction = position - lower
    result = c.step(
        "percentile",
        f"sorted[{lower}] + {fmt(fraction)} x (sorted[{upper}] - sorted[{lower}])",
        values[lower] + fraction * (values[upper] - values[lower]),
    )
    return Outcome(result, _unit(c), formula_id)


def stat_min(c: Calc, formula_id: str) -> Outcome:
    """Smallest value."""
    values = _count(c, 1, "minimum")
    return Outcome(c.step("minimum", "min(values)", values[0]), _unit(c), formula_id)


def stat_max(c: Calc, formula_id: str) -> Outcome:
    """Largest value."""
    values = _count(c, 1, "maximum")
    return Outcome(c.step("maximum", "max(values)", values[-1]), _unit(c), formula_id)


def peer_rank(c: Calc, formula_id: str) -> Outcome:
    """Competition rank (1, 2, 2, 4) of one labelled entry among all of them."""
    target = c.param("target")
    if not isinstance(target, str) or target not in c.values:
        raise CalcError(f"target {target!r} is not one of the ranked entries: {sorted(c.values)}")
    if len(c.values) < 2:
        raise CalcError("ranking needs at least two entries")
    descending = c.params.order == "descending"
    ordered = sorted(c.values.items(), key=lambda kv: kv[1], reverse=descending)
    ranks: dict[str, int] = {}
    for label, value in ordered:
        ranks[label] = 1 + sum(
            1 for _, other in ordered if (other > value if descending else other < value)
        )
    for label, rank in sorted(ranks.items(), key=lambda kv: (kv[1], kv[0])):
        c.step(
            f"rank of {label}",
            f"{'largest' if descending else 'smallest'} first; value {fmt(c.values[label])}",
            Decimal(rank),
        )
    ties = sum(1 for r in ranks.values() if r == ranks[target]) - 1
    if ties:
        c.warn(f"{ties} other entr{'y' if ties == 1 else 'ies'} tie with {target} for this rank")
    return Outcome(Decimal(ranks[target]), Unit.COUNT, formula_id)
