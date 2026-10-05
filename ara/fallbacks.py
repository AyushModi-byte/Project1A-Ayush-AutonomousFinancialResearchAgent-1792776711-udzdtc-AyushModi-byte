"""Fallback chains and the confidence each step costs (``config/fallbacks.yaml``; PRD §52).

A fallback is disclosed, never silent, and costs confidence by a configured penalty
(``ToolResult.confidence_penalty``). This module only reads and validates the configuration; the
tool that walks a chain decides when a step applies. The penalties are policy defaults awaiting
calibration (TD-049), and the file says so.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import Field, ValidationError

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = ["FallbackStep", "FallbacksConfig", "load_fallbacks"]


class FallbackStep(AraModel):
    """One step of a chain: the confidence it costs and what it is."""

    penalty: float = Field(ge=0.0, le=1.0)
    note: str = Field(min_length=1)


class FallbacksConfig(AraModel):
    """``config/fallbacks.yaml``."""

    version: int
    chains: dict[str, dict[str, FallbackStep]] = Field(min_length=1)

    def penalty(self, chain: str, step: str) -> float:
        """Return the confidence penalty of ``step`` in ``chain``.

        Raises:
            ara.errors.ConfigError: The chain or step is not configured. A fallback with no
                configured penalty would silently cost nothing, which is the error to prevent.
        """
        found = self.chains.get(chain)
        if found is None or step not in found:
            raise ConfigError(
                f"config/fallbacks.yaml has no penalty for step {step!r} of chain {chain!r}",
                context={"chain": chain, "step": step},
            )
        return found[step].penalty


def load_fallbacks(path: Path | None = None) -> FallbacksConfig:
    """Load and validate ``config/fallbacks.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    target = path or project_root() / "config" / "fallbacks.yaml"
    try:
        document = yaml.safe_load(target.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(
            f"cannot read the fallback configuration at {target}: {exc}",
            context={"path": str(target)},
        ) from exc
    try:
        return FallbacksConfig.model_validate(document)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise ConfigError(
            f"{target} is invalid at {where}: {first['msg']}", context={"path": str(target)}
        ) from exc
