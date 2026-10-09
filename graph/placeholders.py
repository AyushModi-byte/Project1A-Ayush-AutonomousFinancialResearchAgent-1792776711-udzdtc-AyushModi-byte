"""Pass-through adapters for the nodes whose real implementation lands later (P25; req. 1).

Blueprint §2 draws the whole graph; P25 wires all of it so the skeleton runs end to end. Seven
nodes have no implementation yet. Each is declared once in :data:`PLACEHOLDERS` and does exactly
one thing: it returns an explicit ``not_yet_implemented``
:class:`~ara.models.report.DegradationNote` naming the prompt that will replace it. It produces
**no result of any kind** - no evidence, no claims, no verdict, no score - so nothing downstream
can mistake the skeleton's output for research (CLAUDE.md §0.2, ``docs/TECHNICAL_DEBT.md``
TD-132..TD-138).

The notes are ordinary degradation notes, so they reach the run summary and, in P37, the report's
data-limitations section, which is where an unimplemented stage belongs.
"""

from __future__ import annotations

from typing import Final, NamedTuple

from ara.models.enums import ReportSection
from ara.models.report import DegradationNote

__all__ = ["PLACEHOLDERS", "Placeholder", "not_yet_implemented"]

NOT_YET_IMPLEMENTED: Final[str] = "not_yet_implemented"


class Placeholder(NamedTuple):
    """One unimplemented node: what it will do, who replaces it, and what the run loses."""

    node: str
    replaced_by: str
    debt: str
    section: ReportSection
    will_do: str
    impact: str


#: Every placeholder node, keyed by node name. The graph test asserts this table matches the nodes
#: the builder installs, so a placeholder cannot be added or retired without updating the debt list.
PLACEHOLDERS: Final[dict[str, Placeholder]] = {
    p.node: p
    for p in (
        Placeholder(
            "evidence_normalizer",
            "P27",
            "TD-132",
            ReportSection.SOURCES,
            "convert raw tool results into tiered, deduplicated Evidence records",
            "tool results are held as raw observations; no Evidence records exist, so nothing can "
            "be cited yet",
        ),
        Placeholder(
            "synthesizer",
            "P28-P30",
            "TD-133",
            ReportSection.CROSS_SOURCE_FINDINGS,
            "detect and resolve conflicts, triangulate figures and build narrative threads",
            "no cross-source comparison was performed",
        ),
        Placeholder(
            "drafter",
            "P37",
            "TD-134",
            ReportSection.EXECUTIVE_SUMMARY,
            "draft the report with every statement tagged FACT, CALCULATION, INTERPRETATION or "
            "UNCERTAINTY",
            "no report draft was written",
        ),
        Placeholder(
            "verifier",
            "P31",
            "TD-135",
            ReportSection.CONFIDENCE_AND_VERIFICATION,
            "check every claim against its evidence",
            "no claim was verified; verification status is 'not_run', not 'passed'",
        ),
        Placeholder(
            "corrector",
            "P31",
            "TD-135",
            ReportSection.CONFIDENCE_AND_VERIFICATION,
            "repair claims the verifier rejected",
            "no correction was attempted",
        ),
        Placeholder(
            "reporter",
            "P37",
            "TD-136",
            ReportSection.DATA_LIMITATIONS,
            "assemble the final report with its disclosures",
            "no final report was produced; the run summary lists what the skeleton gathered",
        ),
        Placeholder(
            "evaluator",
            "P38-P41",
            "TD-137",
            ReportSection.DATA_LIMITATIONS,
            "compute the evaluation metrics for the run",
            "no metric was computed or estimated",
        ),
    )
}


def not_yet_implemented(node: str) -> DegradationNote:
    """Return the disclosed note for the placeholder ``node``.

    Raises:
        KeyError: ``node`` is not a placeholder.
    """
    spec = PLACEHOLDERS[node]
    return DegradationNote(
        section=spec.section,
        cause=f"{NOT_YET_IMPLEMENTED}: the {spec.node} stage is not built yet ({spec.replaced_by})",
        tried=(f"the {spec.node} node ran as a pass-through and produced nothing",),
        impact=f"{spec.impact}. It will {spec.will_do}.",
        user_suggestion=f"Treat this run as a skeleton; the stage arrives in {spec.replaced_by} "
        f"({spec.debt}).",
        confidence_delta=0.0,
    )
