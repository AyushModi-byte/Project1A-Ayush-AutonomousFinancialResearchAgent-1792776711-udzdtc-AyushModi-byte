"""A scripted judge model for the P40 tests: recorded replies, no network (CLAUDE.md §0.2)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ara.errors import AraError
from evaluation.judge_models import JudgeCompletion, JudgeItem, JudgeReply


def reply(score: int, *quotes: str, rationale: str = "recorded reasoning") -> JudgeReply:
    return JudgeReply(
        score=score,
        items=tuple(JudgeItem(quote=q, note="recorded note") for q in quotes),
        rationale=rationale,
    )


class ScriptedModel:
    """Answers sample ``i`` with ``replies[i]`` (an ``AraError`` instance is raised instead)."""

    def __init__(
        self,
        replies: list[JudgeReply | AraError] | Callable[[str, int], JudgeReply],
        models: tuple[str, ...] = ("fam-a/m1", "fam-b/m2", "fam-c/m3"),
    ) -> None:
        self._replies = replies
        self._models = models
        self.calls: list[dict[str, Any]] = []

    def identity(self, sample: int) -> str:
        return self._models[sample % len(self._models)]

    def complete(self, system: str, prompt: str, *, sample: int) -> JudgeCompletion:
        self.calls.append({"system": system, "prompt": prompt, "sample": sample})
        item = (
            self._replies(prompt, sample)
            if callable(self._replies)
            else self._replies[sample % len(self._replies)]
        )
        if isinstance(item, AraError):
            raise item
        return JudgeCompletion(model=self.identity(sample), reply=item)
