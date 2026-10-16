"""Completeness engines CO-1..CO-4 (P39; PRD §62; source A5.2 p.18).

How much of what the template asks for the report holds, from how many kinds of source, over how
many years, and how much of the company's own list of risks it names. CO-4 matches a risk
statement with a 10-K risk factor by shared content words (the lexical matcher); an embedding
matcher can be injected, and the method is recorded with the value because it bounds what the
number means.
"""

from __future__ import annotations

import re
from typing import Final, Protocol

from ara.models.runtime import MetricResult
from evaluation.metric_config import MetricConfig
from evaluation.metrics_common import Engine, gap, joined, result
from evaluation.run_models import RunArtifacts
from evaluation.run_view import RunView, view
from evaluation.specs import MetricSpec

__all__ = ["LexicalMatcher", "RiskMatcher", "co_1", "co_2", "co_3", "co_4"]

_YEAR: Final = re.compile(r"^FY(\d{4})")
_WORD: Final = re.compile(r"[A-Za-z]{4,}")


class RiskMatcher(Protocol):
    """Decides whether a report statement covers a 10-K risk factor."""

    name: str

    def covers(self, factor: str, statements: list[str]) -> bool:
        """Return True when some statement in ``statements`` covers ``factor``."""


class LexicalMatcher:
    """Shared content words, relative to the shorter text (the default; no model, no network)."""

    name = "lexical"

    def __init__(self, threshold: float) -> None:
        self._threshold = threshold

    def covers(self, factor: str, statements: list[str]) -> bool:
        """Return True when a statement shares enough content words with ``factor``."""
        a = {w.lower() for w in _WORD.findall(factor)}
        for text in statements:
            b = {w.lower() for w in _WORD.findall(text)}
            smaller = min(len(a), len(b))
            if smaller and len(a & b) / smaller >= self._threshold:
                return True
        return False


# ---------------------------------------------------------------- CO-1
def co_1(config: MetricConfig) -> Engine:
    """Section coverage: required template sections present (with content or a disclosed gap)."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        if v.template is None:
            return gap(spec, "the run recorded no report template, so no section list applies")
        required = [s["section"] for s in v.template.get("sections") or () if s.get("required")]
        if not required:
            return gap(spec, f"template {v.template.get('id')} requires no section")
        present = {str(n.get("section")): n for n in v.sections}
        missing = [s for s in required if s not in present]
        gaps = [
            s for s in required if s in present and present[s].get("coverage") == "disclosed_gap"
        ]
        return result(
            spec,
            (len(required) - len(missing)) / len(required),
            f"template={v.template.get('id')} required={len(required)} "
            f"{joined('missing', missing)} "
            f"{joined('disclosed_gap', gaps)}",
        )

    return compute


# ---------------------------------------------------------------- CO-2
def _source_types(config: MetricConfig, v: RunView, ids: frozenset[str]) -> dict[str, set[str]]:
    types: dict[str, set[str]] = {}
    for i in ids:
        doc = ((v.evidence.get(i) or {}).get("source") or {}).get("doc_type")
        if doc is not None:
            types.setdefault(config.source_type_of(str(doc)), set()).add(i)
    types.pop("other", None)
    return types


def co_2(config: MetricConfig) -> Engine:
    """Data source diversity: distinct source types among the evidence the report cites."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        ids = v.cited_evidence_ids() & set(v.evidence)
        if not ids:
            return gap(spec, "the report cites no evidence, so no source type is used")
        types = _source_types(config, v, frozenset(ids))
        return result(
            spec, float(len(types)), f"cited={len(ids)} types={','.join(sorted(types)) or 'none'}"
        )

    return compute


# ---------------------------------------------------------------- CO-3
def co_3(config: MetricConfig) -> Engine:
    """Temporal coverage: distinct fiscal years among the cited records' periods."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        years: set[int] = set()
        for i in v.cited_evidence_ids():
            period = (v.evidence.get(i) or {}).get("period")
            match = _YEAR.match(period["fiscal_label"]) if period else None
            if match:
                years.add(int(match.group(1)))
        if not years:
            return gap(spec, "no cited evidence carries a period, so no years are covered")
        span = f"{min(years)}-{max(years)}"
        return result(spec, float(len(years)), f"years={sorted(years)} span={span}")

    return compute


# ---------------------------------------------------------------- CO-4
def co_4(config: MetricConfig, matcher: RiskMatcher | None = None) -> Engine:
    """Risk-factor coverage (automated part): 10-K risk factors a risk statement covers."""
    use = matcher or LexicalMatcher(config.risk_overlap)

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        cues = tuple(c.lower() for c in config.risk_cues)
        factors = {
            i: str(e.get("text") or "")
            for i, e in v.evidence.items()
            if (e.get("source") or {}).get("tool") == "sec_filing_search"
            and str((e.get("source") or {}).get("doc_type")) in config.risk_doc_types
            and any(c in str(e.get("text") or "").lower() for c in cues)
        }
        if not factors:
            return gap(
                spec, "no 10-K risk-factor text was retrieved, so there is nothing to compare with"
            )
        risks = [s.text for s in v.statements if s.section == config.risk_section]
        covered = [i for i, text in factors.items() if use.covers(text, risks)]
        return result(
            spec,
            len(covered) / len(factors),
            f"factors={len(factors)} covered={len(covered)} risk_statements={len(risks)} "
            f"method={use.name} judge=P40",
        )

    return compute
