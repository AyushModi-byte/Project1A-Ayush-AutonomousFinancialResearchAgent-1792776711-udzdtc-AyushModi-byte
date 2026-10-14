"""Configuration for conflict resolution, confidence and triangulation (P29).

``config/resolution.yaml`` holds policy numbers; the tier weights stay in ``source_tiers.yaml`` and
the independence groups in ``source_origins.yaml``, each owned by one file. A malformed file is a
:class:`~ara.errors.ConfigError`, never a quietly different confidence.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ara.errors import ConfigError
from synthesis.normalize.config import read_yaml

__all__ = [
    "ConfidenceConfig",
    "DisclosureConfig",
    "Penalties",
    "ResolutionConfig",
    "TriangulationConfig",
    "load_resolution_config",
]

RESOLUTION_FILE: Final[str] = "resolution.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Penalties(_Strict):
    """Amounts subtracted from a confidence."""

    fallback: float = Field(ge=0.0, le=1.0)
    stale: float = Field(ge=0.0, le=1.0)
    single_source: float = Field(ge=0.0, le=1.0)


class ConfidenceConfig(_Strict):
    """Coefficients of ``tier x extraction x corroboration - penalties``."""

    max_confidence: float = Field(gt=0.0, le=1.0)
    corroboration_bonus: float = Field(ge=0.0, le=0.2)
    penalties: Penalties
    stale_after_days: int = Field(ge=1, le=3650)
    range_factor: float = Field(gt=0.0, le=1.0)
    unresolved_confidence: float = Field(ge=0.0, le=1.0)
    single_primary_cap: float = Field(gt=0.0, le=1.0)
    single_other_cap: float = Field(gt=0.0, le=1.0)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if not self.single_other_cap <= self.single_primary_cap <= self.max_confidence:
            raise ValueError("caps must satisfy single_other <= single_primary <= max_confidence")
        return self


class TriangulationConfig(_Strict):
    """How many independent origins to look for and which metrics are critical."""

    target_origins: int = Field(ge=2, le=10)
    min_independent_origins: int = Field(ge=2, le=10)
    critical_metrics: tuple[str, ...]

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.min_independent_origins > self.target_origins:
            raise ValueError("min_independent_origins must not exceed target_origins")
        return self


class DisclosureConfig(_Strict):
    """Limits on the rendered disclosure sentence."""

    max_listed: int = Field(ge=2, le=20)


class ResolutionConfig(_Strict):
    """``config/resolution.yaml``."""

    version: int
    confidence: ConfidenceConfig
    triangulation: TriangulationConfig
    disclosure: DisclosureConfig


def load_resolution_config(config_dir: Path | None = None) -> ResolutionConfig:
    """Load and validate ``config/resolution.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    raw = read_yaml(RESOLUTION_FILE, config_dir)
    try:
        return ResolutionConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(
            f"config/{RESOLUTION_FILE} is invalid: {exc}", context={"file": RESOLUTION_FILE}
        ) from exc
