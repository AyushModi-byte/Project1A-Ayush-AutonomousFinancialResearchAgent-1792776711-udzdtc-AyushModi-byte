"""A run's state read as the plain records the metric engines compare (P39).

``state.json`` is the JSON of the final graph state. :class:`RunView` indexes the parts the metrics
read - the final report's statements, tables and citations, the evidence and calculation records,
the claims, the tool calls, errors and memory hits - and nothing else, so an engine states in one
line which records it used. It never interprets a record; it only finds it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from evaluation.run_models import RunArtifacts

__all__ = ["RunView", "Statement", "strip_markers", "view"]

_MARKER: Final = re.compile(r"\s*\[[A-Za-z][A-Za-z0-9_.:-]*\]")
_NARROW: Final[frozenset[str]] = frozenset({"paragraph", "callout"})


def strip_markers(text: str) -> str:
    """Remove ``[E12]`` / ``[C3]`` handles from ``text``."""
    return _MARKER.sub("", text).strip()


@dataclass(frozen=True, slots=True)
class Statement:
    """One statement of the final report with the section it sits in."""

    section: str
    claim_id: str | None
    kind: str
    text: str
    evidence_ids: tuple[str, ...]
    calc_ids: tuple[str, ...]
    assumptions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RunView:
    """The records of one run, indexed."""

    artifacts: RunArtifacts
    markdown: str
    evidence: dict[str, dict[str, Any]]
    calcs: dict[str, dict[str, Any]]
    claims: dict[str, dict[str, Any]]
    statements: tuple[Statement, ...]
    blocks: tuple[tuple[str, dict[str, Any]], ...]
    """Every block of the final report with its section (statements included)."""
    sections: tuple[dict[str, Any], ...]
    citations: tuple[dict[str, Any], ...]
    tool_calls: tuple[dict[str, Any], ...]
    errors: tuple[dict[str, Any], ...]
    memory_hits: tuple[dict[str, Any], ...]
    bundle: dict[str, Any]
    template: dict[str, Any] | None
    entities: tuple[dict[str, Any], ...]
    cited: frozenset[str]

    def table_ids(self) -> tuple[frozenset[str], frozenset[str]]:
        """Return the (evidence ids, calculation ids) cited by the report's tables and charts."""
        evidence: set[str] = set()
        calcs: set[str] = set()
        for _, block in self.blocks:
            if block.get("type") in {"table", "chart"}:
                evidence.update(block.get("evidence_ids") or ())
                calcs.update(block.get("calc_ids") or ())
        return frozenset(evidence), frozenset(calcs)

    def cited_evidence_ids(self) -> frozenset[str]:
        """Return every evidence id the final report cites (statements, tables, charts)."""
        ids = {i for s in self.statements for i in s.evidence_ids}
        return frozenset(ids | set(self.table_ids()[0]))

    def section_texts(self, section: str) -> list[str]:
        """Return the statements of ``section`` and the rows of its tables, each as one passage."""
        texts = [s.text for s in self.statements if s.section == section]
        for name, block in self.blocks:
            if name == section and block.get("type") == "table":
                texts += [" | ".join(str(c) for c in row) for row in block.get("rows") or ()]
        return texts

    def risk_factor_texts(self, doc_types: Sequence[str], cues: Sequence[str]) -> dict[str, str]:
        """Return the 10-K risk-factor passages the run retrieved, by evidence id.

        Chunks the filing extractor stamped ``risk_factors`` are exactly the risk factors; for a run
        recorded before that stamp existed, filing text that carries a risk cue stands in.
        """
        filing = {
            i: e
            for i, e in self.evidence.items()
            if (e.get("source") or {}).get("tool") == "sec_filing_search"
            and str((e.get("source") or {}).get("doc_type")) in doc_types
        }
        stamped = {i: e for i, e in filing.items() if e.get("scope") == "risk_factors"}
        if stamped:
            return {i: str(e.get("text") or "") for i, e in stamped.items()}
        low = tuple(c.lower() for c in cues)
        return {
            i: str(e.get("text") or "")
            for i, e in filing.items()
            if any(c in str(e.get("text") or "").lower() for c in low)
        }

    def cited_calc_ids(self) -> frozenset[str]:
        """Return every calculation id the final report cites."""
        ids = {i for s in self.statements for i in s.calc_ids}
        return frozenset(ids | set(self.table_ids()[1]))


def _statements(sections: tuple[dict[str, Any], ...]) -> tuple[Statement, ...]:
    out: list[Statement] = []
    for node in sections:
        for block in node.get("blocks") or ():
            if block.get("type") not in _NARROW:
                continue
            for item in block.get("statements") or ():
                out.append(
                    Statement(
                        section=str(node.get("section")),
                        claim_id=item.get("claim_id"),
                        kind=str(item.get("kind")),
                        text=str(item.get("text", "")),
                        evidence_ids=tuple(item.get("evidence_ids") or ()),
                        calc_ids=tuple(item.get("calc_ids") or ()),
                        assumptions=tuple(item.get("assumptions") or ()),
                    )
                )
    return tuple(out)


def view(run: RunArtifacts) -> RunView:
    """Index ``run`` for the metric engines."""
    state = run.state
    report = state.get("final_report") or {}
    sections = tuple(report.get("sections") or ())
    claims = state.get("verified_claims") or state.get("claims") or ()
    template = (state.get("plan_context") or {}).get("template")
    return RunView(
        artifacts=run,
        markdown=run.report_markdown,
        evidence={e["evidence_id"]: e for e in state.get("evidence") or () if "evidence_id" in e},
        calcs={c["calc_id"]: c for c in state.get("calculations") or () if "calc_id" in c},
        claims={c["claim_id"]: c for c in claims if "claim_id" in c},
        statements=_statements(sections),
        blocks=tuple((str(n.get("section")), b) for n in sections for b in n.get("blocks") or ()),
        sections=sections,
        citations=tuple(report.get("citations") or ()),
        tool_calls=tuple(state.get("tool_calls") or ()),
        errors=tuple(state.get("errors") or ()),
        memory_hits=tuple(state.get("memory_hits") or ()),
        bundle=state.get("bundle") or {},
        template=template if isinstance(template, dict) else None,
        entities=tuple(state.get("entities") or ()),
        cited=frozenset(state.get("cited_evidence") or ()),
    )
