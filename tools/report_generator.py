"""Tool T10 ``report_generator``: render verified, structured sections as a cited markdown report.

The generator **never invents content** (Blueprint §6 T10). It lays out what it is given, checks
that every factual statement, table and chart is grounded in evidence or a calculation that exists
in this run, and writes the three sections that are about the run itself - Data Limitations,
Sources, Confidence & Verification Notes - from the run's recorded state. A required section that
was not supplied becomes ``Not completed: <reason>`` from its degradation note, never filler (PRD
§54). The page target (``config/report.yaml``, ``words_per_page``) is met by dropping blocks of low
priority only, and every drop is disclosed in Data Limitations.

Local: no provider, no quota, never cached. Charts go to ``results/assets/`` (content-addressed, so
re-rendering is idempotent).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from ara.clock import Clock, SystemClock
from ara.config import project_root
from ara.ids import IdFactory
from ara.models.enums import DocType, ReportSection, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from ara.models.report import Citation, ReportDoc
from ara.models.report_blocks import Block, TableBlock
from tools.base import BaseTool
from tools.report_assemble import ChartFn, Pass, Slot, assemble, stmts_of
from tools.report_charts import ChartWriter, chart_filename
from tools.report_config import (
    AUTO_SECTIONS,
    ReportPolicy,
    ReportTemplate,
    load_policy,
    load_template,
)
from tools.report_models import ReportGeneratorArgs, ReportGeneratorData, SectionInput
from tools.report_render import (
    Grounding,
    ReportRenderError,
    check_blocks,
)

__all__ = ["ReportGeneratorTool"]

TOOL_NAME = "report_generator"


class ReportGeneratorTool(BaseTool):
    """T10: template-driven rendering of verified sections.

    Args:
        assets_dir: Where charts are written; defaults to ``results/assets`` under the project.
        policy: Rendering policy; defaults to ``config/report.yaml``.
        clock: Injected time source.
        ids: Injected id factory (report ids).
        templates_dir: Overrides the shipped template directory (tests).
    """

    name = TOOL_NAME
    description = (
        "Render a research report from verified sections. Give `template` (full_report, "
        "company_profile, earnings_analysis, risk_assessment, comparison, investigation, "
        "disambiguated_analysis, sector_thematic, executive_brief, data_table or risk_alert), "
        "`title`, `sections` (each a section name and blocks: paragraph, table, chart, "
        "callout) and "
        "`sources` (the bibliography). Every statement is tagged FACT, CALCULATION, INTERPRETATION "
        "or UNCERTAINTY; a FACT cites evidence ids, a CALCULATION calculation ids, an "
        "INTERPRETATION its premises (and, in the outlook, its assumptions), and every table and "
        "chart cites its sources. An uncited factual statement, an unknown evidence id or an "
        "investment recommendation is REFUSED. Also pass `degradations`, `verification` and "
        "`calculations` from the run: Data Limitations, Sources and Confidence & Verification "
        "Notes are written from them, and a required section you omit is rendered as 'Not "
        "completed' with its reason. It adds no content of its own."
    )
    input_model = ReportGeneratorArgs
    output_model = ReportGeneratorData
    provider = None
    cache_class = None
    timeout_s = 30.0
    cost_requests = 0

    def __init__(
        self,
        *,
        assets_dir: Path | None = None,
        policy: ReportPolicy | None = None,
        clock: Clock | None = None,
        ids: IdFactory | None = None,
        templates_dir: Path | None = None,
    ) -> None:
        self._policy = policy or load_policy()
        self._charts = ChartWriter(
            assets_dir or project_root() / "results" / "assets", self._policy
        )
        self._clock = clock or SystemClock()
        self._ids = ids or IdFactory()
        self._templates_dir = templates_dir

    # ------------------------------------------------------------------ public
    async def run(self, args: ReportGeneratorArgs) -> ToolResult:  # type: ignore[override]
        """Render the report.

        Raises:
            ara.errors.ConfigError: The template or policy is invalid.
            ReportRenderError: A statement, table or chart is ungrounded, a cited id does not
                exist, or the input does not fit the template. Every violation is listed.
        """
        template = load_template(args.template, self._templates_dir)
        grounding = self._grounding(args)
        slots = self._slots(args, template, grounding)
        max_pages = args.target_pages or template.max_pages
        max_words = max_pages * self._policy.words_per_page
        dropped: list[str] = []
        render = self._pass(args, template, slots, grounding, chart_filename)
        while len(render.markdown.split()) > max_words:
            victim = self._next_victim(slots)
            if victim is None:
                break
            slot, index = victim
            block = slot.blocks.pop(index)
            dropped.append(self._describe(slot.section, block))
            render = self._pass(args, template, slots, grounding, chart_filename, dropped)
        render = self._pass(args, template, slots, grounding, self._charts.write, dropped)
        # The final pass writes the charts, which can add words the dry passes did not count.
        while len(render.markdown.split()) > max_words:
            victim = self._next_victim(slots)
            if victim is None:
                break
            slot, index = victim
            dropped.append(self._describe(slot.section, slot.blocks.pop(index)))
            render = self._pass(args, template, slots, grounding, self._charts.write, dropped)
        return self._result(args, template, render, dropped, max_pages)

    # ------------------------------------------------------------------ validation
    @staticmethod
    def _grounding(args: ReportGeneratorArgs) -> Grounding:
        problems: list[str] = []
        citations: dict[str, Citation] = {}
        for citation in args.sources:
            if citation.evidence_id in citations:
                problems.append(f"sources lists evidence {citation.evidence_id!r} twice")
            citations[citation.evidence_id] = citation
        markers = [c.marker for c in citations.values()]
        for marker in {m for m in markers if markers.count(m) > 1}:
            problems.append(f"marker {marker} is used by two sources")
        calcs = {c.calc_id: c for c in args.calculations}
        if len(calcs) != len(args.calculations):
            problems.append("calculations lists a calc_id twice")
        if problems:
            raise ReportRenderError("; ".join(problems))
        return Grounding(citations, calcs)

    def _slots(
        self, args: ReportGeneratorArgs, template: ReportTemplate, grounding: Grounding
    ) -> list[Slot]:
        problems: list[str] = []
        allowed = set(template.section_names)
        supplied: dict[ReportSection, SectionInput] = {s.section: s for s in args.sections}
        for section in supplied:
            if section in AUTO_SECTIONS:
                problems.append(
                    f"{section.value} is written by the renderer from run state; do not supply it"
                )
            elif section not in allowed:
                problems.append(f"{section.value} is not part of template {template.id}")
            elif section in args.run_records:
                problems.append(f"{section.value} is supplied both as blocks and as a run record")
        for section in args.run_records:
            if section not in allowed:
                problems.append(f"{section.value} is not part of template {template.id}")
        slots: list[Slot] = []
        for entry in template.sections:
            if entry.section in AUTO_SECTIONS or entry.section in args.run_records:
                continue
            given = supplied.get(entry.section)
            if given is None and not entry.required:
                continue
            blocks = list(given.blocks) if given else []
            problems.extend(check_blocks(entry.section, blocks, grounding))
            slots.append(
                Slot(
                    entry.section,
                    entry.required,
                    blocks,
                    bool(given and given.partial),
                    bool(given),
                )
            )
        if problems:
            raise ReportRenderError(
                f"{len(problems)} grounding or template problem(s):\n- " + "\n- ".join(problems)
            )
        return slots

    # ------------------------------------------------------------------ length control
    def _next_victim(self, slots: Sequence[Slot]) -> tuple[Slot, int] | None:
        """The lowest-priority, latest block that may be dropped; never a section's last block."""
        floor = self._policy.truncatable_from_priority
        best: tuple[int, int, int] | None = None
        for s_index, slot in enumerate(slots):
            if len(slot.blocks) < 2:
                continue
            for b_index, block in enumerate(slot.blocks):
                if block.priority >= floor:
                    key = (block.priority, s_index, b_index)
                    best = max(best, key) if best else key
        if best is None:
            return None
        return slots[best[1]], best[2]

    @staticmethod
    def _describe(section: ReportSection, block: Block) -> str:
        label = {"paragraph": "paragraph", "callout": "callout", "table": "table", "chart": "chart"}
        if isinstance(block, TableBlock):
            detail = block.title
        elif block.type == "chart":
            detail = block.chart.title
        else:
            detail = stmts_of(block)[0].text[:60]
        return f"{section.value}: {label[block.type]} (priority {block.priority}) - {detail}"

    # ------------------------------------------------------------------ rendering
    def _pass(
        self,
        args: ReportGeneratorArgs,
        template: ReportTemplate,
        slots: Sequence[Slot],
        grounding: Grounding,
        chart: ChartFn,
        dropped: Sequence[str] = (),
    ) -> Pass:
        return assemble(args, template, slots, grounding, chart, self._policy, dropped)

    # ------------------------------------------------------------------ result
    def _result(
        self,
        args: ReportGeneratorArgs,
        template: ReportTemplate,
        render: Pass,
        dropped: Sequence[str],
        max_pages: int,
    ) -> ToolResult:
        policy = self._policy
        words = len(render.markdown.split())
        pages = round(words / policy.words_per_page, 2)
        warnings = list(render.state.warnings)
        if words > max_pages * policy.words_per_page:
            warnings.append(
                f"{words} words is over the {max_pages}-page target "
                f"({max_pages * policy.words_per_page}); no low-priority block is left to drop"
            )
        if pages < template.min_pages:
            warnings.append(
                f"about {pages} pages is under the template minimum of {template.min_pages}"
            )
        unused = [c.marker for c in args.sources if c.evidence_id not in render.state.evidence_used]
        if unused:
            warnings.append(
                f"sources never cited were left out of the bibliography: {', '.join(unused)}"
            )
        now = self._clock.now()
        report = ReportDoc(
            report_id=args.report_id or self._ids.report_id(),
            title=args.title.strip(),
            version=args.version,
            sections=render.nodes,
            citations=tuple(c for c in args.sources if c.evidence_id in render.state.evidence_used),
            disclaimer=policy.disclaimer.strip(),
            markdown=render.markdown,
            generated_at=now,
        )
        grounding = render.state.grounding
        data = ReportGeneratorData(
            report=report,
            template=template.id,
            citation_map={grounding.citations[e].marker: e for e in render.state.evidence_used},
            calculation_map={f"[{c}]": c for c in render.state.calcs_used},
            chart_files=tuple(dict.fromkeys(f"assets/{n}" for n in render.state.chart_files)),
            required_sections=template.required_sections,
            not_completed=render.not_completed,
            coverage=render.coverage,
            statements_by_kind=dict(Counter(s.kind.value for s in render.statements)),
            words=words,
            pages_estimate=pages,
            max_pages=max_pages,
            truncated=tuple(dropped),
            warnings=tuple(warnings),
        )
        tiers = [grounding.citations[e].tier for e in render.state.evidence_used]
        return ToolResult(
            tool=TOOL_NAME,
            status=ToolStatus.PARTIAL if render.not_completed else ToolStatus.OK,
            data=data.model_dump(mode="json"),
            provenance=(
                Provenance(
                    tool=TOOL_NAME,
                    doc_type=DocType.REPORT,
                    tier=max(tiers) if tiers else 5,
                    retrieved_at=now,
                    snippet=f"{template.id} rendered from {len(tiers)} cited source(s)",
                ),
            ),
        )
