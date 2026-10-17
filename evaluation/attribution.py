"""Attribution: where a report's accuracy and insight come from (P41; PRD §63).

Two questions, answered from a run's files and nothing else:

* **Which tools made the cited evidence?** For each tool: the evidence records it produced, how many
  the final report cites, its share of all cited records, and how many verified claims rest on at
  least one of its records (so a tool that supplied many records the report never used shows a low
  share).
* **Which synthesis strategies made what the report says?** For each strategy (narrative threads,
  each insight rule, conflict resolutions, sentiment-fact alignments): how many items the
  synthesis produced, how many are in the final report, and how many evidence records those cite.

A share with no denominator (no cited evidence, no claims) is ``None``, not 0.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from evaluation.attribution_models import Attribution, StrategyShare, ToolShare
from evaluation.metrics_ad_cs import _units
from evaluation.run_models import RunArtifacts
from evaluation.run_view import RunView, strip_markers, view

__all__ = ["attribute"]


def _tool(v: RunView, evidence_id: str) -> str:
    record = v.evidence.get(evidence_id) or {}
    return str((record.get("source") or {}).get("tool") or "unknown")


def _tools(v: RunView) -> tuple[ToolShare, ...]:
    cited = v.cited_evidence_ids()
    produced: dict[str, int] = defaultdict(int)
    cited_by: dict[str, int] = defaultdict(int)
    supported: dict[str, int] = defaultdict(int)
    for evidence_id in v.evidence:
        produced[_tool(v, evidence_id)] += 1
    for evidence_id in cited:
        if evidence_id in v.evidence:
            cited_by[_tool(v, evidence_id)] += 1
    for claim in v.claims.values():
        for tool in {_tool(v, i) for i in claim.get("evidence_ids") or () if i in v.evidence}:
            supported[tool] += 1
    total_cited = sum(cited_by.values())
    claims = len(v.claims)
    return tuple(
        ToolShare(
            tool=tool,
            evidence=produced[tool],
            cited=cited_by[tool],
            share_of_cited=cited_by[tool] / total_cited if total_cited else None,
            claims_supported=supported[tool],
            share_of_claims=supported[tool] / claims if claims else None,
        )
        for tool in sorted(set(produced) | set(cited_by), key=lambda t: (-cited_by[t], t))
    )


def _strategy_items(v: RunView) -> list[tuple[str, set[str], set[str]]]:
    """Each synthesis record as ``(strategy, texts it appears as, evidence ids)``."""
    b: dict[str, Any] = v.bundle
    out: list[tuple[str, set[str], set[str]]] = []
    for thread in b.get("threads") or ():
        ids = {i for n in thread.get("nodes") or () for i in n.get("evidence_ids") or ()}
        out.append(("narrative_thread", set(_units(thread["thesis"])), ids))
    for insight in b.get("insights") or ():
        ids = set(insight.get("evidence_ids") or ())
        ids |= {i for p in insight.get("premises") or () for i in p.get("evidence_ids") or ()}
        rule = insight.get("rule") or insight.get("kind") or "unknown"
        out.append((f"insight:{rule}", {strip_markers(insight["statement"])}, ids))
    for res in b.get("resolutions") or ():
        ids = {
            *res.get("chosen_evidence", ()),
            *res.get("rejected_evidence", ()),
            *res.get("superseded_evidence", ()),
        }
        out.append(("conflict_resolution", {strip_markers(res["disclosure_text"])}, ids))
    for align in b.get("alignments") or ():
        out.append(
            (
                "sentiment_fact_alignment",
                {strip_markers(align["note"])},
                set(align.get("evidence_ids") or ()),
            )
        )
    return out


def _strategies(v: RunView) -> tuple[StrategyShare, ...]:
    shown = {strip_markers(s.text) for s in v.statements}
    produced: dict[str, int] = defaultdict(int)
    carried: dict[str, int] = defaultdict(int)
    cited: dict[str, set[str]] = defaultdict(set)
    for strategy, texts, ids in _strategy_items(v):
        produced[strategy] += 1
        if texts & shown:
            carried[strategy] += 1
            cited[strategy] |= ids
    return tuple(
        StrategyShare(
            strategy=s, produced=produced[s], carried=carried[s], evidence_cited=len(cited[s])
        )
        for s in sorted(produced, key=lambda k: (-carried[k], k))
    )


def attribute(run: RunArtifacts) -> Attribution:
    """Return the attribution of ``run``."""
    v = view(run)
    notes: list[str] = []
    if not v.bundle:
        notes.append("the run holds no synthesis stage, so no strategy is attributed")
    if not v.claims:
        notes.append("the run holds no verified claims, so no claim share is computed")
    cited = v.cited_evidence_ids()
    return Attribution(
        claims=len(v.claims),
        cited_evidence=len([i for i in cited if i in v.evidence]),
        tools=_tools(v),
        strategies=_strategies(v),
        notes=tuple(notes),
    )
