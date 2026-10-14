"""Loading and validating the normalisation configuration files (P27).

Three hand-edited YAML files feed this package: ``config/metrics_registry.yaml``,
``config/entity_dictionary.yaml`` and ``config/normalization.yaml`` (the tier table has its own
loader in :mod:`synthesis.normalize.tiers`). A mistake in any of them changes what the agent
believes, so each is validated at load time into a Pydantic model and a problem is a
:class:`~ara.errors.ConfigError` naming the file, not a wrong value later in a run.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ara.config import project_root
from ara.errors import ConfigError

__all__ = ["ConfidenceConfig", "NormalizationConfig", "load_normalization_config", "read_yaml"]

NORMALIZATION_FILE: Final[str] = "normalization.yaml"


def read_yaml(name: str, config_dir: Path | None = None) -> dict[str, Any]:
    """Read ``config/<name>`` as a mapping.

    Raises:
        ara.errors.ConfigError: The file is missing, is not YAML, or is not a mapping.
    """
    path = (config_dir or project_root() / "config") / name
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"file": name}) from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML: {exc}", context={"file": name}) from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must hold a mapping at the top level", context={"file": name})
    return raw


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ConfidenceConfig(_Strict):
    """How sure each kind of extractor is of its own reading (not source reliability)."""

    structured: float = Field(ge=0.0, le=1.0)
    structured_derived: float = Field(ge=0.0, le=1.0)
    verbatim_text: float = Field(ge=0.0, le=1.0)
    rule_figure: float = Field(ge=0.0, le=1.0)
    llm_figure: float = Field(ge=0.0, le=1.0)
    sentiment: float = Field(ge=0.0, le=1.0)


class TextConfig(_Strict):
    """Limits on text-derived evidence."""

    snippet_max_chars: int = Field(ge=40, le=2000)
    figure_window_chars: int = Field(ge=40, le=1000)
    max_text_evidence_per_call: int = Field(ge=1, le=500)
    max_llm_chunks_per_call: int = Field(ge=0, le=50)
    llm_chunk_max_chars: int = Field(ge=200, le=20000)
    generic_modifiers: tuple[str, ...] = Field(min_length=1)
    scope_words: tuple[str, ...] = ()
    link_words: tuple[str, ...] = Field(min_length=1)


class UnitsConfig(_Strict):
    """Unit and scale policy."""

    scale_reference_tolerance: float = Field(gt=0.0, lt=0.5)


class NormalizationConfig(_Strict):
    """``config/normalization.yaml``."""

    version: int
    confidence: ConfidenceConfig
    text: TextConfig
    units: UnitsConfig


def load_normalization_config(config_dir: Path | None = None) -> NormalizationConfig:
    """Load and validate the normalisation policy.

    Raises:
        ara.errors.ConfigError: The file is missing or fails validation.
    """
    try:
        return NormalizationConfig.model_validate(read_yaml(NORMALIZATION_FILE, config_dir))
    except ValidationError as exc:
        raise ConfigError(
            f"config/{NORMALIZATION_FILE} is invalid: {exc}", context={"file": NORMALIZATION_FILE}
        ) from exc
