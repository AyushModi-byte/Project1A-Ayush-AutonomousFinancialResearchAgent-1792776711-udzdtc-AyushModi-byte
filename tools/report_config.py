"""Templates and rendering policy for ``report_generator`` (T10; docs/report_templates.md).

A template is data (``tools/templates/<id>.yaml``): an ordered list of sections, each required or
optional, and the page target. The required list is what CO-1 (section coverage) measures, so it is
validated here: unknown sections, a repeated section, a template missing the auto-generated
sections, or an optional section that the full report lacks are :class:`~ara.errors.ConfigError`
at load time, not a report with a hole in it.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Final

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.enums import ReportSection

__all__ = [
    "AUTO_SECTIONS",
    "RUN_RECORD_SECTIONS",
    "ReportPolicy",
    "ReportTemplate",
    "TemplateSection",
    "list_templates",
    "load_policy",
    "load_template",
]

#: Sections the renderer writes from run state; a caller may not supply their content.
AUTO_SECTIONS: Final[frozenset[ReportSection]] = frozenset(
    {
        ReportSection.DATA_LIMITATIONS,
        ReportSection.SOURCES,
        ReportSection.CONFIDENCE_AND_VERIFICATION,
    }
)
#: Sections that describe the run (its scope and method). A caller may supply them as drafted
#: blocks, or as a verbatim ``run_records`` text written by code from recorded state (P37).
RUN_RECORD_SECTIONS: Final[frozenset[ReportSection]] = frozenset(
    {ReportSection.SCOPE_AND_ASSUMPTIONS, ReportSection.RESEARCH_METHODOLOGY}
)
_TEMPLATE_DIR: Final = Path(__file__).parent / "templates"


class TemplateSection(AraModel):
    """One slot of a template."""

    section: ReportSection
    required: bool


class ReportTemplate(AraModel):
    """``tools/templates/<id>.yaml``."""

    id: str = Field(pattern=r"^[a-z_]+$")
    title: str
    description: str
    min_pages: int = Field(ge=1)
    max_pages: int = Field(ge=1)
    sections: tuple[TemplateSection, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> ReportTemplate:
        names = [s.section for s in self.sections]
        if len(set(names)) != len(names):
            raise ValueError(f"template {self.id} lists a section twice")
        if self.min_pages > self.max_pages:
            raise ValueError(f"template {self.id}: min_pages exceeds max_pages")
        order = list(ReportSection)
        if names != sorted(names, key=order.index):
            raise ValueError(f"template {self.id}: sections are not in PRD section 44 order")
        missing = AUTO_SECTIONS - set(names)
        if missing:
            raise ValueError(
                f"template {self.id} omits {sorted(s.value for s in missing)}: every report "
                "carries its limitations, sources and verification notes"
            )
        optional_auto = [
            s.section.value for s in self.sections if s.section in AUTO_SECTIONS and not s.required
        ]
        if optional_auto:
            raise ValueError(f"template {self.id}: {optional_auto} must be required")
        return self

    @property
    def required_sections(self) -> tuple[ReportSection, ...]:
        """The sections CO-1 measures, in order."""
        return tuple(s.section for s in self.sections if s.required)

    @property
    def section_names(self) -> tuple[ReportSection, ...]:
        """Every section the template renders when present, in order."""
        return tuple(s.section for s in self.sections)


class _Chart(AraModel):
    width_in: float = Field(gt=0)
    height_in: float = Field(gt=0)
    dpi: int = Field(ge=50, le=400)
    palette: tuple[str, ...] = Field(min_length=1)


class ReportPolicy(AraModel):
    """``config/report.yaml``."""

    version: int
    words_per_page: int = Field(ge=100)
    truncatable_from_priority: int = Field(ge=2, le=5)
    low_confidence_below: Decimal = Field(ge=0, le=1)
    disclaimer: str = Field(min_length=20)
    headings: dict[ReportSection, str]
    chart: _Chart

    @model_validator(mode="after")
    def _every_section_has_a_heading(self) -> ReportPolicy:
        missing = set(ReportSection) - set(self.headings)
        if missing:
            raise ValueError(f"no heading for {sorted(s.value for s in missing)}")
        if "advice" not in self.disclaimer.lower() or "not" not in self.disclaimer.lower():
            raise ValueError("the disclaimer must say the report is not investment advice")
        return self


def _read(path: Path) -> dict[str, object]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(
            f"cannot read the report configuration at {path}: {str(exc)[:300]}",
            context={"path": str(path)},
        ) from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must contain a mapping", context={"path": str(path)})
    return raw


def load_policy(path: Path | None = None) -> ReportPolicy:
    """Load and validate ``config/report.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    target = path or project_root() / "config" / "report.yaml"
    try:
        return ReportPolicy.model_validate(_read(target))
    except ValidationError as exc:
        raise ConfigError(
            f"invalid report policy at {target}: {str(exc)[:300]}", context={"path": str(target)}
        ) from exc


def list_templates(directory: Path | None = None) -> tuple[str, ...]:
    """Return the ids of the shipped templates, sorted."""
    return tuple(sorted(p.stem for p in (directory or _TEMPLATE_DIR).glob("*.yaml")))


def load_template(template_id: str, directory: Path | None = None) -> ReportTemplate:
    """Load and validate one template.

    Raises:
        ara.errors.ConfigError: Unknown id, unreadable file, or an invalid template.
    """
    folder = directory or _TEMPLATE_DIR
    path = folder / f"{template_id}.yaml"
    if not path.is_file():
        raise ConfigError(
            f"unknown report template {template_id!r}; "
            f"available: {', '.join(list_templates(folder))}",
            context={"template": template_id},
        )
    raw = _read(path)
    pages = raw.pop("target_pages", None)
    if not isinstance(pages, dict):
        raise ConfigError(f"{path} needs target_pages: {{min, max}}", context={"path": str(path)})
    raw["min_pages"], raw["max_pages"] = pages.get("min"), pages.get("max")
    try:
        template = ReportTemplate.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(
            f"invalid report template {path.name}: {str(exc)[:400]}", context={"path": str(path)}
        ) from exc
    if template.id != template_id:
        raise ConfigError(f"{path.name} declares id {template.id!r}", context={"path": str(path)})
    return template
