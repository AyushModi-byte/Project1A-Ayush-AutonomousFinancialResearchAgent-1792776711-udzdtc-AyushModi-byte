"""Unit, scale and fiscal-period normalisation for T04 (PRD §32, §36; source A4.2 "unit confusion").

Two families of error make financial data quietly wrong, and both are handled here, away from any
provider so that every provider is held to the same rules.

**Units and scale.** A figure is "331.84B" on one screen, ``331839000000`` in an API, and "331,839"
under a table headed "(in millions)". Parsing any of them yields a :class:`~decimal.Decimal` in base
units plus the scale the source *displayed* (:func:`parse_scaled_number`,
:func:`detect_statement_scale`). Nothing ever scales by ``float``.

**Fiscal periods.** "FY2025" is not a date range: Microsoft's ends 30 June, Apple's on the last
Saturday of September, NVIDIA's on the last Sunday of January. Providers also disagree about the
*same* period's end — Yahoo snaps Apple's 27 Sep to 30 Sep and NVIDIA's 25 Jan to 31 Jan. So periods
are joined across providers by end date within a tolerance (:class:`PeriodResolver`), the canonical
end is taken from the most trusted provider, and the fiscal convention is inferred from *exact*
dates only (Yahoo's month-end snapping would make every filer look like it ends on a month
boundary).

``synthesis/temporal.py`` (P27) will own the full fiscal calendar; this module does only what T04
needs to label what it returns, and says when it is guessing (``label_source``,
``start_estimated``).
"""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Final

from ara.models.enums import FiscalConvention, Scale
from ara.models.primitives import Period
from tools.fin_models import PeriodKind, PeriodRecord, ProviderName

__all__ = [
    "PERIOD_TOLERANCE_DAYS",
    "PeriodResolver",
    "derive_label",
    "detect_statement_scale",
    "display_consistent",
    "estimate_start",
    "infer_convention",
    "parse_scaled_number",
    "to_decimal",
]

#: Providers may state the same period end up to this many days apart (Yahoo vs FMP: 3 to 6 days
#: for 52/53-week filers). Quarters are ~91 days apart, so a week cannot merge two different ones.
PERIOD_TOLERANCE_DAYS: Final[int] = 7

_SUFFIX_SCALE: Final[dict[str, tuple[int, Scale | None]]] = {
    "K": (10**3, Scale.THOUSANDS),
    "M": (10**6, Scale.MILLIONS),
    "B": (10**9, Scale.BILLIONS),
    "T": (10**12, None),  # no Scale member above billions; the base value is still exact
}
_SCALED_NUMBER = re.compile(
    r"^\(?\s*(?P<sign>[-+])?\s*\$?\s*(?P<number>\d[\d,]*\.?\d*|\.\d+)\s*(?P<suffix>[KMBT])?\s*\)?$",
    re.I,
)
_STATEMENT_SCALE = re.compile(
    r"\(?\s*(?:u\.?s\.?\s+)?(?:dollars?\s+|\$\s*)?in\s+(?P<scale>thousands|millions|billions)\b",
    re.I,
)
_SCALE_WORD: Final[dict[str, Scale]] = {
    "thousands": Scale.THOUSANDS,
    "millions": Scale.MILLIONS,
    "billions": Scale.BILLIONS,
}
_MISSING: Final[frozenset[str]] = frozenset({"", "none", "null", "nan", "-", "n/a", "na"})


def to_decimal(raw: object) -> Decimal | None:
    """Convert a provider's numeric value to :class:`~decimal.Decimal`, or None when absent.

    Handles the real spellings of "no value": ``None``, Alpha Vantage's string ``"None"``, an empty
    string, ``"-"``. A float is converted through ``str`` so ``0.1`` stays ``0.1`` rather than
    becoming binary noise. A bool is refused: ``True`` is not a revenue of 1.

    Raises:
        ValueError: If ``raw`` is present but not a number, so a malformed payload is reported
            instead of being read as zero.
    """
    if raw is None or isinstance(raw, bool):
        if isinstance(raw, bool):
            raise ValueError(f"boolean {raw!r} is not a numeric value")
        return None
    if isinstance(raw, str) and raw.strip().lower() in _MISSING:
        return None
    try:
        value = Decimal(str(raw).strip())
    except InvalidOperation as exc:
        raise ValueError(f"{raw!r} is not a number") from exc
    if not value.is_finite():
        return None
    return value


def parse_scaled_number(text: str) -> tuple[Decimal, Scale | None]:
    """Parse a displayed figure such as ``"331.84B"``, ``"(1,234.5)"`` or ``"-72.4M"``.

    Returns:
        ``(value in base units, the scale the text displayed)``. A bare number has scale None —
        "unscaled" is a different statement from "in units". Parentheses mean negative, as in a
        financial statement.

    Raises:
        ValueError: If the text is not a recognisable number.
    """
    match = _SCALED_NUMBER.match(text.strip())
    if match is None:
        raise ValueError(f"{text!r} is not a recognisable figure")
    number = Decimal(match.group("number").replace(",", ""))
    factor, scale = _SUFFIX_SCALE.get((match.group("suffix") or "").upper(), (1, None))
    value = number * factor
    negative = match.group("sign") == "-" or text.strip().startswith("(")
    return (-value if negative else value), scale


def display_consistent(raw: Decimal, text: str) -> bool:
    """Is the displayed figure ``text`` a faithful rounding of ``raw``?

    Yahoo sends both (``raw: 72361000000``, ``fmt: "72.36B"``) and the display rounds to two
    decimals, so it can differ from ``raw`` by up to half a unit in its last place - for a large
    figure that is a rounding error of 0.007%, for a per-share one it is not: raw EPS ``0.176`` is
    shown as ``"0.18"``, 2.3% off. A flat percentage tolerance flags the second as a disagreement;
    comparing against half the displayed precision does not, and still catches a real magnitude
    error (a display of ``72.36M`` beside a raw ``72361000000``).

    Returns:
        True when ``text`` could have been produced by rounding ``raw`` to its displayed precision.
        An unparseable display is reported as consistent: there is nothing to contradict.
    """
    try:
        shown, scale = parse_scaled_number(text)
    except ValueError:
        return True
    number = text.strip().rstrip("KMBTkmbt)").lstrip("($-+ ")
    places = len(number.split(".")[1]) if "." in number else 0
    suffix = text.strip().rstrip(")")[-1:].upper()
    factor = _SUFFIX_SCALE.get(suffix, (1, scale))[0]
    half_unit = Decimal(factor) * Decimal(10) ** -places / 2
    return abs(shown - raw) <= half_unit * Decimal("1.0001")


def detect_statement_scale(text: str) -> Scale | None:
    """Find the scale a statement or table header declares: "(in millions, except per share)".

    The same dollar figure is printed as ``331,839`` under Microsoft's "(in millions)" and as
    ``4,475,446`` under Palantir's "(in thousands)". Without this the digits alone are ambiguous by
    a factor of a thousand. Returns None when the text declares no scale, which is *not* the same as
    "units": the caller must treat an undeclared scale as unknown.
    """
    match = _STATEMENT_SCALE.search(text)
    return None if match is None else _SCALE_WORD[match.group("scale").lower()]


# ============================================================================ fiscal calendar
def _last_day(year: int, month: int) -> date:
    return date(year, month, monthrange(year, month)[1])


def _is_month_end(day: date) -> bool:
    return day == _last_day(day.year, day.month)


def _near_month_boundary(day: date) -> bool:
    """True for a date within 6 days of a month end (before it, or just after the new month)."""
    return (_last_day(day.year, day.month) - day).days <= 6 or day.day <= 6


def infer_convention(
    ends: list[date], *, exact: bool = True
) -> tuple[FiscalConvention, str | None]:
    """Infer a filer's fiscal convention from its period end dates.

    Args:
        ends: Period end dates, annual or quarterly.
        exact: False when the dates may have been snapped to month ends (Yahoo). A snapped date set
            cannot reveal a 52/53-week calendar, so the result says so rather than assert one.

    Returns:
        ``(convention, note)``. ``note`` is set when the answer is a 52/53-week year (naming the
        month it falls in) or an uncertain inference.
    """
    if not ends:
        return FiscalConvention.CALENDAR_JAN_DEC, "no period dates available; assumed calendar year"
    reference = max(ends)
    off_month_end = [day for day in ends if not _is_month_end(day) and _near_month_boundary(day)]
    if off_month_end and exact:
        month = _nearest_month(off_month_end[0])
        return (
            FiscalConvention.FISCAL_52_53_WEEK,
            f"52/53-week year ending near the end of {_MONTH_NAMES[month - 1]}",
        )
    month = reference.month if _is_month_end(reference) else _nearest_month(reference)
    note = None if exact else "period ends may be snapped to month end by the provider"
    return _MONTH_CONVENTION.get(month, FiscalConvention.OTHER), (
        note
        or (
            None if month in _MONTH_CONVENTION else f"fiscal year ends in {_MONTH_NAMES[month - 1]}"
        )
    )


def _nearest_month(day: date) -> int:
    """The month a near-boundary date belongs to: a 3 Jan end is a December year end."""
    return day.month if day.day > 6 else (day.month - 2) % 12 + 1


_MONTH_NAMES: Final[tuple[str, ...]] = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip
_MONTH_CONVENTION: Final[dict[int, FiscalConvention]] = {
    12: FiscalConvention.CALENDAR_JAN_DEC,
    3: FiscalConvention.FISCAL_APR_MAR,
    6: FiscalConvention.FISCAL_JUL_JUN,
    9: FiscalConvention.FISCAL_OCT_SEP,
}


def fiscal_year_end_month(ends: list[date]) -> int:
    """Return the month the fiscal year ends in, from the latest period end available."""
    if not ends:
        return 12
    latest = max(ends)
    return latest.month if _is_month_end(latest) or latest.day > 6 else _nearest_month(latest)


def estimate_start(end: date, kind: PeriodKind) -> date:
    """Estimate a period's first day from its last, when the provider gave only the end.

    One year (or three months) back plus a day. A 52/53-week year is 364 or 371 days, so the result
    can be off by a few days; callers mark such a start ``start_estimated`` and comparisons key on
    the end date, which every provider states.
    """
    months = 12 if kind == "annual" else 3
    year, month = end.year, end.month - months
    while month < 1:
        month += 12
        year -= 1
    day = min(end.day, monthrange(year, month)[1])
    return date(year, month, day) + timedelta(days=1)


def derive_label(end: date, kind: PeriodKind, fye_month: int) -> str:
    """Compute a canonical fiscal label (``FY2025``, ``FY2025Q3``) from a period end.

    The fiscal year is the year in which the fiscal year *ends* (Microsoft's year ending 30 June
    2026 is FY2026; NVIDIA's ending 25 Jan 2026 is FY2026). Some retailers name theirs by the year
    in which it *starts*; where a provider states its own label that wins (``label_source``), and
    this is the documented fallback for those that do not.
    """
    fy_end = _fiscal_year_end_on_or_after(end, fye_month)
    if kind == "annual":
        return f"FY{fy_end.year}"
    remaining = round((fy_end - end).days / 91.31)
    quarter = min(4, max(1, 4 - remaining))
    return f"FY{fy_end.year}Q{quarter}"


def _fiscal_year_end_on_or_after(end: date, fye_month: int) -> date:
    """The first fiscal year end on or after ``end`` (a week's slack for 52/53-week ends)."""
    for year in (end.year - 1, end.year, end.year + 1):
        candidate = _last_day(year, fye_month)
        if candidate >= end - timedelta(days=PERIOD_TOLERANCE_DAYS):
            return candidate
    return _last_day(end.year + 1, fye_month)  # pragma: no cover - the loop always returns


# ============================================================================ period alignment
@dataclass(slots=True)
class _Cluster:
    end: date
    start: date | None
    label: str | None
    members: list[tuple[ProviderName, date]] = field(default_factory=list)


class PeriodResolver:
    """Aligns the same fiscal period across providers and labels it.

    Providers are registered in preference order; the first to state a period fixes its canonical
    end, start and label, and a later provider's period joins it when its end is within
    :data:`PERIOD_TOLERANCE_DAYS`. The convention comes from exact-date providers only.

    Args:
        kind: Annual or quarterly.
        exact_providers: Providers whose period ends are real fiscal dates (not snapped).
    """

    def __init__(self, kind: PeriodKind, exact_providers: frozenset[ProviderName]) -> None:
        self._kind = kind
        self._exact = exact_providers
        self._clusters: list[_Cluster] = []
        self._entries: list[tuple[ProviderName, date]] = []

    def add(
        self, provider: ProviderName, end: date, *, start: date | None, label: str | None
    ) -> None:
        """Register one period as ``provider`` states it."""
        self._entries.append((provider, end))
        for cluster in self._clusters:
            if abs((cluster.end - end).days) <= PERIOD_TOLERANCE_DAYS:
                cluster.members.append((provider, end))
                if cluster.label is None and label:
                    cluster.label = label
                if cluster.start is None and start is not None:
                    cluster.start = start
                return
        self._clusters.append(_Cluster(end, start, label, [(provider, end)]))

    def canonical_end(self, provider: ProviderName, end: date) -> date:
        """Return the canonical end date that ``provider``'s ``end`` joined."""
        for cluster in self._clusters:
            if (provider, end) in cluster.members:
                return cluster.end
        raise KeyError((provider, end))

    def records(self) -> tuple[PeriodRecord, ...]:
        """Build the :class:`PeriodRecord` for every aligned period, newest first."""
        exact = [e for p, e in self._entries if p in self._exact]
        pool = exact or [e for _, e in self._entries]
        convention, note = infer_convention(pool, exact=bool(exact))
        fye_month = fiscal_year_end_month(pool)
        records: list[PeriodRecord] = []
        for cluster in sorted(self._clusters, key=lambda c: c.end, reverse=True):
            label = cluster.label or derive_label(cluster.end, self._kind, fye_month)
            start = cluster.start or estimate_start(cluster.end, self._kind)
            records.append(
                PeriodRecord(
                    period=Period(
                        start=start,
                        end=cluster.end,
                        fiscal_label=label,
                        convention=convention,
                        convention_note=note,
                    ),
                    start_estimated=cluster.start is None,
                    label_source="provider" if cluster.label else "derived",
                )
            )
        return tuple(records)
