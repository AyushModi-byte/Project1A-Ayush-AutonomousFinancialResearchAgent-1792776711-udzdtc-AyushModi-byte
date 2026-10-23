"""What the final evaluation report reads (P53): evaluations, badges and tool evidence.

Every value comes from a ``results/challenge_N.metrics.json`` (the runner output), a state file or a
trace; nothing is typed in. ``official`` is the newest evaluation of each challenge, as the
dashboard does, and ``seeded`` is the second Challenge 7 run, kept apart because it is a different
experiment (memory pre-filled by ``scripts/seed_corpus.py``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ara.config import project_root
from evaluation.badges import BadgeOutcome, ChallengeData, evaluate_badges
from evaluation.dashboard import DashboardEntry, collect, latest_per_challenge, load_entry
from evaluation.run_models import EvaluationReport
from evaluation.scoring_config import ScoringConfig, load_scoring_config
from evaluation.specs import MetricSpecs, load_specs

__all__ = ["FinalData", "load_final_data", "tools_with_data"]

DATA_STATUSES = frozenset({"ok", "partial", "fallback"})


@dataclass(frozen=True)
class FinalData:
    """Everything the report renders."""

    root: Path
    official: dict[int, DashboardEntry]
    seeded: DashboardEntry | None
    specs: MetricSpecs
    config: ScoringConfig
    tools: dict[int, frozenset[str]]
    badges: tuple[BadgeOutcome, ...]
    badges_seeded: tuple[BadgeOutcome, ...]

    def report(self, challenge: int) -> EvaluationReport:
        """The official evaluation of ``challenge``."""
        return self.official[challenge].report


def tools_with_data(trace: Path) -> frozenset[str]:
    """Tools with at least one ``tool_call`` span that returned data (ok, partial or fallback)."""
    if not trace.exists():
        return frozenset()
    found: set[str] = set()
    for line in trace.read_text(encoding="utf-8").splitlines():
        span = json.loads(line)
        if span["kind"] == "tool_call" and span["attrs"].get("status") in DATA_STATUSES:
            found.add(str(span["attrs"].get("tool")))
    return frozenset(found)


def _data(
    entries: dict[int, DashboardEntry], tools: dict[int, frozenset[str]]
) -> dict[int, ChallengeData]:
    out: dict[int, ChallengeData] = {}
    for number, entry in entries.items():
        score = entry.report.score
        if score is None:
            continue
        results = {o.result.metric_id: o.result for o in entry.report.outcomes}
        out[number] = ChallengeData(results, score, tools.get(number, frozenset()))
    return out


def load_final_data(root: Path | None = None) -> FinalData:
    """Load the eight official evaluations, the seeded Challenge 7 run, and the cross-run badges."""
    base = root or project_root()
    results = base / "results"
    latest = latest_per_challenge(collect(results))
    official = {n: e for n, e in latest.items() if n is not None}
    seeded_path = results / "challenge_7_seeded.metrics.json"
    seeded = load_entry(seeded_path, "seeded") if seeded_path.exists() else None
    tools = {
        n: tools_with_data(results / "traces" / f"challenge_{n}.trace.jsonl") for n in official
    }
    config, specs = load_scoring_config(), load_specs()
    badges = evaluate_badges(config, specs, _data(official, tools))
    with_seed = dict(official)
    seeded_tools = dict(tools)
    if seeded is not None:
        with_seed[7] = seeded
        seeded_tools[7] = tools_with_data(results / "traces" / "challenge_7_seeded.trace.jsonl")
    badges_seeded = evaluate_badges(config, specs, _data(with_seed, seeded_tools))
    return FinalData(base, official, seeded, specs, config, tools, badges, badges_seeded)
