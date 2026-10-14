"""Score conflict detection on the labelled fixture set and record the numbers (P28).

Runs ``tests/unit/conflict_eval.evaluate`` over ``tests/fixtures/conflicts/labelled.yaml`` and
writes
``results/conflict_detection_eval_<date>.json``: the confusion counts, precision and recall of the
conflict / no-conflict decision, cause, finding and flag accuracy, the thresholds the test enforces
and the cases that disagreed with their label (none, when the engine and the labels agree).

    python scripts/eval_conflicts.py

The labels are hand-written from the specification beside a synthetic evidence set, so the numbers
measure agreement with that reading, not accuracy on the world (docs/synthesis.md "Detection:
evaluation"; TD-161).
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from ara.config import project_root
from tests.unit.conflict_eval import THRESHOLDS, evaluate


def main() -> Path:
    """Run the evaluation and write the results file; return its path."""
    report = asyncio.run(evaluate())
    now = datetime.now(UTC)
    out = project_root() / "results" / f"conflict_detection_eval_{now.date().isoformat()}.json"
    payload = {
        "generated_at": now.isoformat(),
        "fixture": "tests/fixtures/conflicts/labelled.yaml",
        "thresholds": THRESHOLDS,
        "met": all(getattr(report, name) >= floor for name, floor in THRESHOLDS.items()),
        "report": report.model_dump(),
        "caveat": (
            "Labels were written by the engine's author from PRD §35-§37 and Blueprint §8 before "
            "each case was run; a perfect score is agreement with that reading, not accuracy "
            "against real disagreements. See tests/component/test_conflicts_real.py for real data."
        ),
    }
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    print(main())
