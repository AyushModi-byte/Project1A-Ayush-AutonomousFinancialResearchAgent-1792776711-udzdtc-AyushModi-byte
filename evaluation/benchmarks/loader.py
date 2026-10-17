"""Load and validate the gold summaries (P41).

``load_gold`` reads every ``gold/*.yaml``. A summary that breaks the rules is **refused with every
problem listed**, never loaded in part: a gold fact without an accession number must not quietly
become a yardstick. A ``NOT_AUTHORED`` stub loads and stays flagged, so the benchmark metrics can
say "not authored" instead of inventing a comparison.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import ValidationError

from ara.errors import EvaluationError
from evaluation.benchmarks.models import (
    BenchmarkRules,
    GoldStatus,
    GoldSummary,
    load_rules,
)

__all__ = ["GOLD_DIR", "GoldSet", "load_gold", "validate_file"]

GOLD_DIR: Final[Path] = Path(__file__).parent / "gold"


@dataclass(frozen=True, slots=True)
class GoldSet:
    """The loaded summaries by ticker."""

    summaries: Mapping[str, GoldSummary]

    def for_entities(self, entities: Iterable[Mapping[str, Any]]) -> GoldSummary | None:
        """Return the summary of the first company entity of a run that has one."""
        for entity in entities:
            ticker = str(entity.get("ticker") or "").upper()
            if ticker in self.summaries:
                return self.summaries[ticker]
        return None

    def authored(self) -> tuple[GoldSummary, ...]:
        """Return the summaries a person has written."""
        return tuple(s for s in self.summaries.values() if s.status is GoldStatus.AUTHORED)


def validate_file(path: Path, rules: BenchmarkRules | None = None) -> tuple[GoldSummary, list[str]]:
    """Parse one file and return ``(summary, problems)``.

    Raises:
        ara.errors.EvaluationError: The file is unreadable or is not a gold summary at all.
    """
    rules = rules or load_rules()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        summary = GoldSummary.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise EvaluationError(f"cannot read {path.name}: {str(exc)[:200]}") from exc
    except ValidationError as exc:
        reasons = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:8]
        )
        raise EvaluationError(f"{path.name} is not a valid gold summary: {reasons}") from exc
    return summary, summary.problems(rules)


def load_gold(directory: Path | None = None, rules: BenchmarkRules | None = None) -> GoldSet:
    """Load every summary under ``directory``.

    Raises:
        ara.errors.EvaluationError: A file is invalid, breaks the rules, or two share a ticker.
    """
    folder = directory or GOLD_DIR
    rules = rules or load_rules()
    summaries: dict[str, GoldSummary] = {}
    problems: list[str] = []
    for path in sorted(folder.glob("*.yaml")):
        summary, found = validate_file(path, rules)
        problems += [f"{path.name}: {p}" for p in found]
        key = summary.ticker.upper()
        if key in summaries:
            problems.append(f"{path.name}: ticker {key} is already defined")
        summaries[key] = summary
    if problems:
        raise EvaluationError(
            "the gold benchmark is invalid: " + "; ".join(problems),
            context={"problems": len(problems)},
        )
    return GoldSet(summaries)
