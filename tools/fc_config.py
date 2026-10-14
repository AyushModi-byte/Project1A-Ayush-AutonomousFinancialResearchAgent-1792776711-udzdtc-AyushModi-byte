"""Configuration for ``fact_checker`` (T11): thresholds and source-independence groups.

Two files, both data a person reviews: ``config/fact_check.yaml`` (tolerances and confidence caps)
and ``config/source_origins.yaml`` (which sources are the same origin). Both are validated at load
time so a typo is a :class:`~ara.errors.ConfigError`, not a quietly different verdict.
:class:`OriginMap` is the one place that answers "is this source independent of that one".
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import TypeVar

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.origins import (
    PRIMARY_KINDS,
    UNLISTED_TIER,
    Origin,
    OriginMap,
    ResolvedOrigin,
    SourceOrigins,
    host_of,
    load_origin_map,
)

__all__ = [
    "PRIMARY_KINDS",
    "UNLISTED_TIER",
    "FactCheckConfig",
    "Origin",
    "OriginMap",
    "ResolvedOrigin",
    "SourceOrigins",
    "host_of",
    "load_fact_check_config",
    "load_origin_map",
]


class _Confidence(AraModel):
    verified_cap: float = Field(gt=0.0, le=1.0)
    corroboration_bonus: float = Field(ge=0.0, le=0.2)
    single_primary_cap: float = Field(gt=0.0, le=1.0)
    single_other_cap: float = Field(gt=0.0, le=1.0)
    qualitative_cap: float = Field(gt=0.0, le=1.0)
    tier_weights: dict[int, float]

    @model_validator(mode="after")
    def _ordered(self) -> _Confidence:
        if set(self.tier_weights) != {1, 2, 3, 4, 5}:
            raise ValueError("tier_weights must give a weight for tiers 1 to 5")
        if not self.single_other_cap <= self.single_primary_cap <= self.verified_cap:
            raise ValueError("caps must satisfy single_other <= single_primary <= verified")
        return self


class _Qualitative(AraModel):
    max_passages: int = Field(ge=1, le=20)
    search_results: int = Field(ge=1, le=20)


class FactCheckConfig(AraModel):
    """``config/fact_check.yaml``."""

    version: int
    tolerance_pct: Decimal = Field(gt=0)
    flag_pct: Decimal = Field(gt=0)
    max_rounding_tolerance_pct: Decimal = Field(gt=0)
    min_independent_origins: int = Field(ge=2)
    default_providers: tuple[str, ...] = Field(min_length=1)
    confidence: _Confidence
    qualitative: _Qualitative

    @model_validator(mode="after")
    def _thresholds_ordered(self) -> FactCheckConfig:
        if self.tolerance_pct >= self.flag_pct:
            raise ValueError("tolerance_pct must be below flag_pct")
        if self.max_rounding_tolerance_pct > self.flag_pct:
            raise ValueError("max_rounding_tolerance_pct must not exceed flag_pct")
        return self

    def tier_weight(self, tier: int) -> float:
        """Return the confidence weight of a source tier."""
        return self.confidence.tier_weights[tier]


_M = TypeVar("_M", bound=AraModel)


def _load(path: Path | None, default: str, model: type[_M]) -> _M:
    target = path or project_root() / "config" / default
    try:
        return model.model_validate(yaml.safe_load(target.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(
            f"cannot read the fact-checker configuration at {target}: {str(exc)[:300]}",
            context={"path": str(target)},
        ) from exc


def load_fact_check_config(path: Path | None = None) -> FactCheckConfig:
    """Load and validate ``config/fact_check.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    return _load(path, "fact_check.yaml", FactCheckConfig)
