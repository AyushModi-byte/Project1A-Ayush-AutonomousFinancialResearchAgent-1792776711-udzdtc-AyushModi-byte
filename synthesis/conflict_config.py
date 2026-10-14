"""``config/conflict.yaml`` loaded and validated (P28; PRD §35).

The two thresholds answer different questions and are validated against each other: a difference
up to ``tolerance`` is agreement, a conflict above ``flag_threshold`` is also flagged for review, so
a flag threshold below the tolerance would flag differences that are not even conflicts.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ara.errors import ConfigError
from synthesis.normalize.config import read_yaml

__all__ = ["ConflictConfig", "QuantitativeConfig", "StanceConfig", "load_conflict_config"]

CONFLICT_FILE: Final[str] = "conflict.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class QuantitativeConfig(_Strict):
    """Thresholds for numeric conflicts."""

    tolerance: float = Field(ge=0.0, le=0.5)
    flag_threshold: float = Field(ge=0.0, le=1.0)
    rounding_allowance: bool
    scale_slip_slack: float = Field(ge=0.0, le=0.1)
    restatement_signal: bool

    @model_validator(mode="after")
    def _check_order(self) -> Self:
        if self.flag_threshold < self.tolerance:
            raise ValueError(
                f"flag_threshold {self.flag_threshold} is below tolerance {self.tolerance}: "
                "it would flag differences that are not conflicts"
            )
        return self


class StanceConfig(_Strict):
    """Limits for qualitative (stance) conflicts."""

    window_days: int = Field(ge=0, le=365)
    neutral_band: float = Field(ge=0.0, lt=1.0)
    max_passages_per_topic: int = Field(ge=2, le=50)
    max_topics: int = Field(ge=0, le=50)
    quote_max_chars: int = Field(ge=20, le=2000)
    default_topic: str = Field(min_length=1, max_length=60)
    doc_types: tuple[str, ...] = Field(min_length=1)


class ConflictConfig(_Strict):
    """``config/conflict.yaml``."""

    version: int
    quantitative: QuantitativeConfig
    stance: StanceConfig


def load_conflict_config(config_dir: Path | None = None) -> ConflictConfig:
    """Load and validate the conflict-detection policy.

    Raises:
        ara.errors.ConfigError: The file is missing or fails validation.
    """
    try:
        return ConflictConfig.model_validate(read_yaml(CONFLICT_FILE, config_dir))
    except ValidationError as exc:
        raise ConfigError(
            f"config/{CONFLICT_FILE} is invalid: {exc}", context={"file": CONFLICT_FILE}
        ) from exc
