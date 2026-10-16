"""Analytical depth and structure engines AD-2, AD-3, AD-4, CS-2, CS-4 (P39; source A5.2 pp.18-19).

AD-2 counts the cross-source syntheses the report actually carries (the synthesis stage's threads,
insights, resolutions and alignments whose text is in the report and whose evidence spans two or
more source types); AD-3 the original calculations it cites; AD-4 its labelled forward-looking
sections; CS-2 the contradictions between its own statements; CS-4 its formatting against the
template. The judged parts of AD-4, CS-2 and CS-4 are P40's.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Final

from ara.models.runtime import MetricResult
from evaluation.figures import canonical
from evaluation.metric_config import MetricConfig
from evaluation.metrics_co import _source_types
from evaluation.metrics_common import Engine, gap, joined, result
from evaluation.run_models import RunArtifacts
from evaluation.run_view import RunView, strip_markers, view
from evaluation.specs import MetricSpec

__all__ = ["ad_2", "ad_3", "ad_4", "cs_2", "cs_4"]

_UNIT: Final = re.compile(r"((?:\[[A-Za-z][A-Za-z0-9_.:-]*\])+\.?)")
_OUTLOOK: Final = "outlook_scenarios"


# ---------------------------------------------------------------- AD-2
def _units(thesis: str) -> list[str]:
    parts = _UNIT.split(thesis)
    out = [strip_markers(parts[i] + parts[i + 1]) for i in range(0, len(parts) - 1, 2)]
    if parts[-1].strip():
        out.append(strip_markers(parts[-1]))
    return [u for u in out if u]


def _items(v: RunView) -> list[tuple[str, set[str], frozenset[str]]]:
    """The synthesis records that could be carried: (id, the texts they appear as, evidence ids)."""
    b = v.bundle
    items: list[tuple[str, set[str], frozenset[str]]] = []
    for t in b.get("threads") or ():
        ids = {i for n in t.get("nodes") or () for i in n.get("evidence_ids") or ()}
        items.append((t["thread_id"], set(_units(t["thesis"])), frozenset(ids)))
    for ins in b.get("insights") or ():
        ids = set(ins.get("evidence_ids") or ())
        ids |= {i for p in ins.get("premises") or () for i in p.get("evidence_ids") or ()}
        items.append((ins["insight_id"], {strip_markers(ins["statement"])}, frozenset(ids)))
    for r in b.get("resolutions") or ():
        ids = {
            *r.get("chosen_evidence", ()),
            *r.get("rejected_evidence", ()),
            *r.get("superseded_evidence", ()),
        }
        items.append(
            (f"res:{r['conflict_id']}", {strip_markers(r["disclosure_text"])}, frozenset(ids))
        )
    for k, a in enumerate(b.get("alignments") or ()):
        items.append(
            (f"align:{k}", {strip_markers(a["note"])}, frozenset(a.get("evidence_ids") or ()))
        )
    return items


def ad_2(config: MetricConfig) -> Engine:
    """Cross-source synthesis: carried syntheses whose evidence spans 2+ source types."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        if not v.bundle:
            return gap(spec, "no synthesis stage ran, so the run holds no thread or insight")
        shown = {strip_markers(s.text) for s in v.statements}
        carried = [(i, ids) for i, texts, ids in _items(v) if texts & shown]
        multi = [i for i, ids in carried if len(_source_types(config, v, ids)) >= 2]
        return result(
            spec,
            float(len(multi)),
            f"synthesis_items={len(_items(v))} carried={len(carried)} "
            f"{joined('multi_source', multi)}",
        )

    return compute


# ---------------------------------------------------------------- AD-3
def _original(record: dict[str, Any]) -> bool:
    inputs = [canonical(q)[1] for q in (record.get("inputs") or {}).values()]
    value = canonical(record["result"])[1]
    return bool(inputs) and all(abs(value - i) > Decimal("1e-12") for i in inputs)


def ad_3(config: MetricConfig) -> Engine:
    """Quantitative reasoning: distinct original calculation records the report cites."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        cited = sorted(v.cited_calc_ids() & set(v.calcs))
        original = [c for c in cited if _original(v.calcs[c])]
        return result(
            spec,
            float(len(original)),
            f"calculations_in_run={len(v.calcs)} cited={len(cited)} original={len(original)}",
        )

    return compute


# ---------------------------------------------------------------- AD-4
def ad_4(config: MetricConfig) -> Engine:
    """Forward-looking analysis (automated part): sections of assumption-bearing INTERPRETATIONs."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        sections = sorted(
            {s.section for s in v.statements if s.kind == "INTERPRETATION" and s.assumptions}
        )
        named = {str(s["section"]) for s in (v.template or {}).get("sections") or ()}
        if not sections and _OUTLOOK not in named:
            return gap(spec, "the template has no forward-looking section and the report has none")
        return result(
            spec, float(len(sections)), f"sections={','.join(sections) or 'none'} judge=P40"
        )

    return compute


# ---------------------------------------------------------------- CS-2
def _direction(text: str, config: MetricConfig) -> int:
    words = set(re.findall(r"[a-z]+", text.lower()))
    rising = bool(words & set(config.rising_words))
    falling = bool(words & set(config.falling_words))
    return 1 if rising and not falling else -1 if falling and not rising else 0


def cs_2(config: MetricConfig) -> Engine:
    """Internal consistency (automated part): contradictory figures and trend directions."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        in_report = {s.claim_id for s in v.statements if s.claim_id}
        groups: dict[tuple[Any, ...], list[tuple[str, Decimal]]] = {}
        for c in v.claims.values():
            if c["claim_id"] not in in_report or not (c.get("numeric") and c.get("metric")):
                continue
            if not (c.get("entity_id") and c.get("period")):
                continue
            family, value = canonical(c["numeric"])
            key = (c["entity_id"], c["metric"], c["period"]["fiscal_label"], family)
            groups.setdefault(key, []).append((c["claim_id"], value))
        contradictions: list[str] = []
        comparable = sum(len(g) for g in groups.values())
        tolerance = Decimal(str(config.contradiction_tolerance))
        for members in groups.values():
            for i, (a, x) in enumerate(members):
                for b, y in members[i + 1 :]:
                    base = max(abs(x), abs(y))
                    if base and abs(x - y) / base > tolerance:
                        contradictions.append(f"{a}~{b}")
        for s in v.statements:
            signs = [
                canonical(v.calcs[c]["result"])[1]
                for c in s.calc_ids
                if c in v.calcs and v.calcs[c].get("calc_type") == "growth_yoy"
            ]
            direction = _direction(s.text, config)
            if signs and direction:
                comparable += 1
                if (direction > 0 > signs[0]) or (direction < 0 < signs[0]):
                    contradictions.append(s.claim_id or s.text[:20])
        if comparable < 2:
            return result(
                spec,
                0.0,
                f"comparable_statements={comparable} (fewer than two, so none can contradict)",
            )
        return result(
            spec,
            float(len(contradictions)),
            f"comparable={comparable} {joined('contradictions', contradictions)} judge=P40",
        )

    return compute


# ---------------------------------------------------------------- CS-4
def cs_4(config: MetricConfig) -> Engine:
    """Professional formatting (automated part): template, headings, tables, length, disclaimer."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        if v.template is None:
            return gap(spec, "the run recorded no report template to compare the format with")
        md, rules = v.markdown, config.formatting
        expected = [config.headings.get(str(s["section"]), "") for s in v.template["sections"]]
        found = re.findall(r"^## (.+)$", md, re.MULTILINE)
        required = {
            config.headings.get(str(s["section"]), "")
            for s in v.template["sections"]
            if s.get("required")
        }
        order = [h for h in expected if h in found]
        checks = {
            "title": md.lstrip().startswith("# "),
            "headings": required <= set(found) and found == order,
            "disclaimer": rules.disclaimer_phrase in md.lower(),
            "legend": rules.legend_phrase in md,
        }
        names = {str(s["section"]) for s in v.template["sections"]}
        if names & set(rules.figure_sections):
            checks["figures"] = "| --- |" in md or "|---|" in md or "![" in md
        pages = len(md.split()) / config.words_per_page
        checks["length"] = int(v.template["min_pages"]) <= pages <= int(v.template["max_pages"])
        failed = [k for k, ok in checks.items() if not ok]
        return result(
            spec,
            (len(checks) - len(failed)) / len(checks),
            f"checks={len(checks)} pages={pages:.2f} {joined('failed', failed)} judge=P40",
        )

    return compute
