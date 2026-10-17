"""The router-backed judge model (P40): rotation across the judge route, fall-through, recording."""

from __future__ import annotations

from typing import Any

import pytest

from agent.llm.base import ModelResult
from ara.config import ModelCandidate, Settings
from ara.errors import AraError, LLMError
from evaluation.judge_models import JudgeReply
from scripts import judge_router
from scripts.judge_router import RouterJudge

CANDIDATES = (
    ModelCandidate(provider="groq", model="m1"),
    ModelCandidate(provider="groq", model="m2"),
    ModelCandidate(provider="gemini", model="m3"),
)


class FakeClient:
    def __init__(self, fail: set[str]) -> None:
        self.fail = fail
        self.asked: list[str] = []

    async def generate_model(self, prompt: str, schema: type, *, model: str, **_: Any) -> Any:
        self.asked.append(model)
        if model in self.fail:
            raise LLMError(f"{model} down", provider="groq", transient=True)
        return ModelResult(
            value=JudgeReply(score=3, rationale="ok"), provider="x", model=model, raw_text="{}"
        )


class FakeRouter:
    def __init__(self, client: FakeClient, candidates: tuple[ModelCandidate, ...]) -> None:
        self.client = client
        self._candidates = candidates

    def candidates(self, task: str) -> tuple[ModelCandidate, ...]:
        assert task == "judge"
        return self._candidates

    def client_for(self, candidate: ModelCandidate) -> FakeClient:
        return self.client


def open_judge(
    monkeypatch: pytest.MonkeyPatch, fail: set[str], candidates: tuple[ModelCandidate, ...]
) -> tuple[RouterJudge, FakeClient]:
    client = FakeClient(fail)
    monkeypatch.setattr(
        judge_router, "build_router", lambda *_a, **_k: FakeRouter(client, candidates)
    )
    return RouterJudge(Settings()), client


def test_each_sample_goes_to_a_different_candidate_first(monkeypatch: pytest.MonkeyPatch) -> None:
    judge, client = open_judge(monkeypatch, set(), CANDIDATES)
    with judge:
        assert [judge.identity(i) for i in range(3)] == ["groq/m1", "groq/m2", "gemini/m3"]
        models = [judge.complete("s", "p", sample=i).model for i in range(3)]
    assert models == ["groq/m1", "groq/m2", "gemini/m3"]
    assert client.asked == ["m1", "m2", "m3"]


def test_a_failing_candidate_falls_through_and_the_answering_model_is_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    judge, client = open_judge(monkeypatch, {"m2"}, CANDIDATES)
    with judge:
        completion = judge.complete("s", "p", sample=1)
    assert completion.model == "gemini/m3"
    assert client.asked == ["m2", "m3"]


def test_every_candidate_failing_raises_with_the_trail(monkeypatch: pytest.MonkeyPatch) -> None:
    judge, _ = open_judge(monkeypatch, {"m1", "m2", "m3"}, CANDIDATES)
    with judge, pytest.raises(AraError, match=r"every judge model failed.*m1 down.*m3 down"):
        judge.complete("s", "p", sample=0)


def test_no_candidate_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    judge, _ = open_judge(monkeypatch, set(), ())
    with judge:
        assert judge.identity(0) == "none"
        with pytest.raises(AraError, match="no judge model"):
            judge.complete("s", "p", sample=0)
