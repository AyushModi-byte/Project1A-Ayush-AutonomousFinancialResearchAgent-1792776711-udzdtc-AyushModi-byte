"""Compare a run's report with the gold summary of its company (P41; PRD §66, source D2 Day 11).

Five measurements, each a :class:`BenchmarkResult` with its inputs named:

* **BM-1 fact coverage** - gold facts a *cited* evidence record of the run states (same company,
  metric and fiscal period) / gold facts.
* **BM-2 numeric agreement** - of the facts the run states, those whose value equals the gold value
  within the tolerance (both put into base units) / facts the run states.
* **BM-3 theme overlap** - gold themes with at least one of their terms in the report / gold themes.
* **BM-4 gold risk coverage** - gold risk headings a risk statement of the report covers / headings
  (the P39 lexical matcher).
* **BM-5 pairwise preference** - the median 1-5 preference of the judge for the report over the gold
  summary (5 = the report is much better); needs the judge.

When the company has no gold summary, or its summary is a ``NOT_AUTHORED`` stub, every measurement
is ``NOT_AVAILABLE`` with that reason: nothing is estimated and no stub is compared with.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from evaluation.benchmarks.loader import GoldSet
from evaluation.benchmarks.models import BenchmarkRules, GoldStatus, GoldSummary, load_rules
from evaluation.benchmarks.pairwise import PairwiseJudge
from evaluation.benchmarks.results import NAMES, BenchmarkReport, BenchmarkResult
from evaluation.figures import canonical
from evaluation.metric_config import MetricConfig, load_metric_config
from evaluation.metrics_co import LexicalMatcher
from evaluation.run_models import RunArtifacts
from evaluation.run_view import RunView, strip_markers, view

__all__ = ["compare_run", "gold_text"]


def _unavailable(reason: str, ticker: str | None, status: str) -> BenchmarkReport:
    results = tuple(
        BenchmarkResult(metric=m, name=n, value=None, unit=u, reason_if_none=reason)
        for m, (n, u) in NAMES.items()
    )
    return BenchmarkReport(ticker=ticker, gold_status=status, results=results)


def _quantity(fact: Any) -> dict[str, str]:
    return {"value": fact.value, "unit": fact.unit, "scale": fact.scale}


def _agrees(gold: dict[str, str], recorded: dict[str, Any], tolerance: float) -> bool:
    gold_family, gold_value = canonical(gold)
    family, value = canonical(recorded)
    if gold_family != family:
        return False
    if gold_value == 0:
        return value == 0
    return abs(value - gold_value) / abs(gold_value) <= Decimal(str(tolerance))


def gold_text(summary: GoldSummary) -> str:
    """Return the gold summary as plain text for the pairwise judge."""
    lines = [f"{summary.company} ({summary.ticker}), {summary.fiscal_year}", "", "Key facts:"]
    lines += [
        f"- {f.metric} {f.period}: {f.value} {f.unit} ({f.scale}) [{f.citation.accession}]"
        for f in summary.key_facts
    ]
    lines += ["", "Themes a report must cover:"]
    lines += [f"- {t.name}" for t in summary.required_themes]
    lines += ["", "Risk factors of the company's filing:"]
    lines += [f"- {r}" for r in summary.risk_factors.items]
    return "\n".join(lines)


def _facts(summary: GoldSummary, v: RunView, rules: BenchmarkRules) -> tuple[Any, Any]:
    cited = v.cited_evidence_ids()
    ticker = summary.ticker.upper()
    covered: list[str] = []
    agreed: list[str] = []
    for fact in summary.key_facts:
        matching = [
            v.evidence[i]
            for i in cited
            if i in v.evidence
            and str(v.evidence[i].get("entity_id") or "").upper() == ticker
            and v.evidence[i].get("metric") == fact.metric
            and (v.evidence[i].get("period") or {}).get("fiscal_label") == fact.period
            and v.evidence[i].get("quantity")
        ]
        if not matching:
            continue
        covered.append(fact.fact_id)
        gold = _quantity(fact)
        if any(_agrees(gold, e["quantity"], rules.numeric_tolerance) for e in matching):
            agreed.append(fact.fact_id)
    total = len(summary.key_facts)
    missing = [f.fact_id for f in summary.key_facts if f.fact_id not in covered]
    wrong = [i for i in covered if i not in agreed]
    cov = BenchmarkResult(
        metric="BM-1",
        name=NAMES["BM-1"][0],
        value=len(covered) / total,
        unit="ratio",
        detail=f"facts={total} covered={len(covered)} missing={','.join(missing) or 'none'}",
    )
    if covered:
        agr = BenchmarkResult(
            metric="BM-2",
            name=NAMES["BM-2"][0],
            value=len(agreed) / len(covered),
            unit="ratio",
            detail=f"stated={len(covered)} agree={len(agreed)} differ={','.join(wrong) or 'none'} "
            f"tolerance={rules.numeric_tolerance:g}",
        )
    else:
        agr = BenchmarkResult(
            metric="BM-2",
            name=NAMES["BM-2"][0],
            value=None,
            unit="ratio",
            reason_if_none="the report states none of the gold facts: nothing to compare",
        )
    return cov, agr


def _themes(summary: GoldSummary, text: str) -> BenchmarkResult:
    hit = [
        t.theme_id
        for t in summary.required_themes
        if any(re.search(rf"\b{re.escape(term)}\b", text, re.IGNORECASE) for term in t.terms)
    ]
    total = len(summary.required_themes)
    missing = [t.theme_id for t in summary.required_themes if t.theme_id not in hit]
    return BenchmarkResult(
        metric="BM-3",
        name=NAMES["BM-3"][0],
        value=len(hit) / total,
        unit="ratio",
        detail=f"themes={total} covered={len(hit)} missing={','.join(missing) or 'none'}",
    )


def _risks(summary: GoldSummary, v: RunView, config: MetricConfig) -> BenchmarkResult:
    statements = [s.text for s in v.statements if s.section == config.risk_section]
    matcher = LexicalMatcher(config.risk_overlap)
    covered = [r for r in summary.risk_factors.items if matcher.covers(r, statements)]
    total = len(summary.risk_factors.items)
    return BenchmarkResult(
        metric="BM-4",
        name=NAMES["BM-4"][0],
        value=len(covered) / total,
        unit="ratio",
        detail=f"headings={total} covered={len(covered)} risk_statements={len(statements)} "
        f"method={matcher.name}",
    )


def _pairwise(summary: GoldSummary, text: str, judge: PairwiseJudge | None) -> BenchmarkResult:
    name, unit = NAMES["BM-5"]
    if judge is None:
        return BenchmarkResult(
            metric="BM-5",
            name=name,
            value=None,
            unit=unit,
            reason_if_none="the pairwise judge was not run (--judge); no preference is estimated",
        )
    verdict = judge.compare(text, gold_text(summary))
    if verdict.value is None:
        return BenchmarkResult(
            metric="BM-5", name=name, value=None, unit=unit, reason_if_none=verdict.reason_if_none
        )
    prefs = ",".join(f"{p:g}" for p in verdict.preferences)
    flags = f" injection={len(verdict.injection_flags)}" if verdict.injection_flags else ""
    return BenchmarkResult(
        metric="BM-5",
        name=name,
        value=verdict.value,
        unit=unit,
        detail=f"samples={prefs} models={'+'.join(verdict.models)}{flags}",
    )


def compare_run(
    run: RunArtifacts,
    gold: GoldSet,
    *,
    rules: BenchmarkRules | None = None,
    config: MetricConfig | None = None,
    judge: PairwiseJudge | None = None,
) -> BenchmarkReport:
    """Compare ``run``'s report with the gold summary of its company."""
    rules = rules or load_rules()
    config = config or load_metric_config()
    v = view(run)
    summary = gold.for_entities(v.entities)
    if summary is None:
        names = ", ".join(str(e.get("ticker") or e.get("name")) for e in v.entities) or "none"
        have = ", ".join(sorted(gold.summaries)) or "none"
        return _unavailable(
            f"no gold summary exists for the run's companies ({names}); summaries exist for {have}",
            None,
            "NO_GOLD",
        )
    if summary.status is GoldStatus.NOT_AUTHORED:
        return _unavailable(
            f"the gold summary for {summary.ticker} is NOT AUTHORED: a person writes it from the "
            "company's filings (evaluation/benchmarks/README.md)",
            summary.ticker,
            GoldStatus.NOT_AUTHORED.value,
        )
    text = strip_markers(v.markdown)
    coverage, agreement = _facts(summary, v, rules)
    results = (
        coverage,
        agreement,
        _themes(summary, text),
        _risks(summary, v, config),
        _pairwise(summary, text, judge),
    )
    return BenchmarkReport(
        ticker=summary.ticker, gold_status=GoldStatus.AUTHORED.value, results=results
    )
