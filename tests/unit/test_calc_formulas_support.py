"""Shared helpers and fixtures for test_calc_formulas and its parts (split in P57)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from ara.models.enums import CalcType
from tests.unit.calc_helpers import span

T = CalcType
D = Decimal


# ----------------------------------------------------------------------------------- DCF
FLAT = {"wacc": D("0.10"), "terminal_growth": D(0), "growth_rates": (D(0),)}


# ----------------------------------------------------------------------------------- statistics
SERIES = {"A": "1", "B": "2", "C": "3", "D": "4", "E": "10"}


Y25 = span(date(2025, 1, 1), date(2025, 12, 31), "FY2025")
Y24 = span(date(2024, 1, 1), date(2024, 12, 31), "FY2024")
Q4_25 = span(date(2025, 10, 1), date(2025, 12, 31), "FY2025Q4")
Q3_25 = span(date(2025, 7, 1), date(2025, 9, 30), "FY2025Q3")
Q4_24 = span(date(2024, 10, 1), date(2024, 12, 31), "FY2024Q4")

__all__ = ["FLAT", "Q3_25", "Q4_24", "Q4_25", "SERIES", "Y24", "Y25", "D", "T"]
