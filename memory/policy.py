"""Semantic-memory policy, loaded from ``config/memory.yaml`` and ``config/source_tiers.yaml``.

Everything tunable about writing and recalling lives in data a person can review, validated here so
a typo is a :class:`~ara.errors.ConfigError` at load time and not a silently different ranking. The
numbers are policy defaults (TD-079) apart from the specification's own: the 0.5/0.25/0.25 re-rank
weights and the 0.95 near-duplicate threshold.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = ["MemoryPolicy", "load_memory_policy"]


class WritePolicy(AraModel):
    """Write-side thresholds."""

    near_duplicate_cosine: float = Field(gt=0.0, le=1.0)
    near_duplicate_candidates: int = Field(ge=1, le=20)
    retries: int = Field(ge=0, le=5)


class Weights(AraModel):
    """Re-rank weights; they must sum to one so the score stays in 0-1."""

    similarity: float = Field(ge=0.0)
    tier: float = Field(ge=0.0)
    recency: float = Field(ge=0.0)

    @model_validator(mode="after")
    def _sum_to_one(self) -> Weights:
        if abs(self.similarity + self.tier + self.recency - 1.0) > 1e-9:
            raise ValueError("re-rank weights must sum to 1")
        return self


class RerankerPolicy(AraModel):
    """Optional cross-encoder."""

    enabled: bool
    model: str = Field(min_length=3)
    pool: int = Field(ge=1, le=200)


class MinSimilarity(AraModel):
    """Per-embedder similarity floor (cosine scales differ between models)."""

    default: float = Field(ge=-1.0, le=1.0)
    by_embedder: dict[str, float] = Field(default_factory=dict)


class RetrievalPolicy(AraModel):
    """Recall thresholds and the fallback order."""

    weights: Weights
    candidate_multiplier: int = Field(ge=1, le=50)
    min_candidates: int = Field(ge=1, le=500)
    min_similarity: MinSimilarity
    relax_order: tuple[str, ...]
    keyword_fallback: bool
    reranker: RerankerPolicy

    @model_validator(mode="after")
    def _never_relax_identity(self) -> RetrievalPolicy:
        forbidden = {"ticker", "verified_only", "include_superseded"} & set(self.relax_order)
        if forbidden:
            raise ValueError(
                f"relax_order may not contain {sorted(forbidden)}: relaxing it would answer a "
                "different question (another company, or unverified claims)"
            )
        return self


class ChunkingPolicy(AraModel):
    """Chunk size limits in characters."""

    max_chars: int = Field(ge=200, le=8000)
    overlap_chars: int = Field(ge=0, le=1000)
    min_chars: int = Field(ge=1, le=500)
    news_prefix_chars: int = Field(ge=50, le=2000)

    @model_validator(mode="after")
    def _overlap_fits(self) -> ChunkingPolicy:
        if self.overlap_chars >= self.max_chars // 2:
            raise ValueError("overlap_chars must be less than half of max_chars")
        return self


class MemoryPolicy(AraModel):
    """The whole memory policy."""

    version: int
    collection: str = Field(min_length=1)
    structured_table: str = Field(min_length=1)
    embedder_prefixes: dict[str, dict[str, str]] = Field(default_factory=dict)
    write: WritePolicy
    retrieval: RetrievalPolicy
    ttl_days: dict[str, int]
    hard_stale: tuple[str, ...]
    recency_half_life_days: dict[str, float]
    confidence_half_life_multiple: float = Field(gt=0.0)
    default_tier: dict[str, int]
    chunking: ChunkingPolicy
    tier_weights: dict[int, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> MemoryPolicy:
        if "default" not in self.recency_half_life_days:
            raise ValueError("recency_half_life_days needs a 'default' entry")
        if any(v < 1 or v > 5 for v in self.default_tier.values()):
            raise ValueError("default_tier values must be 1-5")
        return self

    def min_similarity_for(self, model_name: str) -> float:
        """Return the cosine floor for an embedding model (the default when none is measured)."""
        floor = self.retrieval.min_similarity
        return floor.by_embedder.get(model_name, floor.default)

    def prefixes_for(self, model_name: str) -> tuple[str, str]:
        """Return ``(query_prefix, doc_prefix)`` for a model (empty strings when it needs none)."""
        entry = self.embedder_prefixes.get(model_name, {})
        query, doc = entry.get("query", ""), entry.get("doc", "")
        return (f"{query} " if query else ""), (f"{doc} " if doc else "")

    def ttl_for(self, source_type: str, override_days: int | None = None) -> timedelta | None:
        """Return the lifetime for a source type, or ``None`` when none is configured."""
        days = override_days if override_days is not None else self.ttl_days.get(source_type)
        return None if days is None else timedelta(days=days)

    def half_life_days(self, source_type: str) -> float:
        """Return the recency half-life for a source type."""
        return self.recency_half_life_days.get(source_type, self.recency_half_life_days["default"])

    def tier_for(self, source_type: str, stated: int | None) -> int:
        """Return the writer's tier, or the configured default for the source type (else 3)."""
        return stated if stated is not None else self.default_tier.get(source_type, 3)

    def tier_weight(self, tier: int) -> float:
        """Return the source-tier weight from ``config/source_tiers.yaml`` (0 if unknown)."""
        return self.tier_weights.get(tier, 0.0)


def _read(path: Path) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"path": str(path)}) from exc


def load_memory_policy(config_dir: Path | None = None) -> MemoryPolicy:
    """Load and validate the memory policy, joining in the tier weights.

    Args:
        config_dir: Directory holding ``memory.yaml`` and ``source_tiers.yaml``; defaults to the
            repository's ``config``.

    Raises:
        ara.errors.ConfigError: A file is missing, unreadable or invalid.
    """
    directory = config_dir or project_root() / "config"
    raw = _read(directory / "memory.yaml")
    tiers = _read(directory / "source_tiers.yaml")
    if not isinstance(raw, dict) or not isinstance(tiers, dict):
        raise ConfigError(f"{directory}: memory.yaml and source_tiers.yaml must be mappings")
    try:
        weights = {int(t["tier"]): float(t["weight"]) for t in tiers["tiers"]}
        return MemoryPolicy.model_validate({**raw, "tier_weights": weights})
    except (ValidationError, KeyError, TypeError, ValueError) as exc:
        raise ConfigError(f"invalid memory policy in {directory}: {exc}") from exc
