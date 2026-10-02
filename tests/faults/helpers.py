"""Helpers for the fault-injection tests (PRD §73).

Two things live here that the tests need and production must not have:

* :class:`CountingRunner` — a :class:`~tools.executor.ToolRunner` that records what reached it, so a
  test can prove the injector *replaced* a call rather than merely failing it afterwards. That
  distinction matters: a wrapper that called the provider and then discarded the answer would spend
  quota on every injected fault.
* :func:`observed_rate` — the sampling helper behind the rate test, kept out of the test body so the
  tolerance calculation is stated once.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from ara.models.enums import DocType, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance

__all__ = ["CountingRunner", "binomial_tolerance", "observed_rate", "seeded"]


class CountingRunner:
    """A :class:`~tools.executor.ToolRunner` that records every call it is actually given.

    Args:
        fail_with: When set, every delegated call returns this error result instead of a success, so
            a test can tell an injected failure apart from a real one.
    """

    def __init__(self, *, fail_with: ToolResult | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._fail_with = fail_with

    async def execute(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        cache_class: str | None = None,
        bypass_cache: bool = False,
    ) -> ToolResult:
        """Record the call and return a success (or the configured failure)."""
        del cache_class, bypass_cache
        self.calls.append((name, dict(args)))
        if self._fail_with is not None:
            return self._fail_with
        return ToolResult(
            tool=name,
            status=ToolStatus.OK,
            data={"echoed": "real", "length": 4},
            provenance=(
                Provenance(
                    tool=name,
                    doc_type=DocType.CALCULATION,
                    tier=1,
                    retrieved_at=datetime(2026, 10, 2, 12, 0, tzinfo=UTC),
                ),
            ),
        )

    @property
    def count(self) -> int:
        """Return how many calls were delegated through to this runner."""
        return len(self.calls)


def binomial_tolerance(probability: float, trials: int, *, sigmas: float = 4.0) -> float:
    """Return the half-width of an acceptance band for a measured rate.

    Four standard deviations of the binomial proportion. Stated as a formula rather than a magic
    number because the band has to scale with the trial count: a tolerance that was generous enough
    for 200 trials would be meaninglessly wide at 20,000, and one tuned for 20,000 would make the
    suite flaky at 200.

    At four sigmas a correct implementation fails roughly once in 15,000 runs. That is the trade:
    the test genuinely checks the rate rather than rubber-stamping it, and it stays effectively
    deterministic anyway because the RNG is seeded.
    """
    variance = probability * (1.0 - probability) / trials
    return sigmas * math.sqrt(variance)


def observed_rate(decide: Callable[[], bool], trials: int) -> float:
    """Return the fraction of ``trials`` for which ``decide()`` reported a fault.

    ``decide`` is any zero-argument callable returning a bool, which keeps this helper independent
    of how the injector happens to be driven.
    """
    hits = sum(1 for _ in range(trials) if decide())
    return hits / trials


def seeded(seed: int) -> random.Random:
    """Return a seeded generator, so a test states its seed where a reader can see it."""
    return random.Random(seed)  # noqa: S311 - reproducibility is the requirement, not secrecy
