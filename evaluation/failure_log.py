"""The failure log of a fault-injected run, derived from its trace (P49; ADR-136).

Nothing here is assumed: every figure is counted from the spans the run itself wrote. For each tool
it counts the physical attempts (``attempt`` spans), how many failed, how many of those failures
were injected (``injected_fault`` spans) and how many were real, and what happened to each logical
call (``tool_call`` spans): answered first time, recovered by a retry, served by a fallback, or
lost.
Breaker and fallback spans are listed as they occurred.

A failure rate is failed attempts over attempts, so a retried call counts every try. That is the
rate the injector draws against (once per attempt), so the measured rate on a target tool can be
compared with its configured probability. With few attempts it is noisy: the counts and a 95%
interval are reported next to it so a reader can judge.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

__all__ = ["aggregate", "build_run_log", "load_trace", "wilson_interval"]

_OK_CALL = frozenset({"ok", "partial"})


def load_trace(path: Path) -> list[dict[str, Any]]:
    """Read a ``trace.jsonl`` into span dicts."""
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def wilson_interval(failed: int, total: int, z: float = 1.96) -> tuple[float, float] | None:
    """The 95% Wilson interval for ``failed`` of ``total``; ``None`` when there are no trials."""
    if total <= 0:
        return None
    p = failed / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4)


def _tool_of_attempt(name: str) -> str:
    """``tool.web_search#2`` -> ``web_search``."""
    return name.removeprefix("tool.").split("#", 1)[0]


def build_run_log(spans: Iterable[Mapping[str, Any]], *, seed: int | None) -> dict[str, Any]:
    """Count one run's attempts, injected faults, recoveries and gaps per tool."""
    attempts: Counter[str] = Counter()
    failed: Counter[str] = Counter()
    injected: Counter[str] = Counter()
    kinds: dict[str, Counter[str]] = defaultdict(Counter)
    outcomes: dict[str, Counter[str]] = defaultdict(Counter)
    calls: dict[str, Counter[str]] = defaultdict(Counter)
    breaker: list[dict[str, Any]] = []
    fallbacks: list[dict[str, Any]] = []
    for span in spans:
        kind, name, attrs = span["kind"], span["name"], span.get("attrs", {})
        if kind == "attempt":
            tool = _tool_of_attempt(name)
            attempts[tool] += 1
            outcomes[tool][str(attrs.get("outcome"))] += 1
            if attrs.get("outcome") != "success":
                failed[tool] += 1
        elif kind == "injected_fault":
            injected[name] += 1
            kinds[name][str(attrs.get("fault_kind"))] += 1
        elif kind == "tool_call":
            tries = int(attrs.get("attempts") or 1)
            status = str(attrs.get("status"))
            calls[name]["calls"] += 1
            calls[name][f"status_{status}"] += 1
            if tries > 1 and status in _OK_CALL:
                calls[name]["recovered_by_retry"] += 1
            if status == "fallback":
                calls[name]["served_by_fallback"] += 1
            if status == "error":
                calls[name]["lost"] += 1
        elif kind == "breaker":
            breaker.append({"name": name, **attrs, "at": span.get("ts_start")})
        elif kind == "fallback":
            fallbacks.append({"primary": name, **attrs, "at": span.get("ts_start")})
    tools: dict[str, Any] = {}
    for tool in sorted(set(attempts) | set(injected) | set(calls)):
        n, bad, inj = attempts[tool], failed[tool], injected[tool]
        tools[tool] = {
            "attempts": n,
            "failed_attempts": bad,
            "injected_faults": inj,
            "real_failures": max(0, bad - inj),
            "measured_failure_rate": round(bad / n, 4) if n else None,
            "failure_rate_95ci": wilson_interval(bad, n),
            "injected_rate": round(inj / n, 4) if n else None,
            "fault_kinds": dict(kinds[tool]),
            "attempt_outcomes": dict(outcomes[tool]),
            "logical_calls": dict(calls[tool]),
        }
    return {"seed": seed, "tools": tools, "breaker_events": breaker, "fallback_events": fallbacks}


def aggregate(runs: list[dict[str, Any]], targets: Iterable[str]) -> dict[str, Any]:
    """Pool the per-run counts across seeds, for every tool and for the named target tools."""
    pooled: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for run in runs:
        for tool, row in run["tools"].items():
            for key in ("attempts", "failed_attempts", "injected_faults", "real_failures"):
                pooled[tool][key] += int(row[key])
            for key in ("calls", "recovered_by_retry", "served_by_fallback", "lost"):
                pooled[tool][key] += int(row["logical_calls"].get(key, 0))
    out: dict[str, Any] = {}
    for tool, row in sorted(pooled.items()):
        n, bad = row["attempts"], row["failed_attempts"]
        out[tool] = {
            **row,
            "measured_failure_rate": round(bad / n, 4) if n else None,
            "failure_rate_95ci": wilson_interval(bad, n),
        }
    return {
        "seeds": [run["seed"] for run in runs],
        "tools": out,
        "targets": {t: out.get(t) for t in targets},
    }
