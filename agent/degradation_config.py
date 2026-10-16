"""``config/degradation.yaml``: gap texts, suggestions and the caveat rule (P36; PRD §54)."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.enums import ReportSection

__all__ = ["DegradationConfig", "GapText", "GapType", "load_degradation_config"]

DEGRADATION_FILE: Final[str] = "degradation.yaml"


class GapType(StrEnum):
    """Why a section could not be completed, from what the run recorded."""

    NOT_PLANNED = "not_planned"
    DEPENDENCY = "dependency"
    BUDGET_STOPPED = "budget_stopped"
    CIRCUIT_OPEN = "circuit_open"
    QUOTA_EXHAUSTED = "quota_exhausted"
    TOOL_UNAVAILABLE = "tool_unavailable"
    ALL_TOOLS_FAILED = "all_tools_failed"
    NO_DATA_FOUND = "no_data_found"
    NO_TOOL_CALLED = "no_tool_called"
    PARTIAL_DATA = "partial_data"
    NOTHING_GATHERED = "nothing_gathered"


class GapText(AraModel):
    """What the reader is told about one kind of gap."""

    cause: str = Field(min_length=1, max_length=400)
    impact: str = Field(min_length=1, max_length=400)
    suggestion: str = Field(min_length=1, max_length=400)
    confidence_delta: float = Field(le=0.0, ge=-1.0)


class DegradationConfig(AraModel):
    """``config/degradation.yaml``."""

    version: int
    gap_types: dict[GapType, GapText]
    alternatives: dict[str, str] = Field(default_factory=dict)
    critical_sections: tuple[ReportSection, ...]
    never_gaps: tuple[ReportSection, ...] = ()
    banner: str = Field(min_length=1)
    caveat: str = Field(min_length=1)
    max_report_confidence_delta: float = Field(le=0.0, ge=-1.0)
    drafter_rule: str = Field(min_length=1)

    @model_validator(mode="after")
    def _every_gap_type_has_text(self) -> DegradationConfig:
        missing = sorted(t.value for t in GapType if t not in self.gap_types)
        if missing:
            raise ValueError(f"gap_types has no text for {missing}")
        return self


def load_degradation_config(config_dir: Path | None = None) -> DegradationConfig:
    """Load and validate ``config/degradation.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / DEGRADATION_FILE
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        return DegradationConfig.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"file": DEGRADATION_FILE}) from exc
    except (ValidationError, ValueError) as exc:
        raise ConfigError(
            f"{path.name} is invalid: {str(exc)[:400]}", context={"file": DEGRADATION_FILE}
        ) from exc
