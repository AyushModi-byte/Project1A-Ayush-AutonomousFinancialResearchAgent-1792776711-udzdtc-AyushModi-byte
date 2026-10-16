"""Agent-behaviour engines AB-1, AB-2, AB-4, AB-5 (P39; PRD §62; source A5.2 pp.19-20).

Read from the run's own record: the logical tool calls, the errors and how each ended, the memory
hits and the trace. AB-4 is ``memory_hits / total_external_api_calls`` - a ratio, as the source
defines it; the product its note states was rejected by the Error Audit (ERROR_LOG.md E1).
"""

from __future__ import annotations

from ara.models.runtime import MetricResult
from evaluation.metric_config import MetricConfig
from evaluation.metrics_common import Engine, gap, joined, result
from evaluation.run_models import RunArtifacts
from evaluation.run_view import view
from evaluation.specs import MetricSpec

__all__ = ["ab_1", "ab_2", "ab_4", "ab_5"]

_CALCULATION = "calculation_engine"


def _status(call: dict) -> str:  # type: ignore[type-arg]
    return str((call.get("result") or {}).get("status"))


# ---------------------------------------------------------------- AB-1
def ab_1(config: MetricConfig) -> Engine:
    """Tool efficiency: logical calls whose results the final report cites, over all calls."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        if not v.tool_calls:
            return gap(spec, "no tool call was made, so there is no efficiency to measure")
        cited_tools = {
            str((v.evidence[i].get("source") or {}).get("tool"))
            for i in v.cited_evidence_ids()
            if i in v.evidence
        }
        calc_cited = bool(v.cited_calc_ids())
        useful: list[str] = []
        idle: list[str] = []
        for call in v.tool_calls:
            tool = str(call["tool"])
            served = _status(call) != "error"
            used = tool in cited_tools or (tool == _CALCULATION and calc_cited)
            (useful if served and used else idle).append(tool)
        total = len(v.tool_calls)
        return result(
            spec,
            len(useful) / total,
            f"calls={total} useful={len(useful)} {joined('idle', idle)} by=tool",
        )

    return compute


# ---------------------------------------------------------------- AB-2
def ab_2(config: MetricConfig) -> Engine:
    """Error recovery: recovered tool errors over all tool errors."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        errors = [e for e in v.errors if e.get("tool")]
        if not errors:
            return gap(spec, "no tool error occurred, so recovery was not exercised")
        recovered = [e for e in errors if e.get("recovered")]
        methods = sorted({str(e.get("recovery_method")) for e in recovered})
        return result(
            spec,
            len(recovered) / len(errors),
            f"errors={len(errors)} recovered={len(recovered)} "
            f"methods={','.join(methods) or 'none'}",
        )

    return compute


# ---------------------------------------------------------------- AB-4
def ab_4(config: MetricConfig) -> Engine:
    """Memory utilisation: memory hits that replaced a call, over external provider calls."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        v = view(run)
        external = [
            c
            for c in v.tool_calls
            if str(c["tool"]) not in config.local_tools
            and not (c.get("result") or {}).get("cache_hit")
        ]
        hits = [h for h in v.memory_hits if h.get("satisfied_step")]
        off = any(
            "long-term memory is not" in str(n.get("cause", ""))
            for n in run.state.get("degradation_notes") or ()
        )
        state = "off" if off else "on"
        ref = (
            f"hits={len(hits)} external_calls={len(external)} "
            f"returned={len(v.memory_hits)} memory={state}"
        )
        if not external:
            return gap(spec, "no external API call was made, so the ratio is undefined", ref)
        return result(spec, len(hits) / len(external), ref)

    return compute


# ---------------------------------------------------------------- AB-5
def ab_5(config: MetricConfig) -> Engine:
    """Latency: seconds from the query span's start to the end of report rendering."""

    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        spans = run.spans
        starts = [s.ts_start for s in spans if s.kind.value == "query"]
        ends = [s.ts_end for s in spans if s.name == "report_render" and s.ts_end is not None]
        ends = ends or [s.ts_end for s in spans if s.name == "reporter" and s.ts_end is not None]
        if not starts or not ends:
            return gap(
                spec, "the trace has no query span or no report span, so no latency can be read"
            )
        seconds = (max(ends) - min(starts)).total_seconds()
        mode = run.state.get("mode")
        return result(spec, round(seconds, 3), f"spans={len(spans)} mode={mode}")

    return compute
