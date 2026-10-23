"""Run a challenge with failures injected (the blueprint's ``scripts/inject_failures.py``; P57).

    python -m scripts.inject_failures --challenge 8 --offline-replay --seed 7
    python -m scripts.inject_failures --query "Describe Microsoft." --inject-faults baseline --live

Failure injection is a property of a run, not a separate program, so it lives on the challenge
runner as ``--inject-faults PROFILE`` and ``--seed N`` (profiles in ``config/faults.yaml``; the
injector is ``agent/fault_injection.py`` and sits inside the executor's attempt so that retry, the
breaker and the fallback chains see the faults, ADR-136). This module is the blueprint's name for
that entry point: it is the same command.
"""

from __future__ import annotations

from scripts.run_challenge import app, main

__all__ = ["app", "main"]

if __name__ == "__main__":
    app()
