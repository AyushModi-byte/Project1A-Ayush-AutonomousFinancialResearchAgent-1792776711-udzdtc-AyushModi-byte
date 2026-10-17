"""The judge's model port over the LLM router (P40).

``evaluation`` cannot import the LLM layer, so the live judge lives here. Sample ``i`` goes first to
candidate ``i`` of the ``judge`` route (``config/models.yaml``: three models from three families,
so the median of three is a median across models, which limits one model's bias, R8) and falls
through to the next candidates when that one fails. Every reply is validated against
:class:`~evaluation.judge_models.JudgeReply`; the model that actually answered is recorded.
"""

from __future__ import annotations

import asyncio
from types import TracebackType

import httpx

from agent.llm.router import LLMRouter
from ara.config import ModelCandidate, Settings
from ara.errors import AraError, LLMError
from evaluation.judge_models import JudgeCompletion, JudgeReply
from graph.wiring import build_router

__all__ = ["RouterJudge"]


class RouterJudge:
    """A :class:`~evaluation.judge_models.JudgeModel` over a live router (a context manager)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._runner: asyncio.Runner | None = None
        self._http: httpx.AsyncClient | None = None
        self._router: LLMRouter | None = None

    def __enter__(self) -> RouterJudge:
        """Open the event loop, HTTP client and router."""
        self._runner = asyncio.Runner()
        self._http = httpx.AsyncClient()
        self._router = build_router(self._settings, self._http)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the HTTP client and the event loop."""
        if self._runner is not None and self._http is not None:
            self._runner.run(self._http.aclose())
        if self._runner is not None:
            self._runner.close()

    def _ordered(self, sample: int) -> list[ModelCandidate]:
        assert self._router is not None  # noqa: S101 - set by __enter__
        candidates = list(self._router.candidates("judge"))
        shift = sample % len(candidates) if candidates else 0
        return candidates[shift:] + candidates[:shift]

    def identity(self, sample: int) -> str:
        """Return the provider and model sample ``sample`` goes to first."""
        ordered = self._ordered(sample)
        return f"{ordered[0].provider}/{ordered[0].model}" if ordered else "none"

    def complete(self, system: str, prompt: str, *, sample: int) -> JudgeCompletion:
        """Ask the sample's model, then the others in turn, for a validated reply."""
        assert self._router is not None  # noqa: S101
        assert self._runner is not None  # noqa: S101
        router, runner = self._router, self._runner
        ordered = self._ordered(sample)
        if not ordered:
            raise AraError("no judge model is configured (config/models.yaml, .env)")
        errors: list[str] = []
        for candidate in ordered:
            try:
                result = runner.run(
                    router.client_for(candidate).generate_model(
                        prompt,
                        JudgeReply,
                        model=candidate.model,
                        system=system,
                        temperature=candidate.temperature,
                        max_output_tokens=candidate.max_output_tokens,
                        timeout_s=candidate.timeout_s,
                    )
                )
            except LLMError as exc:
                errors.append(f"{candidate.model}: {exc.message[:120]}")
                continue
            return JudgeCompletion(
                model=f"{candidate.provider}/{candidate.model}", reply=result.value
            )
        raise AraError("every judge model failed: " + "; ".join(errors))
