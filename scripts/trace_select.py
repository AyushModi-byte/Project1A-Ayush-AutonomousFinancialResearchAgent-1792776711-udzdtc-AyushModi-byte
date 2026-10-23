"""Read real traces and choose which ones the gallery shows (P52).

A trace is one JSONL file of spans written by a real run. Each criterion below is a plain function of
the spans: it returns a score (0 when the trace does not show the behaviour) and the span IDs that
show it. ``select`` gives each criterion the best trace not already taken, scarcest criterion first,
and reports a criterion that no trace satisfies as unmet. Nothing is invented: a criterion with no
evidence in any trace stays empty in the gallery.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ara.config import project_root

__all__ = ["CRITERIA", "Criterion", "Pick", "RunTrace", "Selection", "load_traces", "select"]

Span = dict[str, Any]
TRACE_DIR = Path("results") / "traces"
CURATED_DIR = TRACE_DIR / "curated"
LOG = Path("docs") / "optimization_log.md"
MIN_DECISIONS = 5


@dataclass(frozen=True)
class RunTrace:
    """One real run: its spans (in start order) and the run facts from its metrics file."""

    name: str
    spans: tuple[Span, ...]
    run: dict[str, Any]
    generated_at: str
    challenge: int | None

    @property
    def trace_id(self) -> str:
        """The trace ID shared by every span."""
        return str(self.spans[0]["trace_id"])

    def of(self, kind: str) -> list[Span]:
        """The spans of one kind, in start order."""
        return [s for s in self.spans if s["kind"] == kind]


@dataclass(frozen=True)
class Pick:
    """A criterion's chosen trace and the spans that show the behaviour."""

    criterion: str
    trace: RunTrace
    evidence: tuple[str, ...]
    score: float


@dataclass(frozen=True)
class Criterion:
    """A behaviour the gallery looks for, and how scarce it is (lower rank is chosen first)."""

    key: str
    title: str
    rank: int
    find: Callable[[RunTrace], tuple[float, list[str]]]
    note: str = ""


@dataclass
class Selection:
    """The chosen traces, and the criteria no trace satisfies."""

    picks: list[Pick] = field(default_factory=list)
    unmet: list[Criterion] = field(default_factory=list)

    def by_trace(self) -> list[tuple[RunTrace, list[Pick]]]:
        """The picks grouped by trace, in the order each trace was first chosen."""
        order: dict[str, tuple[RunTrace, list[Pick]]] = {}
        for pick in self.picks:
            order.setdefault(pick.trace.name, (pick.trace, []))[1].append(pick)
        return list(order.values())


def _ids(spans: list[Span]) -> list[str]:
    return [str(s["span_id"]) for s in spans]


def _breaker(t: RunTrace) -> tuple[float, list[str]]:
    hits = [
        s
        for s in t.spans
        if s["attrs"].get("breaker_state") not in (None, "closed")
        or s["attrs"].get("error_kind") == "circuit_open"
    ]
    return float(len(hits)), _ids(hits)


def _fallback(t: RunTrace) -> tuple[float, list[str]]:
    served = [s for s in t.of("fallback") if s["attrs"].get("outcome") == "served"]
    faults = t.of("injected_fault")
    return (float(len(served)) if faults else 0.0), _ids(faults[:2] + served)


def _memory(t: RunTrace) -> tuple[float, list[str]]:
    reads = [s for s in t.of("memory_read") if s["attrs"].get("delta", {}).get("memory_hits")]
    hits = sum(int(s["attrs"]["delta"]["memory_hits"]) for s in reads)
    return float(hits), _ids(reads[:3])


def _disambiguation(t: RunTrace) -> tuple[float, list[str]]:
    spans = t.of("disambiguation")
    delta = spans[0]["attrs"].get("delta", {}) if spans else {}
    return float(delta.get("assumptions", 0) + delta.get("entities", 0)), _ids(spans)


def _duplicate(t: RunTrace) -> tuple[float, list[str]]:
    guards = [s for s in t.of("guard") if s["name"] == "duplicate_call"]
    return float(len(guards)), _ids(guards)


def _contradiction(t: RunTrace) -> tuple[float, list[str]]:
    resolved = [s for s in t.of("resolution") if s["attrs"].get("method") != "unresolved"]
    shown = t.of("conflict")[:1] + resolved[:2]
    return float(len(resolved)), _ids(shown)


def _logged(t: RunTrace) -> bool:
    text = (project_root() / LOG).read_text(encoding="utf-8")
    return t.challenge is not None and bool(
        re.search(rf"^## Challenge {t.challenge}\b", text, re.M)
    )


def _poor_decision(t: RunTrace) -> tuple[float, list[str]]:
    """A fallback chain that failed and a later call to the same tool, in a run the log describes."""
    calls = t.of("tool_call")
    failed = [s for s in t.of("fallback") if s["attrs"].get("outcome") == "failed"]
    later = [
        s
        for s in failed
        if any(
            c["ts_start"] > s["ts_start"] and c["name"] == s["attrs"].get("primary") for c in calls
        )
    ]
    return (float(len(later)) if later and _logged(t) else 0.0), _ids(later)


def _good_selection(t: RunTrace) -> tuple[float, list[str]]:
    """Every step finished, no duplicate call, no failed fallback chain, and the agent chose its tools.

    Score: evidence records per tool call the agent chose, so a trace that gets more out of each
    decision ranks higher. A trace where memory recall made the calls has too few decisions to judge.
    """
    steps = t.of("step")
    chosen = [s for s in t.of("thought") if s["attrs"].get("action") == "call_tool"]
    failed_chain = [s for s in t.of("fallback") if s["attrs"].get("outcome") == "failed"]
    if len(chosen) < MIN_DECISIONS or failed_chain or t.of("guard"):
        return 0.0, []
    if not all(s["attrs"].get("status") == "done" for s in steps):
        return 0.0, []
    return len(t.of("evidence")) / len(chosen), _ids(chosen[:3])


CRITERIA: tuple[Criterion, ...] = (
    Criterion(
        "breaker", "Circuit-breaker trip", 0, _breaker, "needs a breaker state other than closed"
    ),
    Criterion("fallback", "Fallback recovery under injected faults (Challenge 8)", 1, _fallback),
    Criterion("memory", "Memory-driven synthesis (Challenge 7)", 2, _memory),
    Criterion(
        "disambiguation", "Disambiguation of a vague query (Challenge 6)", 3, _disambiguation
    ),
    Criterion("duplicate", "Duplicate-call block", 5, _duplicate),
    Criterion(
        "poor_decision", "Poor decision and the fix the optimization log records", 6, _poor_decision
    ),
    Criterion("contradiction", "Contradiction resolution", 4, _contradiction),
    Criterion("good_selection", "Good tool selection", 7, _good_selection),
)


def load_traces(root: Path | None = None) -> list[RunTrace]:
    """Every recorded trace with the run facts from its metrics file.

    Raw traces (``results/traces/*.trace.jsonl``) are local files and are not committed; when there are
    none, as in a fresh clone, the committed curated copies are read instead.
    """
    base = root or project_root()
    traces: list[RunTrace] = []
    paths = sorted((base / TRACE_DIR).glob("*.trace.jsonl")) or sorted(
        (base / CURATED_DIR).glob("*.trace.jsonl")
    )
    for path in paths:
        spans = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        spans.sort(key=lambda s: str(s["ts_start"]))
        name = path.name.removesuffix(".trace.jsonl")
        metrics_path = base / "results" / f"{name}.metrics.json"
        metrics = (
            json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.exists() else {}
        )
        number = re.match(r"challenge_(\d+)", name)
        traces.append(
            RunTrace(
                name=name,
                spans=tuple(spans),
                run=metrics.get("run", {}),
                generated_at=str(metrics.get("generated_at", "")),
                challenge=int(number.group(1)) if number else None,
            )
        )
    return traces


def select(traces: list[RunTrace]) -> Selection:
    """Give each criterion, scarcest first, its best trace; on a tie prefer a trace not yet chosen.

    One trace may show several behaviours: it is then shown once, under all of them.
    """
    out = Selection()
    taken: set[str] = set()
    for criterion in sorted(CRITERIA, key=lambda c: c.rank):
        scored = [(criterion.find(t), t) for t in traces]
        scored = [(r, t) for r, t in scored if r[0] > 0]
        if not scored:
            out.unmet.append(criterion)
            continue
        (score, ids), best = max(scored, key=lambda x: (x[0][0], x[1].name not in taken))
        taken.add(best.name)
        out.picks.append(Pick(criterion.key, best, tuple(ids), score))
    return out
