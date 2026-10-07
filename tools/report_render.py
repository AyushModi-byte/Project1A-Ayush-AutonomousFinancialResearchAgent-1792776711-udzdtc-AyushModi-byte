"""Grounding checks and markdown for statements and blocks (T10; PRD §44-45).

Two jobs, kept apart. :func:`check_blocks` is the **last gate before a reader**: it refuses a report
(``ReportRenderError``, listing every violation, not just the first) if any factual statement, table
or chart is uncited, if a cited id does not exist in this run, if an interpretation has no premises
or - in the outlook section - no stated assumptions, or if ARA-1 appears to be giving an investment
recommendation or a price prediction (CLAUDE.md §0.7). :func:`render_block` then writes markdown;
it can only be reached with a block that passed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Final

from ara.errors import AraError
from ara.models.enums import ClaimKind, ErrorClass, ReportSection
from ara.models.report import Citation
from ara.models.report_blocks import (
    Block,
    CalloutBlock,
    ChartBlock,
    ChartSpec,
    ParagraphBlock,
    Statement,
    TableBlock,
)
from ara.models.synthesis import CalcRecord
from tools.report_charts import ChartError

__all__ = [
    "Grounding",
    "RenderState",
    "ReportRenderError",
    "block_ids",
    "check_blocks",
    "render_block",
    "render_statement",
]

_FIGURE: Final = re.compile(
    r"[$€£¥]\s?\d|\d\s?%|\d[\d,.]*\s?(?:million|billion|trillion|bn|mm)\b", re.IGNORECASE
)
#: ARA-1's own voice must not recommend or predict (CLAUDE.md §0.7). Quoting a third party's rating
#: as a FACT is allowed; the first two patterns apply to every kind, the rest to interpretations.
_ANY_KIND: Final = (
    re.compile(
        r"\b(?:we|i)\s+(?:strongly\s+)?(?:recommend|advise|suggest)\b.{0,40}"
        r"\b(?:buy|sell|hold|invest|accumulat|short)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:you|investors?)\s+should\s+(?:buy|sell|short|hold|invest|accumulate)\b",
        re.IGNORECASE,
    ),
)
_INTERPRETATION_ONLY: Final = (
    re.compile(r"\bprice\s+target\b", re.IGNORECASE),
    re.compile(
        r"\b(?:buy|sell|hold|outperform|underperform|overweight|underweight)\s+"
        r"(?:rating|recommendation)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bwill\s+(?:rise|fall|reach|hit|climb|drop|trade\s+at|be\s+worth)\b.{0,40}\d",
        re.IGNORECASE,
    ),
)
_LEVEL_LABEL: Final = {"key_finding": "Key finding", "warning": "Warning", "note": "Note"}


class ReportRenderError(AraError):
    """The report cannot be rendered because it would state something ungrounded."""

    error_class = ErrorClass.QUALITY


@dataclass(slots=True)
class Grounding:
    """The evidence and calculations that exist in this run."""

    citations: dict[str, Citation]
    calcs: dict[str, CalcRecord]


@dataclass(slots=True)
class RenderState:
    """What rendering used, collected as it goes."""

    grounding: Grounding
    low_confidence_below: Decimal
    chart: Callable[[ChartSpec], str]
    evidence_used: dict[str, None] = field(default_factory=dict)
    calcs_used: dict[str, None] = field(default_factory=dict)
    chart_files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _statements(block: Block) -> Sequence[Statement]:
    if isinstance(block, ParagraphBlock | CalloutBlock):
        return block.statements
    return ()


def block_ids(block: Block) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return the (evidence ids, calculation ids) a block cites, in order, without repeats."""
    evidence: dict[str, None] = {}
    calcs: dict[str, None] = {}
    if isinstance(block, TableBlock | ChartBlock):
        evidence.update(dict.fromkeys(block.evidence_ids))
        calcs.update(dict.fromkeys(block.calc_ids))
    for stmt in _statements(block):
        evidence.update(dict.fromkeys(stmt.evidence_ids))
        calcs.update(dict.fromkeys(stmt.calc_ids))
    return tuple(evidence), tuple(calcs)


def _check_statement(stmt: Statement, where: str, outlook: bool) -> Iterable[str]:
    if stmt.kind is ClaimKind.FACT and not stmt.evidence_ids:
        yield f"{where}: FACT statement cites no evidence: {stmt.text[:80]!r}"
    elif stmt.kind is ClaimKind.CALCULATION and not stmt.calc_ids:
        yield f"{where}: CALCULATION statement cites no calculation record: {stmt.text[:80]!r}"
    elif stmt.kind is ClaimKind.INTERPRETATION and not (stmt.evidence_ids or stmt.calc_ids):
        yield f"{where}: INTERPRETATION names no premises: {stmt.text[:80]!r}"
    elif (
        stmt.kind is ClaimKind.UNCERTAINTY
        and not (stmt.evidence_ids or stmt.calc_ids)
        and _FIGURE.search(stmt.text)
    ):
        yield f"{where}: UNCERTAINTY statement states a figure with no citation: {stmt.text[:80]!r}"
    if outlook and stmt.kind is ClaimKind.INTERPRETATION and not stmt.assumptions:
        yield f"{where}: outlook INTERPRETATION states no assumptions: {stmt.text[:80]!r}"
    patterns = _ANY_KIND + (_INTERPRETATION_ONLY if stmt.kind is ClaimKind.INTERPRETATION else ())
    if any(p.search(stmt.text) for p in patterns):
        yield f"{where}: reads as a recommendation or price prediction: {stmt.text[:80]!r}"


def _check_ids(
    ids: tuple[str, ...], known: Mapping[str, object], what: str, where: str
) -> Iterable[str]:
    for item in ids:
        if item not in known:
            yield f"{where}: {what} {item!r} is not part of this run"


def check_blocks(
    section: ReportSection, blocks: Sequence[Block], grounding: Grounding
) -> list[str]:
    """Return every grounding violation in ``blocks`` (empty when the section may render)."""
    problems: list[str] = []
    outlook = section is ReportSection.OUTLOOK_SCENARIOS
    for index, block in enumerate(blocks, start=1):
        where = f"{section.value} block {index} ({block.type})"
        for stmt in _statements(block):
            problems.extend(_check_statement(stmt, where, outlook))
        if isinstance(block, TableBlock | ChartBlock) and not (
            block.evidence_ids or block.calc_ids
        ):
            problems.append(f"{where}: a {block.type} of figures cites no evidence or calculation")
        evidence, calcs = block_ids(block)
        problems.extend(_check_ids(evidence, grounding.citations, "evidence", where))
        problems.extend(_check_ids(calcs, grounding.calcs, "calculation", where))
    return problems


def _markers(state: RenderState, evidence: Iterable[str], calcs: Iterable[str]) -> str:
    parts: list[str] = []
    for item in dict.fromkeys(evidence):
        state.evidence_used.setdefault(item)
        parts.append(state.grounding.citations[item].marker)
    for item in dict.fromkeys(calcs):
        state.calcs_used.setdefault(item)
        parts.append(f"[{item}]")
    return "".join(parts)


def render_statement(stmt: Statement, state: RenderState) -> str:
    """Return ``text [E1][C2] _(FACT)_``; low confidence is shown beside the tag."""
    markers = _markers(state, stmt.evidence_ids, stmt.calc_ids)
    tag = stmt.kind.value
    if Decimal(str(stmt.confidence)) < state.low_confidence_below:
        tag += f", confidence {stmt.confidence:.2f}"
    text = stmt.text.strip()
    out = f"{text} {markers} _({tag})_" if markers else f"{text} _({tag})_"
    if stmt.assumptions:
        out += " _Assumptions: " + "; ".join(a.strip() for a in stmt.assumptions) + "._"
    return out


def _cell(value: str) -> str:
    return " ".join(value.replace("|", "\\|").split())


def _table(block: TableBlock, state: RenderState) -> str:
    head = "| " + " | ".join(_cell(c) for c in block.columns) + " |"
    rule = "|" + "|".join(" --- " for _ in block.columns) + "|"
    rows = ["| " + " | ".join(_cell(c) for c in row) + " |" for row in block.rows]
    source = _markers(state, block.evidence_ids, block.calc_ids)
    lines = [f"**{block.title.strip()}**", "", head, rule, *rows, "", f"_Source: {source}_"]
    if block.note:
        lines.append(f"_{block.note.strip()}_")
    return "\n".join(lines)


def _chart_table(spec: ChartSpec) -> str:
    head = "| | " + " | ".join(_cell(x) for x in spec.x_labels) + " |"
    rule = "|" + "|".join(" --- " for _ in range(len(spec.x_labels) + 1)) + "|"
    rows = [
        f"| {_cell(s.name)} | " + " | ".join(f"{v:,}" for v in s.values) + " |" for s in spec.series
    ]
    return "\n".join([head, rule, *rows])


def _chart(block: ChartBlock, state: RenderState) -> str:
    spec = block.chart
    source = _markers(state, block.evidence_ids, block.calc_ids)
    try:
        name = state.chart(spec)
    except ChartError as exc:
        state.warnings.append(f"chart {spec.title!r} shown as a table: {exc.message}")
        return (
            f"**{spec.title.strip()}** _(chart could not be drawn; values shown as a table)_\n\n"
            f"{_chart_table(spec)}\n\n_Source: {source}_"
        )
    state.chart_files.append(name)
    title = spec.title.strip()
    return f"![{title}](assets/{name})\n\n_Figure: {title}. Source: {source}_"


def render_block(block: Block, state: RenderState) -> str:
    """Return the markdown of one block that passed :func:`check_blocks`."""
    if isinstance(block, ParagraphBlock):
        return " ".join(render_statement(s, state) for s in block.statements)
    if isinstance(block, CalloutBlock):
        body = " ".join(render_statement(s, state) for s in block.statements)
        return f"> **{_LEVEL_LABEL[block.level]}.** {body}"
    if isinstance(block, TableBlock):
        return _table(block, state)
    return _chart(block, state)
