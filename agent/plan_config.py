"""Typed loader for ``config/planning.yaml`` (P23; PRD §16, §20).

Validation is strict because the file decides which tools a fallback plan uses and which lint rules
fire: a recipe that names a tool the manifest does not declare, or depends on a step that does not
come before it, is a startup error and not a bad plan at 2 a.m.
"""

from __future__ import annotations

from pathlib import Path
from string import Formatter
from typing import Literal, Self

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.enums import QueryType, ReportFormat, ReportSection
from tools.manifest import load_manifest
from tools.report_config import list_templates

__all__ = [
    "FillerStep",
    "LintConfig",
    "PlanningConfig",
    "RecipeStep",
    "TemplatePolicy",
    "load_planning_config",
]


class TemplatePolicy(AraModel):
    """Which template a request is planned against."""

    by_query_type: dict[QueryType, str]
    by_format: dict[ReportFormat, str]


class LintConfig(AraModel):
    """Thresholds and vocabularies of the PRD §20 lint rules."""

    structured_numeric_keywords: tuple[str, ...]
    structured_tools: tuple[str, ...]
    web_tools: tuple[str, ...]
    single_metric_phrases: tuple[str, ...]
    verification_tools: tuple[str, ...]
    web_overreliance_share: float = Field(gt=0.0, le=1.0)
    near_duplicate_similarity: float = Field(gt=0.0, le=1.0)
    min_candidates: int = Field(ge=1, le=5)


class RecipeStep(AraModel):
    """One step of a default plan, before it is expanded per company."""

    id: str = Field(min_length=1, max_length=20, pattern=r"^[a-z_]+$")
    scope: Literal["per_entity", "once"]
    objective: str = Field(min_length=1, max_length=400)
    tools: tuple[str, ...] = Field(min_length=1)
    expected: str = Field(min_length=1, max_length=300)
    success: str = Field(min_length=1, max_length=300)
    priority: int = Field(ge=1, le=5)
    calls: int = Field(ge=1, le=10)
    sections: tuple[ReportSection, ...] = ()
    after: tuple[str, ...] = ()
    rationale: str | None = Field(default=None, max_length=300)
    without_companies: bool = False
    """Used only when the request resolved no company (the stand-in for a per-company step)."""

    @model_validator(mode="after")
    def _placeholders(self) -> Self:
        """Only ``{company}`` may appear in the objective, and only in a per-company step."""
        names = {n for _, n, _, _ in Formatter().parse(self.objective) if n}
        if names - {"company"}:
            raise ValueError(
                f"recipe {self.id}: unknown placeholder(s) {sorted(names - {'company'})}"
            )
        if "company" in names and self.scope != "per_entity":
            raise ValueError(f"recipe {self.id}: {{company}} in a step that runs once")
        return self


class FillerStep(AraModel):
    """A generic step added when a template requires a section no recipe step produces."""

    scope: Literal["per_entity", "once"]
    objective: str = Field(min_length=1, max_length=400)
    tools: tuple[str, ...] = Field(min_length=1)
    expected: str = Field(min_length=1, max_length=300)
    success: str = Field(min_length=1, max_length=300)
    priority: int = Field(ge=1, le=5)
    calls: int = Field(ge=1, le=10)
    after_sections: tuple[ReportSection, ...] = ()
    rationale: str | None = Field(default=None, max_length=300)


class TokenEstimate(AraModel):
    """What a plan is expected to cost in LLM tokens, so it can be fitted to the allowance (P47).

    Measured on the live runs of Challenges 5 and 6: planning and synthesis took about 15,000
    tokens and each executed step about 13,000 (three reasoning iterations over tool output).
    """

    per_step: int = Field(default=13000, ge=1)
    overhead: int = Field(default=15000, ge=0)
    free_tools: tuple[str, ...] = ()
    """Tools whose steps run without the model (a memory-only recall step): no tokens."""


class EntityCoverage(AraModel):
    """Templates whose plan must give every company in scope its own financial-analysis step."""

    templates: tuple[str, ...] = ()
    max_companies_per_step: int = Field(default=2, ge=1, le=6)
    exempt_prefixes: tuple[str, ...] = ()
    """Step-id prefixes of gap-checker steps (one confirmation call, not a per-company study)."""


class PlanningConfig(AraModel):
    """``planning.yaml``."""

    version: int
    templates: TemplatePolicy
    report_composed: tuple[ReportSection, ...]
    section_producers: dict[ReportSection, tuple[str, ...]]
    lint: LintConfig
    entity_coverage: EntityCoverage = EntityCoverage()
    token_estimate: TokenEstimate = TokenEstimate()
    report_tool: str
    max_entities: int = Field(ge=1, le=20)
    recipes: dict[QueryType, tuple[RecipeStep, ...]]
    fillers: dict[ReportSection, FillerStep]

    @model_validator(mode="after")
    def _check(self) -> Self:
        """Tools and templates exist; every query type has a recipe whose ``after`` is earlier."""
        known_tools = set(load_manifest().names)
        named: set[str] = {self.report_tool}
        for tools in self.section_producers.values():
            named |= set(tools)
        for field in (
            self.lint.structured_tools,
            self.lint.web_tools,
            self.lint.verification_tools,
        ):
            named |= set(field)
        for steps in self.recipes.values():
            for step in steps:
                named |= set(step.tools)
        for section, filler in self.fillers.items():
            named |= set(filler.tools)
            producers = set(self.section_producers.get(section, ()))
            if not producers & set(filler.tools):
                raise ValueError(f"filler for {section.value} uses no tool that can produce it")
        unknown = sorted(named - known_tools)
        if unknown:
            raise ValueError(f"planning.yaml names tools the manifest does not declare: {unknown}")
        templates = set(list_templates())
        used = {*self.templates.by_query_type.values(), *self.templates.by_format.values()}
        if used - templates:
            raise ValueError(f"unknown report templates: {sorted(used - templates)}")
        missing = sorted(t.value for t in set(QueryType) - set(self.recipes))
        if missing or set(QueryType) - set(self.templates.by_query_type):
            raise ValueError(f"every query type needs a recipe and a template; missing {missing}")
        for qtype, steps in self.recipes.items():
            seen: list[str] = []
            for step in steps:
                if step.id in seen:
                    raise ValueError(f"recipe {qtype.value}: duplicate id {step.id!r}")
                bad = [a for a in step.after if a not in seen]
                if bad:
                    raise ValueError(
                        f"recipe {qtype.value}/{step.id}: after {bad} must name earlier steps"
                    )
                seen.append(step.id)
        return self


def load_planning_config(config_dir: Path | None = None) -> PlanningConfig:
    """Load and validate ``planning.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / "planning.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path.name}: {exc}", context={"path": str(path)}) from exc
    try:
        return PlanningConfig.model_validate(raw)
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
        raise ConfigError(
            f"{path.name} is invalid: {exc.error_count()} error(s): {detail}",
            context={"path": str(path)},
        ) from exc
