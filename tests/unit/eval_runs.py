"""Hand-built runs with known answers for the P39 metric tests.

Everything is invented test data about a fictional company (CLAUDE.md §0.2). A run here is the same
JSON shape ``state.json`` has, so the engines are exercised on exactly what they read in production,
and each test can state the answer it expects before the engine computes it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ara.models.enums import MetricID, SpanKind
from ara.tracing import Span
from evaluation.metric_config import MetricConfig, load_metric_config
from evaluation.run_models import RunArtifacts
from evaluation.specs import MetricSpec, load_specs

CONFIG: MetricConfig = load_metric_config()
SPECS = load_specs()
T0 = datetime(2026, 10, 16, 9, 0, tzinfo=UTC)
ACME = {"name": "ACME CORP", "ticker": "ACME", "cik": "0000000001", "kind": "company"}
STAMP = "2026-10-15T09:00:00Z"


def spec(metric: str) -> MetricSpec:
    return SPECS.get(MetricID(metric))


def period(label: str) -> dict[str, Any]:
    return {"fiscal_label": label, "start": "2025-01-01", "end": "2025-12-31"}


def quantity(value: str, unit: str = "currency", scale: str = "units") -> dict[str, Any]:
    currency = "USD" if unit in {"currency", "per_share"} else None
    return {"value": value, "unit": unit, "scale": scale, "currency": currency, "as_reported": None}


def evidence(
    evidence_id: str,
    value: str | None = "100000000",
    *,
    entity: str | None = "ACME",
    metric: str | None = "Revenue",
    label: str | None = "FY2025",
    unit: str = "currency",
    doc_type: str = "financial_statement",
    tool: str = "financial_data_api",
    text: str | None = None,
    snippet: str | None = None,
    url: str | None = None,
) -> dict[str, Any]:
    return {
        "evidence_id": evidence_id,
        "kind": "numeric" if value is not None else "textual",
        "entity_id": entity,
        "metric": metric,
        "quantity": quantity(value, unit) if value is not None else None,
        "text": text,
        "period": period(label) if label else None,
        "source": {
            "tool": tool,
            "doc_type": doc_type,
            "tier": 2,
            "url": url or f"https://example.test/{evidence_id}",
            "accession": None,
            "retrieved_at": STAMP,
            "snippet": snippet,
        },
    }


def calc(
    calc_id: str,
    result: str = "0.1",
    *,
    inputs: tuple[str, ...] = ("110", "100"),
    evidence_ids: tuple[str, ...] = ("E1", "E2"),
    label: str = "FY2025",
    calc_type: str = "growth_yoy",
    entity: str = "ACME",
) -> dict[str, Any]:
    return {
        "calc_id": calc_id,
        "calc_type": calc_type,
        "entity_id": entity,
        "period": period(label),
        "inputs": {f"x{n}": quantity(v) for n, v in enumerate(inputs)},
        "input_evidence_ids": list(evidence_ids),
        "result": quantity(result, "ratio"),
    }


def stmt(
    text: str,
    kind: str = "FACT",
    ev: tuple[str, ...] = (),
    calcs: tuple[str, ...] = (),
    claim_id: str | None = None,
    assumptions: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "text": text,
        "kind": kind,
        "evidence_ids": list(ev),
        "calc_ids": list(calcs),
        "claim_id": claim_id,
        "assumptions": list(assumptions),
        "confidence": 1.0,
    }


def para(*statements: dict[str, Any]) -> dict[str, Any]:
    return {"type": "paragraph", "statements": list(statements), "priority": 3}


def table(
    title: str,
    columns: list[str],
    rows: list[list[str]],
    ev: tuple[str, ...] = (),
    calcs: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "type": "table",
        "title": title,
        "columns": columns,
        "rows": rows,
        "evidence_ids": list(ev),
        "calc_ids": list(calcs),
    }


def section(name: str, *blocks: dict[str, Any], coverage: str = "complete") -> dict[str, Any]:
    return {"section": name, "blocks": list(blocks), "coverage": coverage}


def claim(
    claim_id: str,
    text: str,
    *,
    kind: str = "FACT",
    numeric: dict[str, Any] | None = None,
    metric: str | None = None,
    entity: str | None = None,
    label: str | None = None,
    ev: tuple[str, ...] = (),
    calcs: tuple[str, ...] = (),
    sec: str = "financial_analysis",
) -> dict[str, Any]:
    return {
        "claim_id": claim_id,
        "text": text,
        "kind": kind,
        "numeric": numeric,
        "metric": metric,
        "entity_id": entity,
        "period": period(label) if label else None,
        "evidence_ids": list(ev),
        "calc_ids": list(calcs),
        "section": sec,
    }


def cite(evidence_id: str, url: str | None = None) -> dict[str, Any]:
    return {
        "evidence_id": evidence_id,
        "marker": f"[{evidence_id}]",
        "url": url or f"https://example.test/{evidence_id}",
        "accession": None,
        "retrieved_at": STAMP,
        "source_type": "financial_statement",
        "tier": 2,
    }


def span(kind: SpanKind, name: str, start: float, end: float | None) -> Span:
    return Span(
        trace_id="tr_test",
        span_id=f"sp_{name}_{start}",
        ts_start=T0 + timedelta(seconds=start),
        ts_end=None if end is None else T0 + timedelta(seconds=end),
        kind=kind,
        component="test",
        name=name,
    )


def run(
    *,
    evidence_records: list[dict[str, Any]] | None = None,
    calculations: list[dict[str, Any]] | None = None,
    sections: list[dict[str, Any]] | None = None,
    claims: list[dict[str, Any]] | None = None,
    citations: list[dict[str, Any]] | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    errors: list[dict[str, Any]] | None = None,
    memory_hits: list[dict[str, Any]] | None = None,
    bundle: dict[str, Any] | None = None,
    template: dict[str, Any] | None = None,
    markdown: str = "# Report\n",
    spans: tuple[Span, ...] = (),
    notes: list[dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
) -> RunArtifacts:
    state: dict[str, Any] = {
        "session_id": "ses_test",
        "mode": "test",
        "evidence": evidence_records or [],
        "calculations": calculations or [],
        "verified_claims": claims or [],
        "final_report": {"sections": sections or [], "citations": citations or []},
        "tool_calls": tool_calls or [],
        "errors": errors or [],
        "memory_hits": memory_hits or [],
        "bundle": bundle or {},
        "entities": [ACME],
        "degradation_notes": notes or [],
    }
    if template is not None:
        state["plan_context"] = {"template": template}
    state.update(extra or {})
    return RunArtifacts(Path("."), markdown, state, spans)


def call(tool: str, status: str = "ok", cache_hit: bool = False) -> dict[str, Any]:
    return {"tool": tool, "result": {"status": status, "cache_hit": cache_hit}}


def error(tool: str | None, recovered: bool, method: str | None = None) -> dict[str, Any]:
    return {"tool": tool, "recovered": recovered, "recovery_method": method}
