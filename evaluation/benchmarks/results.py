"""The records of a benchmark comparison (P41), kept apart so the run report can hold them."""

from __future__ import annotations

from ara.models.base import AraModel

__all__ = ["NAMES", "BenchmarkReport", "BenchmarkResult"]

NAMES = {
    "BM-1": ("Gold fact coverage", "ratio"),
    "BM-2": ("Numeric agreement with gold", "ratio"),
    "BM-3": ("Required-theme overlap", "ratio"),
    "BM-4": ("Gold risk-factor coverage", "ratio"),
    "BM-5": ("Pairwise preference vs gold", "rubric_1_5"),
}


class BenchmarkResult(AraModel):
    """One benchmark measurement, or why there is none."""

    metric: str
    name: str
    value: float | None
    unit: str
    reason_if_none: str | None = None
    detail: str = ""


class BenchmarkReport(AraModel):
    """The benchmark comparison of one run."""

    ticker: str | None
    gold_status: str
    results: tuple[BenchmarkResult, ...]
    notes: tuple[str, ...] = ()
