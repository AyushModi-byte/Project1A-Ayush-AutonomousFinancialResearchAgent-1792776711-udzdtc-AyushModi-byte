"""``evaluation/metric_config.yaml`` and the report policy the engines read (P39)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = ["Formatting", "MetricConfig", "load_metric_config"]

CONFIG_FILE: Final[str] = "metric_config.yaml"


class Formatting(AraModel):
    """CS-4's check settings."""

    figure_sections: tuple[str, ...]
    disclaimer_phrase: str = Field(min_length=3)
    legend_phrase: str = Field(min_length=3)


class MetricConfig(AraModel):
    """The engines' settings, plus the report policy they compare a report with."""

    version: int
    source_types: dict[str, tuple[str, ...]]
    local_tools: tuple[str, ...]
    figure_relative_slack: float = Field(ge=0, lt=0.1)
    refetch_sample: int = Field(ge=0, le=100)
    support_overlap: float = Field(gt=0, le=1)
    risk_overlap: float = Field(gt=0, le=1)
    risk_cues: tuple[str, ...] = Field(min_length=1)
    risk_doc_types: tuple[str, ...] = Field(min_length=1)
    risk_section: str
    contradiction_tolerance: float = Field(gt=0, lt=1)
    rising_words: tuple[str, ...] = Field(min_length=1)
    falling_words: tuple[str, ...] = Field(min_length=1)
    formatting: Formatting
    words_per_page: int = Field(default=500, ge=100)
    headings: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _one_type_per_document(self) -> MetricConfig:
        seen: dict[str, str] = {}
        for source_type, docs in self.source_types.items():
            for doc in docs:
                if doc in seen:
                    raise ValueError(
                        f"document type {doc!r} is under {seen[doc]} and {source_type}"
                    )
                seen[doc] = source_type
        return self

    def source_type_of(self, doc_type: str) -> str:
        """Return the source type of ``doc_type``, or ``other``."""
        for source_type, docs in self.source_types.items():
            if doc_type in docs:
                return source_type
        return "other"


def load_metric_config(path: Path | None = None, report_policy: Path | None = None) -> MetricConfig:
    """Load the settings; the heading texts and words per page come from ``config/report.yaml``.

    Raises:
        ara.errors.ConfigError: A file is missing, unreadable or invalid.
    """
    target = path or project_root() / "evaluation" / CONFIG_FILE
    policy = report_policy or project_root() / "config" / "report.yaml"
    try:
        raw: dict[str, Any] = yaml.safe_load(target.read_text(encoding="utf-8"))
        rules: dict[str, Any] = yaml.safe_load(policy.read_text(encoding="utf-8"))
        raw["words_per_page"] = rules["words_per_page"]
        raw["headings"] = rules["headings"]
        return MetricConfig.model_validate(raw)
    except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
        raise ConfigError(f"cannot read {target}: {exc}", context={"file": CONFIG_FILE}) from exc
    except (ValidationError, ValueError) as exc:
        raise ConfigError(
            f"{target.name} is invalid: {str(exc)[:500]}", context={"file": CONFIG_FILE}
        ) from exc
