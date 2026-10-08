"""Typed loader for ``config/query_analysis.yaml`` (P21; PRD §14, §15, FR-002, FR-007, FR-010).

The deterministic half of the query analyzer is policy, not logic: which phrases suggest an
earnings request, how much each ambiguity cause weighs, how a shorter deliverable scales a budget.
It lives in reviewed YAML and is validated here, so a typo in a section name or a missing query
type is a startup error rather than a silent mis-classification.
"""

from __future__ import annotations

from pathlib import Path
from typing import Self

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.enums import QueryType, ReportFormat, ReportSection, Stakeholder, Urgency

__all__ = [
    "AmbiguityConfig",
    "ComplexityConfig",
    "IntakeConfig",
    "NamedTerms",
    "QueryAnalysisConfig",
    "SegmentDef",
    "TemporalConfig",
    "TypeCue",
    "load_query_analysis_config",
]


class TypeCue(AraModel):
    """Phrases that suggest one query type."""

    type: QueryType
    phrases: tuple[str, ...] = Field(min_length=1)


class NamedTerms(AraModel):
    """A sector or index and the phrases that denote it."""

    name: str = Field(min_length=1)
    terms: tuple[str, ...] = Field(min_length=1)


class SegmentDef(NamedTerms):
    """A business segment, and the alias of the company that reports it."""

    parent: str = Field(min_length=1)


class ComplexityConfig(AraModel):
    """Rule-based complexity (1-5)."""

    base: dict[QueryType, int]
    extra_companies_after: int = Field(ge=1)
    extra_company_bonus: int = Field(ge=0, le=2)
    llm_tolerance: int = Field(ge=0, le=4)

    @model_validator(mode="after")
    def _check(self) -> Self:
        """Every type needs a base in 1-5."""
        missing = sorted(set(QueryType) - set(self.base))
        if missing:
            raise ValueError(f"complexity.base lacks query types {missing}")
        if any(not 1 <= value <= 5 for value in self.base.values()):
            raise ValueError("complexity.base values must be within 1-5")
        return self


class TemporalConfig(AraModel):
    """Weighted cue lists of the temporal-sensitivity detector (FR-010)."""

    threshold: float = Field(gt=0.0)
    strong_weight: float = Field(gt=0.0)
    weak_weight: float = Field(gt=0.0)
    strong: dict[str, tuple[str, ...]]
    weak: dict[str, tuple[str, ...]]

    @model_validator(mode="after")
    def _check(self) -> Self:
        """A signal name belongs to exactly one list, or its weight would be ambiguous."""
        clash = sorted(set(self.strong) & set(self.weak))
        if clash:
            raise ValueError(f"temporal signals in both strong and weak lists: {clash}")
        return self


class AmbiguityConfig(AraModel):
    """Weights of the rule-based ambiguity score."""

    weights: dict[str, float]
    time_window_types: tuple[QueryType, ...]
    llm_headroom: float = Field(ge=0.0, le=1.0)
    ambiguous_from: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check(self) -> Self:
        """The six causes the scorer reads must all be present and within 0-1."""
        required = {
            "no_comparable_entity",
            "sector_or_index_only",
            "vague_scope",
            "multi_meaning",
            "no_time_window",
            "unresolved_company",
        }
        if set(self.weights) != required:
            raise ValueError(f"ambiguity.weights must be exactly {sorted(required)}")
        if any(not 0.0 <= value <= 1.0 for value in self.weights.values()):
            raise ValueError("ambiguity weights must be within 0-1")
        return self


class IntakeConfig(AraModel):
    """Depth scaling of budgets by query type, format and urgency (FR-007)."""

    report_type: dict[QueryType, str]
    format_factor: dict[ReportFormat, float]
    urgency_factor: dict[Urgency, float]
    min_logical_calls: int = Field(ge=1)
    min_tokens: int = Field(ge=1)
    stakeholder_default_format: dict[Stakeholder, ReportFormat]

    @model_validator(mode="after")
    def _check(self) -> Self:
        """Every type, format and urgency needs an entry; factors must be in (0, 1]."""
        for name, got, want in (
            ("report_type", set(self.report_type), set(QueryType)),
            ("format_factor", set(self.format_factor), set(ReportFormat)),
            ("urgency_factor", set(self.urgency_factor), set(Urgency)),
        ):
            if got != want:
                raise ValueError(f"intake.{name} must cover exactly {sorted(map(str, want))}")
        factors = [*self.format_factor.values(), *self.urgency_factor.values()]
        if any(not 0.0 < value <= 1.0 for value in factors):
            raise ValueError("depth factors must be within (0, 1]: scaling only ever reduces")
        return self


class QueryAnalysisConfig(AraModel):
    """The whole query-analysis policy."""

    version: int
    type_cues: tuple[TypeCue, ...]
    vague_scope_phrases: tuple[str, ...]
    complexity: ComplexityConfig
    aliases: dict[str, str]
    segments: tuple[SegmentDef, ...]
    sectors: tuple[NamedTerms, ...]
    indices: tuple[NamedTerms, ...]
    multi_meaning: dict[str, tuple[str, ...]]
    name_stopwords: tuple[str, ...]
    legal_suffixes: tuple[str, ...]
    temporal: TemporalConfig
    ambiguity: AmbiguityConfig
    metrics: dict[str, tuple[str, ...]]
    default_sections: dict[QueryType, tuple[ReportSection, ...]]
    section_cues: dict[ReportSection, tuple[str, ...]]
    intake: IntakeConfig

    @model_validator(mode="after")
    def _check(self) -> Self:
        """Every query type has default sections."""
        missing = sorted(set(QueryType) - set(self.default_sections))
        if missing:
            raise ValueError(f"default_sections lacks query types {missing}")
        return self


def load_query_analysis_config(config_dir: Path | None = None) -> QueryAnalysisConfig:
    """Load and validate ``query_analysis.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, is not YAML, or fails validation.
    """
    path = (config_dir or project_root() / "config") / "query_analysis.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path.name}: {exc}", context={"path": str(path)}) from exc
    try:
        return QueryAnalysisConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(
            f"{path.name} is invalid: {exc.error_count()} error(s): "
            + "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5]),
            context={"path": str(path)},
        ) from exc
