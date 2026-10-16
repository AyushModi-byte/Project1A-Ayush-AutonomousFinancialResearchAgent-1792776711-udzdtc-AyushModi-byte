"""Factual accuracy engines FA-1..FA-5 (P39; PRD §62, §64; source A5.2 p.18).

Deterministic checks over a finished run: every figure the final report states is compared with the
record it cites, every citation with the evidence it points at, every period label with the periods
of that evidence, every entity with the run's entity table, and every statement with the records the
run holds. Nothing here reads a model's opinion. What a check cannot see (a figure written only as
words, a claim traced to a wrong but real source) is stated in the specification's limitations.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Final, Protocol

from ara.models.runtime import MetricResult
from evaluation.figures import Figure, canonical, extract_figures, matches
from evaluation.metric_config import MetricConfig
from evaluation.metrics_common import Engine, gap, joined, result
from evaluation.run_models import RunArtifacts
from evaluation.run_view import RunView, Statement, view
from evaluation.specs import MetricSpec

__all__ = ["Refetcher", "fa_1", "fa_2", "fa_3", "fa_4", "fa_5"]

_DIGITS: Final = re.compile(r"\d[\d,]*(?:\.\d+)?")
_PERIOD: Final = re.compile(r"\bFY\d{4}(?:Q[1-4]|H[12])?\b")
_WORD: Final = re.compile(r"[A-Za-z]{4,}")
_MARKER: Final = re.compile(r"\[(E\d+|C\d+)\]")
_LEGEND: Final = re.compile(r"\*\*Statement tags\.\*\*.*")


class Refetcher(Protocol):
    """Looks a cited figure up again at its authoritative source (needs a live source)."""

    def refetch(self, evidence: Mapping[str, Any]) -> Mapping[str, Any] | None:
        """Return the quantity the source now reports for ``evidence`` (``None``: unavailable)."""


def _quantities(v: RunView, evidence_ids: tuple[str, ...], calc_ids: tuple[str, ...]) -> list[Any]:
    """The recorded quantities a statement may state: evidence, calculation results and inputs."""
    found: list[Any] = []
    for i in evidence_ids:
        quantity = (v.evidence.get(i) or {}).get("quantity")
        if quantity:
            found.append(quantity)
    for c in calc_ids:
        record = v.calcs.get(c) or {}
        if record.get("result"):
            found.append(record["result"])
        found.extend((record.get("inputs") or {}).values())
    return found


def _stated(figure: Figure, pool: list[Any], slack: float, text: str = "") -> bool:
    """A figure is stated when it matches a recorded quantity or is quoted in the cited text."""
    if any(matches(figure, q, slack) for q in pool):
        return True
    digits = _DIGITS.search(figure.raw)
    return bool(digits and text and digits.group(0).replace(",", "") in text)


def _cited_text(v: RunView, evidence_ids: tuple[str, ...]) -> str:
    """The cited records' own words (text and snippet), commas removed, for quoted figures."""
    parts = []
    for i in evidence_ids:
        record = v.evidence.get(i) or {}
        parts += [
            str(record.get("text") or ""),
            str((record.get("source") or {}).get("snippet") or ""),
        ]
    return " ".join(parts).replace(",", "")


# ---------------------------------------------------------------- FA-1
def fa_1(config: MetricConfig, refetcher: Refetcher | None = None) -> Engine:
    """Numerical accuracy: the share of stated figures that match the records they cite."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        slack = config.figure_relative_slack
        passed = 0
        failed: list[str] = []
        total = 0
        for s in v.statements:
            figures = extract_figures(s.text)
            claim = v.claims.get(s.claim_id or "")
            if not figures and not (claim and claim.get("numeric")):
                continue
            pool = _quantities(v, s.evidence_ids, s.calc_ids)
            cited_text = _cited_text(v, s.evidence_ids)
            ok = all(_stated(f, pool, slack, cited_text) for f in figures)
            if claim and claim.get("numeric"):
                target = canonical(claim["numeric"])
                ok = ok and any(canonical(q) == target for q in pool)
            total += 1
            passed += ok
            if not ok:
                failed.append(s.claim_id or s.text[:20])
        for section, block in v.blocks:
            if block.get("type") != "table":
                continue
            pool = _quantities(
                v, tuple(block.get("evidence_ids") or ()), tuple(block.get("calc_ids") or ())
            )
            for row in block.get("rows") or ():
                for cell in row:
                    for f in extract_figures(str(cell)):
                        total += 1
                        if _stated(f, pool, slack):
                            passed += 1
                        else:
                            failed.append(f"{section}:{f.raw.strip()}")
        sampled = _refetch(config, refetcher, v)
        total, passed = total + sampled[0], passed + sampled[1]
        note = "refetch=not taken" if refetcher is None else f"refetch={sampled[1]}/{sampled[0]}"
        if total == 0:
            return gap(spec, "the report states no figure, so there is nothing to check", note)
        return result(
            spec,
            passed / total,
            f"figures={total} matched={passed} {note} {joined('failed', failed)}",
        )

    return compute


def _refetch(config: MetricConfig, refetcher: Refetcher | None, v: RunView) -> tuple[int, int]:
    """Re-fetch a deterministic sample of the cited numeric evidence; return (checked, agreed)."""
    if refetcher is None or config.refetch_sample == 0:
        return 0, 0
    ids = sorted(i for i in v.cited_evidence_ids() if (v.evidence.get(i) or {}).get("quantity"))
    checked = agreed = 0
    for evidence_id in ids[: config.refetch_sample]:
        record = v.evidence[evidence_id]
        fresh = refetcher.refetch(record)
        if fresh is None:
            continue
        checked += 1
        stored, now = canonical(record["quantity"]), canonical(fresh)
        tolerance = abs(stored[1]) * Decimal(str(config.figure_relative_slack))
        agreed += stored[0] == now[0] and abs(stored[1] - now[1]) <= tolerance
    return checked, agreed


# ---------------------------------------------------------------- FA-2
def _supports(config: MetricConfig, v: RunView, evidence_id: str, s: Statement) -> bool:
    record = v.evidence.get(evidence_id) or {}
    slack = config.figure_relative_slack
    if record.get("quantity") and any(
        matches(f, record["quantity"], slack) for f in extract_figures(s.text)
    ):
        return True
    for c in s.calc_ids:
        if evidence_id in ((v.calcs.get(c) or {}).get("input_evidence_ids") or ()):
            return True
    text = f"{record.get('text') or ''} {(record.get('source') or {}).get('snippet') or ''}".lower()
    words = {w.lower() for w in _WORD.findall(s.text)}
    if not words or not text.strip():
        return False
    return len([w for w in words if w in text]) / len(words) >= config.support_overlap


def fa_2(config: MetricConfig) -> Engine:
    """Citation accuracy: cited sources that exist, match the evidence and support their claim."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        if not v.citations:
            return gap(spec, "the report cites nothing, so there is nothing to check")
        table_only = v.table_ids()[0]
        bad: list[str] = []
        for c in v.citations:
            record = v.evidence.get(c["evidence_id"])
            if record is None:
                bad.append(f"{c['evidence_id']}(absent)")
                continue
            source = record.get("source") or {}
            same = (
                c.get("url") == source.get("url")
                and c.get("accession") == source.get("accession")
                and str(c.get("retrieved_at"))[:19] == str(source.get("retrieved_at"))[:19]
            )
            if not same:
                bad.append(f"{c['evidence_id']}(provenance)")
                continue
            citing = [s for s in v.statements if c["evidence_id"] in s.evidence_ids]
            if citing and not any(_supports(config, v, c["evidence_id"], s) for s in citing):
                bad.append(f"{c['evidence_id']}(unsupported)")
            elif not citing and c["evidence_id"] not in table_only:
                bad.append(f"{c['evidence_id']}(uncited)")
        total = len(v.citations)
        return result(
            spec, (total - len(bad)) / total, f"citations={total} {joined('bad', bad)} live=off"
        )

    return compute


# ---------------------------------------------------------------- FA-3
def _periods(v: RunView, evidence_ids: tuple[str, ...], calc_ids: tuple[str, ...]) -> set[str]:
    labels: set[str] = set()
    ids = list(evidence_ids)
    for c in calc_ids:
        record = v.calcs.get(c) or {}
        if record.get("period"):
            labels.add(record["period"]["fiscal_label"])
        ids.extend(record.get("input_evidence_ids") or ())
    for i in ids:
        period = (v.evidence.get(i) or {}).get("period")
        if period:
            labels.add(period["fiscal_label"])
    return labels


def fa_3(config: MetricConfig) -> Engine:
    """Temporal accuracy (automated part): stated periods equal the periods of the cited records."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        applicable = ok = 0
        wrong: list[str] = []
        for s in v.statements:
            claim = v.claims.get(s.claim_id or "") or {}
            stated = set(_PERIOD.findall(s.text))
            if claim.get("period"):
                stated.add(claim["period"]["fiscal_label"])
            if not stated:
                continue
            applicable += 1
            if stated <= _periods(v, s.evidence_ids, s.calc_ids):
                ok += 1
            else:
                wrong.append(s.claim_id or s.text[:20])
        for section, block in v.blocks:
            if block.get("type") != "table":
                continue
            labels = {c for c in block.get("columns") or () if _PERIOD.fullmatch(str(c))}
            if not labels:
                continue
            applicable += 1
            have = _periods(
                v, tuple(block.get("evidence_ids") or ()), tuple(block.get("calc_ids") or ())
            )
            if labels <= have:
                ok += 1
            else:
                wrong.append(f"{section}:table")
        if not applicable:
            return gap(spec, "no statement or table states a period, so there is nothing to check")
        return result(
            spec, ok / applicable, f"stated={applicable} ok={ok} {joined('wrong', wrong)} judge=P40"
        )

    return compute


# ---------------------------------------------------------------- FA-4
def fa_4(config: MetricConfig) -> Engine:
    """Entity accuracy: each claim's entity is in the run's entity table and in its sources."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        known = {e.get("ticker") for e in v.entities} | {e.get("cik") for e in v.entities}
        known.discard(None)
        in_report = {s.claim_id for s in v.statements if s.claim_id}
        checked = ok = 0
        wrong: list[str] = []
        for claim in v.claims.values():
            if claim["claim_id"] not in in_report or not claim.get("entity_id"):
                continue
            checked += 1
            sources = {
                (v.evidence.get(i) or {}).get("entity_id") for i in claim.get("evidence_ids") or ()
            } - {None}
            if claim["entity_id"] in known and sources <= {claim["entity_id"]}:
                ok += 1
            else:
                wrong.append(claim["claim_id"])
        if not checked:
            return gap(spec, "no claim names an entity, so there is nothing to check")
        return result(
            spec,
            ok / checked,
            f"claims={checked} ok={ok} {joined('wrong', wrong)} names=structured",
        )

    return compute


# ---------------------------------------------------------------- FA-5
def fa_5(config: MetricConfig) -> Engine:
    """Hallucination count: statements and markers that trace to nothing the run holds."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        held = set(v.evidence) | set(v.calcs)
        untraceable: list[str] = []
        for s in v.statements:
            ids = set(s.evidence_ids) | set(s.calc_ids)
            label = s.claim_id or s.text[:20]
            if s.kind == "UNCERTAINTY" and not ids:
                continue  # a stated gap or doubt makes no claim about the world
            if not ids or not ids <= held or (s.kind == "FACT" and s.claim_id not in v.claims):
                untraceable.append(label)
        body = _LEGEND.sub("", v.markdown)  # the legend's [E12] and [C3] are examples
        for marker in sorted(set(_MARKER.findall(body))):
            if marker not in held:
                untraceable.append(f"[{marker}]")
        total = len(v.statements)
        return result(
            spec,
            float(len(untraceable)),
            f"statements={total} rate={len(untraceable) / total if total else 0:.3f} "
            f"{joined('untraceable', untraceable)}",
        )

    return compute
