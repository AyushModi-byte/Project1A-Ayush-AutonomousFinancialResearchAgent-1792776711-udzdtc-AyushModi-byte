"""Typed loaders for the disambiguation policy files (P22; PRD §15, FR-003, FR-009).

Three reviewed YAML files, three loaders:

* ``config/disambiguation.yaml`` - thresholds and edge-case numbers;
* ``config/disambiguation_defaults.yaml`` - the default assumption packs;
* ``config/reference_facts.yaml`` - the verified historical facts.

Validation is strict because these files decide whether a person is interrupted: a pack whose
probabilities do not sum to 1, whose primary reading does not exist, or that names a tool the
registry does not have, is a startup error and not a wrong answer later.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Self, TypeVar

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from tools.manifest import load_manifest

__all__ = [
    "AssumptionSpec",
    "ConfidenceCaps",
    "DecisionConfig",
    "DefaultsConfig",
    "DisambiguationConfig",
    "EdgeCaseConfig",
    "EntityPack",
    "Pack",
    "PackTriggers",
    "ReadingSpec",
    "ReferenceFact",
    "ReferenceFacts",
    "load_defaults",
    "load_disambiguation_config",
    "load_reference_facts",
]

#: The PRD §15 dimensions, plus the two the analyzer names.
_ModelT = TypeVar("_ModelT", bound=AraModel)

DIMENSIONS = frozenset(
    {
        "entity_set",
        "geography",
        "time_window",
        "metric_focus",
        "audience",
        "entity_identifier",
        "entity_interpretation",
    }
)


class DivergenceConfig(AraModel):
    """When two readings differ enough to be a real fork."""

    tool_distance: float = Field(gt=0.0, le=1.0)
    entity_distance: float = Field(gt=0.0, le=1.0)
    min_probability: float = Field(ge=0.0, lt=0.5)


class DecisionConfig(AraModel):
    """The ask-or-assume rule's numbers."""

    ask_ambiguity: float = Field(gt=0.0, le=1.0)
    dominance: float = Field(gt=0.0, le=1.0)
    divergence: DivergenceConfig
    max_options: int = Field(ge=2, le=6)


class ConfidenceCaps(AraModel):
    """Report-confidence ceilings per edge case."""

    private_company: float = Field(gt=0.0, le=1.0)
    recent_ipo: float = Field(gt=0.0, le=1.0)
    insufficient_history: float = Field(gt=0.0, le=1.0)
    incomplete_data: float = Field(gt=0.0, le=1.0)
    rapid_change: float = Field(gt=0.0, le=1.0)


class _PrivatePolicy(AraModel):
    exclude_tools: tuple[str, ...]
    prefer_tools: tuple[str, ...]


class _IpoPolicy(AraModel):
    prefer_forms: tuple[str, ...]
    exempt_metrics: tuple[str, ...]


class _HistoryPolicy(AraModel):
    exempt_metrics: tuple[str, ...]


class _ChangePolicy(AraModel):
    recheck_tools: tuple[str, ...]


class EdgeCaseConfig(AraModel):
    """Numbers and tool lists of the edge-case handlers."""

    min_history_years: float = Field(gt=0.0)
    recent_ipo_months: float = Field(gt=0.0)
    private_company: _PrivatePolicy
    recent_ipo: _IpoPolicy
    insufficient_history: _HistoryPolicy
    rapid_change: _ChangePolicy


class DisambiguationConfig(AraModel):
    """``disambiguation.yaml``."""

    version: int
    decision: DecisionConfig
    confidence_caps: ConfidenceCaps
    edge_cases: EdgeCaseConfig

    @model_validator(mode="after")
    def _tools_exist(self) -> Self:
        """Every tool id named must be in the tool manifest."""
        edge = self.edge_cases
        named = {
            *edge.private_company.exclude_tools,
            *edge.private_company.prefer_tools,
            *edge.rapid_change.recheck_tools,
        }
        _check_tools(named, "disambiguation.yaml")
        return self


def _check_tools(named: set[str], where: str) -> None:
    """Raise when a tool id is not declared in the tool manifest."""
    unknown = sorted(named - set(load_manifest().names))
    if unknown:
        raise ValueError(f"{where} names tools the manifest does not declare: {unknown}")


class ReadingSpec(AraModel):
    """One reading a vague request can have."""

    id: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=200)
    probability: float = Field(gt=0.0, le=1.0)
    companies: tuple[str, ...] = ()
    segments: tuple[str, ...] = ()
    sectors: tuple[str, ...] = ()
    indices: tuple[str, ...] = ()
    tools: tuple[str, ...] = Field(min_length=1)
    note: str = Field(min_length=1, max_length=400)


class AssumptionSpec(AraModel):
    """An assumption made if the system proceeds."""

    dimension: str
    chosen: str = Field(min_length=1, max_length=500)
    alternatives: tuple[str, ...] = ()
    rationale: str = Field(min_length=1, max_length=1000)
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _known_dimension(self) -> Self:
        """A dimension must be one the rest of the system understands."""
        if self.dimension not in DIMENSIONS:
            raise ValueError(
                f"unknown dimension {self.dimension!r}; expected one of {sorted(DIMENSIONS)}"
            )
        return self


class _DimensionDefault(AraModel):
    chosen: str = Field(min_length=1, max_length=500)
    alternatives: tuple[str, ...] = ()
    rationale: str = Field(min_length=1, max_length=1000)
    confidence: float = Field(ge=0.0, le=1.0)


class PackTriggers(AraModel):
    """What makes a pack apply: a sector, an index, or a phrase in the request."""

    sectors: tuple[str, ...] = ()
    indices: tuple[str, ...] = ()
    phrases: tuple[str, ...] = ()


class _PackBase(AraModel):
    title: str
    primary: str
    interpretations: tuple[ReadingSpec, ...] = Field(min_length=2)
    assumptions: tuple[AssumptionSpec, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_readings(self) -> Self:
        """Probabilities sum to 1, ids are unique, the primary exists and is the likeliest."""
        total = sum(r.probability for r in self.interpretations)
        if abs(total - 1.0) > 0.011:
            raise ValueError(f"pack {self.title!r}: probabilities sum to {total:.3f}, not 1")
        ids = [r.id for r in self.interpretations]
        if len(set(ids)) != len(ids):
            raise ValueError(f"pack {self.title!r}: duplicate reading ids")
        if self.primary not in ids:
            raise ValueError(f"pack {self.title!r}: primary {self.primary!r} is not a reading")
        top = max(self.interpretations, key=lambda r: r.probability)
        if top.id != self.primary:
            raise ValueError(
                f"pack {self.title!r}: primary {self.primary!r} is not the likeliest reading"
            )
        _check_tools({t for r in self.interpretations for t in r.tools}, f"pack {self.title!r}")
        return self


class Pack(_PackBase):
    """A pack triggered by a sector, index or phrase."""

    id: str
    triggers: PackTriggers


class EntityPack(_PackBase):
    """A pack for a bare company name with several meanings."""

    key: str


class DefaultsConfig(AraModel):
    """``disambiguation_defaults.yaml``."""

    version: int
    dimension_defaults: dict[str, _DimensionDefault]
    no_subject: _DimensionDefault
    packs: tuple[Pack, ...]
    entity_packs: tuple[EntityPack, ...]

    @model_validator(mode="after")
    def _check(self) -> Self:
        """Dimension defaults use known dimensions; pack ids and keys are unique."""
        unknown = sorted(set(self.dimension_defaults) - DIMENSIONS)
        if unknown:
            raise ValueError(f"dimension_defaults has unknown dimensions {unknown}")
        ids = [p.id for p in self.packs]
        keys = [p.key for p in self.entity_packs]
        if len(set(ids)) != len(ids) or len(set(keys)) != len(keys):
            raise ValueError("pack ids and entity-pack keys must be unique")
        return self


class ReferenceFact(AraModel):
    """A historical fact with the primary source it was checked against."""

    id: str = Field(min_length=1, max_length=60)
    subject: str
    statement: str = Field(min_length=1, max_length=500)
    event_date: date
    source_url: str = Field(pattern=r"^https://\S+$")
    verified_on: date
    audit_ref: str = Field(min_length=1)
    keywords: tuple[str, ...] = Field(min_length=1)


class ReferenceFacts(AraModel):
    """``reference_facts.yaml``."""

    version: int
    facts: tuple[ReferenceFact, ...]

    @model_validator(mode="after")
    def _unique(self) -> Self:
        """Fact ids are unique."""
        ids = [f.id for f in self.facts]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate reference fact ids")
        return self

    def get(self, fact_id: str) -> ReferenceFact:
        """Return a fact by id.

        Raises:
            KeyError: No such fact.
        """
        for fact in self.facts:
            if fact.id == fact_id:
                return fact
        raise KeyError(fact_id)


def _load(model: type[_ModelT], filename: str, config_dir: Path | None) -> _ModelT:
    """Read and validate one YAML file."""
    path = (config_dir or project_root() / "config") / filename
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {filename}: {exc}", context={"path": str(path)}) from exc
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
        raise ConfigError(
            f"{filename} is invalid: {exc.error_count()} error(s): {detail}",
            context={"path": str(path)},
        ) from exc


def load_disambiguation_config(config_dir: Path | None = None) -> DisambiguationConfig:
    """Load ``disambiguation.yaml``.

    Raises:
        ara.errors.ConfigError: Missing or invalid.
    """
    return _load(DisambiguationConfig, "disambiguation.yaml", config_dir)


def load_defaults(config_dir: Path | None = None) -> DefaultsConfig:
    """Load ``disambiguation_defaults.yaml``.

    Raises:
        ara.errors.ConfigError: Missing or invalid.
    """
    return _load(DefaultsConfig, "disambiguation_defaults.yaml", config_dir)


def load_reference_facts(config_dir: Path | None = None) -> ReferenceFacts:
    """Load ``reference_facts.yaml``.

    Raises:
        ara.errors.ConfigError: Missing or invalid.
    """
    return _load(ReferenceFacts, "reference_facts.yaml", config_dir)
