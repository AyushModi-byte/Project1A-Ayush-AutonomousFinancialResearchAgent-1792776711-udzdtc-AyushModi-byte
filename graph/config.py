"""Typed loader for ``config/graph.yaml`` (P25; Blueprint §2)."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import Field, ValidationError

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = [
    "CheckpointConfig",
    "GraphConfig",
    "OutputConfig",
    "RoutingConfig",
    "load_graph_config",
]


class RoutingConfig(AraModel):
    """Bounds on every cycle in the graph."""

    max_replans: int = Field(ge=0, le=10)
    max_plan_repairs: int = Field(ge=0, le=5)
    max_corrections: int = Field(ge=0, le=5)
    recursion_limit: int = Field(ge=50, le=5000)


class CheckpointConfig(AraModel):
    """Where the SQLite checkpoint lives, relative to the output directory."""

    filename: str = Field(min_length=1)


class OutputConfig(AraModel):
    """File names written into the output directory."""

    summary_filename: str = Field(min_length=1)
    state_filename: str = Field(min_length=1)
    report_filename: str = Field(min_length=1)
    trace_filename: str = Field(min_length=1)


class GraphConfig(AraModel):
    """``graph.yaml``."""

    version: int
    routing: RoutingConfig
    checkpoint: CheckpointConfig
    output: OutputConfig


def load_graph_config(config_dir: Path | None = None) -> GraphConfig:
    """Load and validate ``graph.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / "graph.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path.name}: {exc}", context={"path": str(path)}) from exc
    try:
        return GraphConfig.model_validate(raw)
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
        raise ConfigError(
            f"{path.name} is invalid: {exc.error_count()} error(s): {detail}",
            context={"path": str(path)},
        ) from exc
