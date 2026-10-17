"""Task-class model routing across providers (ADR-002, PRD §83 "small-model routing").

The router is the only thing the rest of ARA-1 calls. Callers name a *task class* — ``classify``,
``extract``, ``reason`` or ``judge`` — and the router picks the model, because which concrete model
is best changes whenever a provider rotates its free tier. The ordered candidate list lives in
``config/models.yaml``.

Fall-through rules, each grounded in behaviour verified on 2026-10-01 (docs/API_VIABILITY.md):

* A candidate whose provider has no API key is skipped silently. Running with only one key is a
  supported mode, not an error.
* A **transient** failure (429 rate limit, 503 high demand, timeout) moves to the next candidate.
  Gemini's flagship Flash models answered 503 on every free-tier probe, so this is the normal
  path, not an edge case.
* A **permanent** provider failure (404 retired model, 400 bad request, 401 bad key) also moves
  on, because it is a fact about that candidate rather than about the request.
* A :class:`~ara.errors.LLMResponseError` (schema violation, refusal, empty completion) moves on
  too: a different model may well satisfy the schema.
* When every candidate fails, the **first** error is raised, with the full attempt trail in its
  context. The first failure is the one that describes the preferred model, which is what an
  operator needs to see.

Retrying an individual candidate is the retry policy's job (ERR-001, P33); the router never
sleeps and never retries the same candidate twice.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import TypeVar

from pydantic import BaseModel

from agent.llm.base import LLMClient, ModelResult, TextResult
from ara.config import ModelCandidate, ModelsConfig, Settings, TaskClass, load_models_config
from ara.errors import ConfigError, LLMError

__all__ = ["LLMRouter", "RoutedAttempt"]

_ModelT = TypeVar("_ModelT", bound=BaseModel)
_ResultT = TypeVar("_ResultT")


class RoutedAttempt(BaseModel):
    """One candidate attempt, recorded for the trace and for the final error context."""

    provider: str
    model: str
    outcome: str
    detail: str | None = None


class LLMRouter:
    """Routes a task class to a concrete provider and model.

    Clients are injected rather than constructed here, so the router stays testable and holds no
    HTTP state of its own (CLAUDE.md §2).

    Args:
        clients: Provider identifier to :class:`~agent.llm.base.LLMClient`. Providers absent from
            this mapping are treated as unconfigured and skipped.
        config: Parsed ``models.yaml``.
    """

    def __init__(self, *, clients: Mapping[str, LLMClient], config: ModelsConfig) -> None:
        self._clients = dict(clients)
        self._config = config
        self._attempts: list[RoutedAttempt] = []

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        clients: Mapping[str, LLMClient],
        config: ModelsConfig | None = None,
    ) -> LLMRouter:
        """Build a router, keeping only the clients whose provider key is configured.

        Raises:
            ConfigError: If no configured provider has a client, since no task could then run.
        """
        available = {
            provider: client
            for provider, client in clients.items()
            if provider in settings.configured_llm_providers()
        }
        if not available:
            configured = ", ".join(settings.configured_llm_providers()) or "none"
            raise ConfigError(
                "No usable LLM client: none of the supplied adapters matches a configured "
                f"provider key. Configured providers: {configured}. "
                "See .env.example and docs/API_VIABILITY.md.",
                context={"supplied": ", ".join(sorted(clients))},
            )
        return cls(clients=available, config=config or load_models_config(settings.config_dir))

    @property
    def last_attempts(self) -> tuple[RoutedAttempt, ...]:
        """Return the attempt trail of the most recent call, oldest first."""
        return tuple(self._attempts)

    def candidates(self, task: TaskClass) -> tuple[ModelCandidate, ...]:
        """Return the configured candidates for ``task`` whose provider has a client."""
        return tuple(
            candidate
            for candidate in self._config.candidates(task)
            if candidate.provider in self._clients
        )

    def client_for(self, candidate: ModelCandidate) -> LLMClient:
        """Return the client of ``candidate``'s provider, for a caller that picks the candidate.

        Raises:
            ConfigError: The provider has no client.
        """
        try:
            return self._clients[candidate.provider]
        except KeyError:
            raise ConfigError(
                f"no client for provider {candidate.provider!r}", context={"model": candidate.model}
            ) from None

    async def generate(
        self,
        task: TaskClass,
        prompt: str,
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
    ) -> TextResult:
        """Return a free-text completion for ``task`` from the first candidate that answers.

        Raises:
            ConfigError: If no candidate for ``task`` has a configured provider.
            ara.errors.LLMError: If every candidate failed.
        """

        async def call(client: LLMClient, candidate: ModelCandidate) -> TextResult:
            return await client.generate(
                prompt,
                model=candidate.model,
                system=system,
                temperature=candidate.temperature,
                max_output_tokens=max_output_tokens or candidate.max_output_tokens,
                timeout_s=candidate.timeout_s,
            )

        return await self._dispatch(task, call)

    async def generate_model(
        self,
        task: TaskClass,
        prompt: str,
        schema: type[_ModelT],
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
    ) -> ModelResult[_ModelT]:
        """Return a schema-validated completion for ``task``.

        Raises:
            ConfigError: If no candidate for ``task`` has a configured provider.
            ara.errors.LLMError: If every candidate failed, including every schema violation.
        """

        async def call(client: LLMClient, candidate: ModelCandidate) -> ModelResult[_ModelT]:
            return await client.generate_model(
                prompt,
                schema,
                model=candidate.model,
                system=system,
                temperature=candidate.temperature,
                max_output_tokens=max_output_tokens or candidate.max_output_tokens,
                timeout_s=candidate.timeout_s,
            )

        return await self._dispatch(task, call)

    # ------------------------------------------------------------------ internals
    async def _dispatch(
        self,
        task: TaskClass,
        call: Callable[[LLMClient, ModelCandidate], Awaitable[_ResultT]],
    ) -> _ResultT:
        """Try each candidate for ``task`` in order until one succeeds."""
        candidates = self.candidates(task)
        self._attempts = []
        if not candidates:
            configured = ", ".join(sorted(self._clients)) or "none"
            raise ConfigError(
                f"No model candidate for task class {task!r} has a configured provider. "
                f"Configured providers: {configured}. Check config/models.yaml and your .env.",
                context={"task": task},
            )
        first_error: LLMError | None = None
        for candidate in candidates:
            client = self._clients[candidate.provider]
            try:
                result = await call(client, candidate)
            except LLMError as exc:
                self._attempts.append(
                    RoutedAttempt(
                        provider=candidate.provider,
                        model=candidate.model,
                        outcome="transient" if exc.transient else "permanent",
                        detail=exc.message,
                    )
                )
                if first_error is None:
                    first_error = exc
                continue
            self._attempts.append(
                RoutedAttempt(provider=candidate.provider, model=candidate.model, outcome="ok")
            )
            return result
        if first_error is None:  # pragma: no cover - the loop returns or records a failure
            raise ConfigError(
                f"No model candidate was attempted for task class {task!r}.",
                context={"task": task},
            )
        trail = "; ".join(
            f"{attempt.provider}/{attempt.model}={attempt.outcome}" for attempt in self._attempts
        )
        raise type(first_error)(
            f"All {len(candidates)} model candidates for task {task!r} failed. "
            f"First failure: {first_error.message}",
            provider=first_error.provider,
            model=first_error.model,
            status_code=first_error.status_code,
            retry_after_s=first_error.retry_after_s,
            transient=any(attempt.outcome == "transient" for attempt in self._attempts),
            context={"task": task, "attempts": trail},
        )
