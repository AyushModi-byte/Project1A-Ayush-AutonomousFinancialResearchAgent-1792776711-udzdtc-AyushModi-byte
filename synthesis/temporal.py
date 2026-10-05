"""Temporal normalisation interface: the stub P27's full engine will extend (P10 req. 3).

Today this re-exports the fiscal-calendar core from :mod:`ara.fiscal`, where the logic lives
because the import contract (Blueprint §13) makes ``tools`` and ``synthesis`` independent siblings
and the tools - ``earnings_transcript`` first - need fiscal-quarter mapping now.

What P27 adds here, behind these same names: period labelling across providers (replacing
``tools.fin_normalize.derive_label``'s private copy of the same convention, TD-047), comparability
checks that refuse to set a calendar quarter beside a fiscal one, and restatement-aware as-of dates.
Nothing in this module may assume a calendar quarter; if a calendar cannot be determined, the answer
is a typed error, not December.
"""

from __future__ import annotations

from ara.fiscal import (
    SLACK_DAYS,
    FiscalCalendar,
    FiscalCalendarProvider,
    FiscalQuarter,
    fiscal_quarter,
    has_ended,
    locate,
    parse_fiscal_year_end,
)

__all__ = [
    "SLACK_DAYS",
    "FiscalCalendar",
    "FiscalCalendarProvider",
    "FiscalQuarter",
    "fiscal_quarter",
    "has_ended",
    "locate",
    "parse_fiscal_year_end",
]
