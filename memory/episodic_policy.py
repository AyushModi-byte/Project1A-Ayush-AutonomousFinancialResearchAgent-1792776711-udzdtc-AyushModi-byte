"""Episodic-memory policy, from ``config/episodic.yaml`` (PRD §25; ADR-069)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = [
    "CompactionPolicy",
    "EpisodicPolicy",
    "LessonPolicy",
    "RankingPolicy",
    "load_episodic_policy",
]


class LessonPolicy(AraModel):
    """Thresholds of the lesson rules."""

    min_support: int = Field(ge=1)
    min_runs: int = Field(ge=1)
    unreliable_rate: float = Field(gt=0.0, le=1.0)
    high_quality: float = Field(ge=0.0, le=100.0)
    quality_delta: float = Field(gt=0.0, le=100.0)
    min_with: int = Field(ge=1)
    min_without: int = Field(ge=1)
    hard_type_trouble_per_run: float = Field(gt=0.0)


class CompactionPolicy(AraModel):
    """When per-type lessons are generalised."""

    after_episodes: int = Field(ge=2)
    min_types: int = Field(ge=2)


class RankingPolicy(AraModel):
    """How hints are ranked."""

    weights: dict[str, float]
    support_saturation: int = Field(ge=1)
    recency_half_life_days: float = Field(gt=0.0)
    top_k: int = Field(ge=1, le=50)
    embedding_share: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _weights(self) -> RankingPolicy:
        if set(self.weights) != {"support", "similarity", "recency"}:
            raise ValueError("weights need exactly support, similarity and recency")
        if abs(sum(self.weights.values()) - 1.0) > 1e-9:
            raise ValueError("ranking weights must sum to 1")
        return self


class EpisodicPolicy(AraModel):
    """The whole episodic policy."""

    version: int
    lessons: LessonPolicy
    compaction: CompactionPolicy
    ranking: RankingPolicy
    budget_multiplier: float = Field(ge=1.0, le=5.0)


def load_episodic_policy(config_dir: Path | None = None) -> EpisodicPolicy:
    """Load and validate ``episodic.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing or invalid.
    """
    path = (config_dir or project_root() / "config") / "episodic.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"path": str(path)}) from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must be a mapping")
    try:
        return EpisodicPolicy.model_validate(
            {
                "version": raw["version"],
                "lessons": raw["lessons"],
                "compaction": raw["compaction"],
                "ranking": raw["ranking"],
                "budget_multiplier": raw["hints"]["budget_multiplier"],
            }
        )
    except (ValidationError, KeyError, TypeError) as exc:
        raise ConfigError(f"invalid episodic policy in {path}: {exc}") from exc
