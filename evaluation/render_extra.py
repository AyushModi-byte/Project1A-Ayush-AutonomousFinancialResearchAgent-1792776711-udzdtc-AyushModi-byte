"""The benchmark and attribution sections of ``metrics.md`` (P41)."""

from __future__ import annotations

from evaluation.run_models import EvaluationReport

__all__ = ["attribution_lines", "benchmark_lines", "cell"]


def cell(text: object, limit: int = 110) -> str:
    """Return ``text`` on one line, table-safe, cut to ``limit`` characters."""
    value = " ".join(str(text).split()).replace("|", "/")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _percent(value: float | None) -> str:
    return "-" if value is None else f"{value:.0%}"


def benchmark_lines(report: EvaluationReport) -> list[str]:
    """The comparison with the gold summary, or nothing when it was not asked for."""
    bench = report.benchmark
    if bench is None:
        return []
    lines = [
        "",
        "## Benchmark (gold summary)",
        "",
        f"Company: {bench.ticker or 'none'}; gold summary: **{bench.gold_status}**.",
        "",
        "| Metric | Name | Result | Detail |",
        "|---|---|---|---|",
    ]
    for item in bench.results:
        result = (
            f"{item.value:g} {item.unit}"
            if item.value is not None
            else f"NOT AVAILABLE: {cell(item.reason_if_none, 100)}"
        )
        lines.append(f"| {item.metric} | {item.name} | {result} | {cell(item.detail, 110)} |")
    return lines


def attribution_lines(report: EvaluationReport) -> list[str]:
    """The tool and strategy contributions, or nothing when not asked for."""
    attr = report.attribution
    if attr is None:
        return []
    lines = [
        "",
        "## Attribution",
        "",
        f"{attr.claims} verified claims; {attr.cited_evidence} evidence records cited.",
        "",
        "| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |",
        "|---|---|---|---|---|---|",
    ]
    for tool in attr.tools:
        lines.append(
            f"| {tool.tool} | {tool.evidence} | {tool.cited} | {_percent(tool.share_of_cited)} | "
            f"{tool.claims_supported} | {_percent(tool.share_of_claims)} |"
        )
    lines += [
        "",
        "| Synthesis strategy | Produced | In the report | Evidence cited |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {s.strategy} | {s.produced} | {s.carried} | {s.evidence_cited} |"
        for s in attr.strategies
    ]
    lines += [f"- {n}" for n in attr.notes]
    return lines
