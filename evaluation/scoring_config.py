"""``evaluation/scoring.yaml`` as validated models (P38; source B1.2, B3.1, B3.2).

The loader re-adds the source's scoring matrix and refuses a file whose cells do not reach the
totals the source prints (rows 50..110, columns 205/165/190/140, grand total 700), whose board
weights do not sum to 100, or whose metric-to-dimension mapping leaves a metric out or feeds one
twice. The mapping is ours (the source gives none) and is configurable here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.enums import MetricID

__all__ = [
    "BadgeRules",
    "ChallengePoints",
    "Panel",
    "ScoringConfig",
    "load_scoring_config",
]

SCORING_FILE: Final[str] = "scoring.yaml"
DIMENSIONS: Final[tuple[str, ...]] = ("accuracy", "completeness", "insight", "architecture")


class ChallengePoints(AraModel):
    """The points one challenge offers in each dimension (source B3.1)."""

    title: str = Field(min_length=1)
    accuracy: int = Field(ge=0)
    completeness: int = Field(ge=0)
    insight: int = Field(ge=0)
    architecture: int = Field(ge=0)

    def points(self, dimension: str) -> int:
        """Return the points offered in ``dimension``."""
        return int(getattr(self, dimension))

    @property
    def total(self) -> int:
        """Return the challenge's total points."""
        return sum(self.points(d) for d in DIMENSIONS)


class StatedTotals(AraModel):
    """The totals the source prints, re-added by the loader."""

    rows: dict[int, int]
    columns: dict[str, int]
    grand: int


class Panel(AraModel):
    """One Research Quality Board member: a weight and the dimensions they read."""

    weight: int = Field(gt=0)
    dimensions: tuple[str, ...] = Field(min_length=1)


class _Badge(AraModel):
    title: str = Field(min_length=1)
    basis: str = Field(min_length=10)


class _ZeroHallucination(_Badge):
    metric: MetricID
    challenges: tuple[int, ...] = Field(min_length=1)
    maximum: float = Field(ge=0)


class _MemoryMaster(_Badge):
    challenge: int
    metrics: tuple[MetricID, ...] = Field(min_length=1)


class _Resilience(_Badge):
    challenge: int
    baseline_challenge: int
    ratio: float = Field(gt=0, lt=1)


class _InsightGenerator(_Badge):
    dimension: str


class _FullStack(_Badge):
    challenges: tuple[int, ...] = Field(min_length=1)


class BadgeRules(AraModel):
    """The five badge rules (source B3.2)."""

    zero_hallucination: _ZeroHallucination
    memory_master: _MemoryMaster
    resilience: _Resilience
    insight_generator: _InsightGenerator
    full_stack: _FullStack


class ScoringConfig(AraModel):
    """``evaluation/scoring.yaml``."""

    version: int
    dimensions: tuple[str, ...]
    matrix: dict[int, ChallengePoints]
    stated_totals: StatedTotals
    rqb: dict[str, Panel]
    metric_dimension: dict[MetricID, str]
    metric_weights: dict[MetricID, float] = Field(default_factory=dict)
    allow_provisional_quality: bool = False
    tools: tuple[str, ...] = Field(min_length=1)
    badges: BadgeRules

    @model_validator(mode="after")
    def _matrix_adds_up(self) -> ScoringConfig:
        if self.dimensions != DIMENSIONS:
            raise ValueError(f"dimensions must be {list(DIMENSIONS)}")
        if sorted(self.matrix) != list(range(1, 9)):
            raise ValueError("the matrix must cover challenges 1 to 8")
        for number, points in self.matrix.items():
            stated = self.stated_totals.rows.get(number)
            if points.total != stated:
                raise ValueError(
                    f"challenge {number} adds to {points.total}, the source says {stated}"
                )
        for dimension in DIMENSIONS:
            total = sum(p.points(dimension) for p in self.matrix.values())
            if total != self.stated_totals.columns.get(dimension):
                raise ValueError(
                    f"{dimension} adds to {total}, the source says "
                    f"{self.stated_totals.columns.get(dimension)}"
                )
        grand = sum(p.total for p in self.matrix.values())
        if grand != self.stated_totals.grand:
            raise ValueError(
                f"the matrix adds to {grand}, the source says {self.stated_totals.grand}"
            )
        return self

    @model_validator(mode="after")
    def _board_and_mapping(self) -> ScoringConfig:
        if sum(p.weight for p in self.rqb.values()) != 100:
            raise ValueError("the board's weights must sum to 100")
        read = [d for p in self.rqb.values() for d in p.dimensions]
        if sorted(read) != sorted(DIMENSIONS):
            raise ValueError("every dimension must be read by exactly one board member")
        missing = sorted(m.value for m in MetricID if m not in self.metric_dimension)
        if missing:
            raise ValueError(f"metrics with no dimension: {missing}")
        unknown = sorted({d for d in self.metric_dimension.values() if d not in DIMENSIONS})
        if unknown:
            raise ValueError(f"metrics mapped to unknown dimensions: {unknown}")
        if any(w <= 0 for w in self.metric_weights.values()):
            raise ValueError("a metric weight must be positive")
        if self.badges.insight_generator.dimension not in DIMENSIONS:
            raise ValueError("the insight badge names an unknown dimension")
        return self

    def metrics_of(self, dimension: str) -> tuple[MetricID, ...]:
        """Return the metrics that feed ``dimension``, in source order."""
        return tuple(m for m in MetricID if self.metric_dimension[m] == dimension)

    def weight_of(self, metric: MetricID) -> float:
        """Return a metric's weight inside its dimension (1 unless configured)."""
        return self.metric_weights.get(metric, 1.0)

    def panel_of(self, dimension: str) -> str:
        """Return the board member who reads ``dimension``."""
        return next(name for name, p in self.rqb.items() if dimension in p.dimensions)


def load_scoring_config(path: Path | None = None) -> ScoringConfig:
    """Load and validate the scoring configuration.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    target = path or project_root() / "evaluation" / SCORING_FILE
    try:
        raw: Any = yaml.safe_load(target.read_text(encoding="utf-8"))
        return ScoringConfig.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {target}: {exc}", context={"file": SCORING_FILE}) from exc
    except (ValidationError, ValueError) as exc:
        raise ConfigError(
            f"{target.name} is invalid: {str(exc)[:600]}", context={"file": SCORING_FILE}
        ) from exc
