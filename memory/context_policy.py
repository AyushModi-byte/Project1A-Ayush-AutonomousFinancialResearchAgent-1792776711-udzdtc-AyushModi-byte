"""Policy for the short-term context manager (``config/context.yaml``; PRD §23).

Validated at load: a threshold outside (0, 1), a split that does not sum to 1 or a compaction
target above the trigger is a :class:`~ara.errors.ConfigError`, not a manager that never
summarises or summarises forever.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from memory.policy import ChunkingPolicy

__all__ = ["ContextPolicy", "load_context_policy"]


class Split(AraModel):
    """The token budget split of PRD §23 (40/30/20/10 by default)."""

    primary_data: float = Field(gt=0, lt=1)
    supporting_evidence: float = Field(gt=0, lt=1)
    prompt_and_tools: float = Field(gt=0, lt=1)
    generation: float = Field(gt=0, lt=1)

    @model_validator(mode="after")
    def _sums_to_one(self) -> Split:
        total = (
            self.primary_data + self.supporting_evidence + self.prompt_and_tools + self.generation
        )
        if abs(total - 1.0) > 1e-9:
            raise ValueError(f"the budget split must sum to 1, got {total}")
        return self


class TokenPolicy(AraModel):
    """Token estimation settings."""

    chars_per_token: float = Field(gt=0.5, le=8)
    calibration_floor: float = Field(gt=0, le=1)


class DigestPolicy(AraModel):
    """How the evidence digest is written and divided."""

    primary_max_tier: int = Field(ge=1, le=5)
    line_max_chars: int = Field(ge=60, le=2000)
    lead_chars: int = Field(ge=20, le=2000)


class IngestPolicy(AraModel):
    """When a tool output is chunked into the evidence store."""

    large_output_tokens: int = Field(ge=100)
    chunk: ChunkingPolicy


class SummaryPolicy(AraModel):
    """Progressive summarisation settings."""

    llm_attempts: int = Field(ge=1, le=3)
    target_tokens: int = Field(ge=100)


class ContextPolicy(AraModel):
    """``config/context.yaml``."""

    version: int
    context_tokens: int = Field(ge=1000)
    summarize_at: float = Field(gt=0, lt=1)
    compact_to: float = Field(gt=0, lt=1)
    keep_recent_steps: int = Field(ge=0, le=20)
    split: Split
    tool_schema_tokens: int = Field(ge=0)
    tokens: TokenPolicy
    digest: DigestPolicy
    ingest: IngestPolicy
    summary: SummaryPolicy

    @model_validator(mode="after")
    def _consistent(self) -> ContextPolicy:
        if self.compact_to >= self.summarize_at:
            raise ValueError("compact_to must be below summarize_at, or compaction never helps")
        if self.summarize_at > 1.0 - self.split.generation:
            raise ValueError(
                "summarize_at is above the input budget (1 - generation): it could never trigger"
            )
        return self

    def input_tokens(self, budget: int | None = None) -> int:
        """Return the tokens available for the prompt: the budget less the generation reserve."""
        return int((budget or self.context_tokens) * (1.0 - self.split.generation))


def load_context_policy(path: Path | None = None) -> ContextPolicy:
    """Load and validate ``config/context.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    target = path or project_root() / "config" / "context.yaml"
    try:
        return ContextPolicy.model_validate(yaml.safe_load(target.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(
            f"cannot read the context policy at {target}: {str(exc)[:300]}",
            context={"path": str(target)},
        ) from exc
