"""Typed loader for ``config/gap.yaml`` (P26; PRD §57)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import Field, ValidationError

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = [
    "ConfidenceConfig",
    "GapConfig",
    "ReflectionConfig",
    "ResponseConfig",
    "ResponsesConfig",
    "SignalConfig",
    "TemporalConfig",
    "load_gap_config",
]


class SignalConfig(AraModel):
    """Which tool results are scanned for change cues, and the cues."""

    scan_tools: tuple[str, ...]
    max_scan_chars: int = Field(ge=1000, le=1_000_000)
    restatement_phrases: tuple[str, ...]
    segment_change_phrases: tuple[str, ...]
    entity_phrases: tuple[str, ...]
    max_name_words: int = Field(ge=1, le=8)
    max_new_entities: int = Field(ge=0, le=5)


class ResponseConfig(AraModel):
    """The step a change signal adds to the plan (placeholders: ``{company}``, ``{cue}``)."""

    section: str
    tools: tuple[str, ...] = Field(min_length=1)
    objective: str = Field(max_length=500)
    expected: str = Field(max_length=500)
    success: str = Field(max_length=500)
    priority: int = Field(ge=1, le=5)


class ResponsesConfig(AraModel):
    """One response per signal kind."""

    restatement: ResponseConfig
    segment_change: ResponseConfig
    new_entity: ResponseConfig


class ConfidenceConfig(AraModel):
    """When a section's evidence counts as low-confidence."""

    penalty_floor: float = Field(ge=0.0, le=1.0)
    low_share: float = Field(gt=0.0, le=1.0)


class ReflectionConfig(AraModel):
    """The self-reflection pass (source A7.2) and its bounds."""

    enabled: bool
    max_extra_steps: int = Field(ge=0, le=5)
    min_calls_remaining: int = Field(ge=0)
    min_steps_remaining: int = Field(ge=0)
    max_output_tokens: int = Field(ge=100, le=4000)


class TemporalConfig(AraModel):
    """The end-of-run re-check for time-sensitive queries (FR-010)."""

    enabled: bool
    volatile_tools: tuple[str, ...]
    min_age_seconds: int = Field(ge=0)
    max_refreshes: int = Field(ge=0, le=10)


class GapConfig(AraModel):
    """``gap.yaml``."""

    version: int
    signals: SignalConfig
    responses: ResponsesConfig
    confidence: ConfidenceConfig
    reflection: ReflectionConfig
    temporal: TemporalConfig


def load_gap_config(config_dir: Path | None = None) -> GapConfig:
    """Load and validate ``gap.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / "gap.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path.name}: {exc}", context={"path": str(path)}) from exc
    try:
        return GapConfig.model_validate(raw)
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
        raise ConfigError(
            f"{path.name} is invalid: {exc.error_count()} error(s): {detail}",
            context={"path": str(path)},
        ) from exc
