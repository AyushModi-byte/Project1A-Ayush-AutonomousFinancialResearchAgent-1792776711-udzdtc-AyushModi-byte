"""Typed loader for ``config/executor.yaml`` (P24; PRD §17, §56, §57)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import Field, ValidationError

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = ["ExecutorConfig", "GuardConfig", "LoopConfig", "load_executor_config"]


class LoopConfig(AraModel):
    """The ReAct loop's bounds."""

    max_iterations: int = Field(ge=1, le=10)
    repair_attempts: int = Field(ge=0, le=3)
    observation_max_chars: int = Field(ge=200, le=10_000)
    history_observations: int = Field(ge=0, le=10)


class GuardConfig(AraModel):
    """Thresholds of the loop guards."""

    duplicate_replan_after: int = Field(ge=1, le=10)
    premature_finish_rejections: int = Field(ge=0, le=5)


class ExecutorConfig(AraModel):
    """``executor.yaml``."""

    version: int
    loop: LoopConfig
    guards: GuardConfig
    report_tool: str = Field(min_length=1)


def load_executor_config(config_dir: Path | None = None) -> ExecutorConfig:
    """Load and validate ``executor.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / "executor.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path.name}: {exc}", context={"path": str(path)}) from exc
    try:
        return ExecutorConfig.model_validate(raw)
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
        raise ConfigError(
            f"{path.name} is invalid: {exc.error_count()} error(s): {detail}",
            context={"path": str(path)},
        ) from exc
