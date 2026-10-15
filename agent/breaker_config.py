"""``config/breaker.yaml``: the circuit breaker's thresholds (P35; PRD §53)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import Field, ValidationError

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = ["BreakerParams", "BreakerSettings", "CascadeConfig", "load_breaker_config"]

BREAKER_FILE: Final[str] = "breaker.yaml"


class BreakerParams(AraModel):
    """The thresholds in force for one tool."""

    consecutive_failures: int = Field(ge=1, le=50)
    window: int = Field(ge=2, le=200)
    failure_ratio: float = Field(gt=0.0, lt=1.0)
    cooldown_s: float = Field(gt=0.0, le=3600.0)
    probe_timeout_s: float = Field(gt=0.0, le=3600.0)


class _Override(AraModel):
    consecutive_failures: int | None = Field(default=None, ge=1, le=50)
    window: int | None = Field(default=None, ge=2, le=200)
    failure_ratio: float | None = Field(default=None, gt=0.0, lt=1.0)
    cooldown_s: float | None = Field(default=None, gt=0.0, le=3600.0)
    probe_timeout_s: float | None = Field(default=None, gt=0.0, le=3600.0)


class CascadeConfig(AraModel):
    """When many open circuits mean the environment, not one tool, is failing."""

    min_open_tools: int = Field(ge=2, le=12)


class BreakerSettings(AraModel):
    """``config/breaker.yaml``."""

    version: int
    defaults: BreakerParams
    overrides: dict[str, _Override] = Field(default_factory=dict)
    cascade: CascadeConfig

    def for_tool(self, tool: str) -> BreakerParams:
        """Return the thresholds for ``tool``: the defaults with its overrides applied."""
        chosen = self.overrides.get(tool)
        if chosen is None:
            return self.defaults
        patch = chosen.model_dump(exclude_none=True)
        return BreakerParams.model_validate({**self.defaults.model_dump(), **patch})


def load_breaker_config(config_dir: Path | None = None) -> BreakerSettings:
    """Load and validate ``config/breaker.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / BREAKER_FILE
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        return BreakerSettings.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"file": BREAKER_FILE}) from exc
    except (ValidationError, ValueError) as exc:
        raise ConfigError(
            f"{path.name} is invalid: {str(exc)[:400]}", context={"file": BREAKER_FILE}
        ) from exc
