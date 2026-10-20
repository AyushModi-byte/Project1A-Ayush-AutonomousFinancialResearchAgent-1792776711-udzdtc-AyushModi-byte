"""Configuration for sentiment-fact alignment, derived analysis, threads and insights (P30).

``config/synthesis.yaml`` holds policy numbers and word lists. Every number is a default, not a
measurement (TD-168). A malformed file is a :class:`~ara.errors.ConfigError`, never a quietly
different insight.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ara.errors import ConfigError
from synthesis.normalize.config import read_yaml

__all__ = [
    "AlignmentConfig",
    "DerivedConfig",
    "InsightConfig",
    "NarrativeConfig",
    "SynthesisConfig",
    "load_synthesis_config",
]

SYNTHESIS_FILE: Final[str] = "synthesis.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AlignmentConfig(_Strict):
    """Neutral bands and minimum evidence for the sentiment-fact comparison."""

    sentiment_band: float = Field(ge=0.0, lt=1.0)
    fact_band: float = Field(ge=0.0, lt=1.0)
    min_items: int = Field(ge=1, le=50)
    trend_metrics: tuple[str, ...] = Field(min_length=1)
    tone_doc_types: tuple[str, ...]


class DerivedConfig(_Strict):
    """Which calculations to request from the calculation engine."""

    growth_metrics: tuple[str, ...]
    margins: dict[str, str]
    # Ratio name -> (numerator metric, denominator metric); both for the same fiscal label.
    ratios: dict[str, tuple[str, str]] = Field(default_factory=dict)
    revenue_metric: str
    period_match_days: int = Field(ge=0, le=60)
    max_per_metric: int = Field(ge=1, le=20)


class NarrativeConfig(_Strict):
    """Thread limits and the mapping from document type to kind of source."""

    max_threads: int = Field(ge=1, le=200)
    min_source_types: int = Field(ge=1, le=6)
    max_nodes: int = Field(ge=1, le=50)
    forbidden_phrases: tuple[str, ...]
    source_types: dict[str, str]


class InsightConfig(_Strict):
    """Insight generation limits and lexicons."""

    max_insights: int = Field(ge=1, le=500)
    max_per_entity: int = Field(ge=1, le=20)
    quote_max_chars: int = Field(ge=40, le=2000)
    inflection_points: float = Field(gt=0.0, le=1.0)
    topics: dict[str, tuple[str, ...]]
    guidance_terms: tuple[str, ...]
    risk_doc_types: tuple[str, ...]
    management_doc_types: tuple[str, ...]


class SynthesisConfig(_Strict):
    """``config/synthesis.yaml``."""

    version: int
    alignment: AlignmentConfig
    derived: DerivedConfig
    narrative: NarrativeConfig
    insights: InsightConfig

    @model_validator(mode="after")
    def _check_margins(self) -> Self:
        if not set(self.derived.margins) <= {"gross", "operating", "net"}:
            raise ValueError("derived.margins may only name gross, operating or net")
        return self

    def source_type(self, doc_type: str) -> str:
        """Return the kind of source a document type is (its own name when unmapped)."""
        return self.narrative.source_types.get(doc_type, doc_type)


def load_synthesis_config(config_dir: Path | None = None) -> SynthesisConfig:
    """Load and validate ``config/synthesis.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    raw = read_yaml(SYNTHESIS_FILE, config_dir)
    try:
        return SynthesisConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(
            f"config/{SYNTHESIS_FILE} is invalid: {exc}", context={"file": SYNTHESIS_FILE}
        ) from exc
