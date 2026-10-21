"""FinBERT loads once even when the first caller is cancelled by a timeout (P46)."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from ara.errors import ToolUnavailableError
from tools.sentiment_scorers import FinBertScorer

_ROW = [
    {"label": "positive", "score": 0.7},
    {"label": "negative", "score": 0.1},
    {"label": "neutral", "score": 0.2},
]


def _factory(release: threading.Event, loads: list[str]) -> Any:
    def factory(model: str) -> Any:
        loads.append(model)
        release.wait(timeout=5)
        return lambda texts: [_ROW for _ in texts]

    return factory


async def test_a_cancelled_first_call_does_not_restart_the_load() -> None:
    release = threading.Event()
    loads: list[str] = []
    scorer = FinBertScorer(factory=_factory(release, loads))
    first = asyncio.create_task(scorer.score(["a"]))
    await asyncio.sleep(0.05)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    scores = await scorer.score(["b"])
    assert len(loads) == 1
    assert scores[0].score == pytest.approx(0.6)
    assert scorer.loaded


async def test_a_failed_load_is_retried_by_the_next_call() -> None:
    calls: list[int] = []

    def factory(_model: str) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise OSError("no weights")
        return lambda texts: [_ROW for _ in texts]

    scorer = FinBertScorer(factory=factory)
    with pytest.raises(ToolUnavailableError):
        await scorer.score(["a"])
    assert len(await scorer.score(["a"])) == 1
    assert len(calls) == 2
