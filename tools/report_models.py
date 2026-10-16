"""Argument and result models for ``report_generator`` (T10; docs/tools/report_generator.md).

Source A2.2 gives the arguments as ``template``, ``sections`` and ``sources``. ``sections`` is a
list keyed by a ``section`` field rather than a JSON object: the same information, in a shape
a model can fill without inventing keys. The optional fields carry the run state the renderer
needs to write the sections it must not leave to a model: degradation notes, verification results
and calculation records.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ara.models.base import AraModel
from ara.models.enums import CoverageState, ReportSection
from ara.models.report import Citation, DegradationNote, ReportDoc, VerifResult
from ara.models.report_blocks import Block
from ara.models.synthesis import CalcRecord
from tools.report_config import RUN_RECORD_SECTIONS, list_templates

__all__ = ["ReportGeneratorArgs", "ReportGeneratorData", "SectionInput"]


class SectionInput(BaseModel):
    """The content of one section, as verified blocks.

    Args:
        section: Which section this is. The sections the renderer writes itself (data limitations,
            sources, confidence and verification) are rejected.
        blocks: Paragraphs, tables, charts and callouts. Every factual statement, table and chart
            must cite evidence or a calculation; the renderer refuses the whole report otherwise.
        partial: True when the section is incomplete; the matching degradation note is shown.
    """

    model_config = ConfigDict(extra="forbid")

    section: ReportSection
    blocks: tuple[Block, ...] = Field(min_length=1)
    partial: bool = False


class ReportGeneratorArgs(BaseModel):
    """Arguments of ``report_generator``."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    template: str = Field(description="Template id, e.g. full_report or company_profile.")
    title: str = Field(min_length=1, max_length=300)
    sections: list[SectionInput] = Field(default_factory=list, max_length=14)
    sources: list[Citation] = Field(
        default_factory=list, description="The bibliography: one entry per evidence id cited."
    )
    calculations: list[CalcRecord] = Field(default_factory=list)
    degradations: list[DegradationNote] = Field(default_factory=list)
    banners: dict[ReportSection, str] = Field(
        default_factory=dict,
        description="A line shown at the top of a section (an incomplete-section banner, or the "
        "executive-summary caveat). Written by the degradation protocol, never by a model.",
    )
    run_records: dict[ReportSection, str] = Field(
        default_factory=dict,
        description="Scope and methodology text written by code from recorded run state (the "
        "query, assumptions, tools used, fallbacks, memory hits). Shown verbatim: it carries no "
        "claim about the company, so it has no tag and is not verified.",
    )
    verification: list[VerifResult] = Field(default_factory=list)
    target_pages: int | None = Field(
        default=None, ge=1, le=60, description="Overrides the template's page maximum."
    )
    report_id: str | None = Field(default=None, min_length=2, max_length=40)
    version: int = Field(default=1, ge=1)

    @field_validator("template")
    @classmethod
    def _known_template(cls, value: str) -> str:
        known = list_templates()
        if value not in known:
            raise ValueError(f"unknown template {value!r}; available: {', '.join(known)}")
        return value

    @field_validator("run_records")
    @classmethod
    def _run_record_sections(cls, value: dict[ReportSection, str]) -> dict[ReportSection, str]:
        for section, text in value.items():
            if section not in RUN_RECORD_SECTIONS:
                raise ValueError(f"{section.value} is not a run-record section")
            if not text.strip():
                raise ValueError(f"the run record for {section.value} is empty")
        return value

    @field_validator("sections")
    @classmethod
    def _unique_sections(cls, value: list[SectionInput]) -> list[SectionInput]:
        names = [s.section for s in value]
        if len(set(names)) != len(names):
            raise ValueError("sections lists a section twice")
        return value


class ReportGeneratorData(AraModel):
    """Result payload of ``report_generator``."""

    report: ReportDoc
    template: str
    citation_map: dict[str, str] = Field(
        description="Inline marker -> evidence id, for every marker used in the text."
    )
    calculation_map: dict[str, str] = Field(default_factory=dict)
    chart_files: tuple[str, ...] = ()
    required_sections: tuple[ReportSection, ...]
    not_completed: tuple[ReportSection, ...] = Field(
        default=(), description="Required sections rendered as 'Not completed'."
    )
    coverage: dict[ReportSection, CoverageState]
    statements_by_kind: dict[str, int]
    words: int = Field(ge=0)
    pages_estimate: float = Field(ge=0)
    max_pages: int = Field(ge=1)
    truncated: tuple[str, ...] = Field(
        default=(), description="Low-priority blocks dropped to meet the page maximum."
    )
    warnings: tuple[str, ...] = ()
