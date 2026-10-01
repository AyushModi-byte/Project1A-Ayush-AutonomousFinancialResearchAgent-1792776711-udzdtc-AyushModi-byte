"""Tests for task-class routing and cross-provider fall-through."""

from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import pytest
from pydantic import BaseModel

from agent.llm.base import LLMClient, ModelResult, TextResult, TokenUsage
from agent.llm.router import LLMRouter
from ara.config import ModelsConfig, Settings
from ara.errors import (
    ConfigError,
    LLMError,
    LLMRateLimitError,
    LLMResponseError,
    LLMUnavailableError,
)

_ModelT = TypeVar("_ModelT", bound=BaseModel)

DUMMY_CREDENTIAL = "test-key-not-real"


class Answer(BaseModel):
    """Schema used by the structured routing tests."""

    label: str


class FakeClient:
    """Scripted :class:`LLMClient` that records calls and replays queued outcomes."""

    def __init__(self, provider: str, *, outcomes: list[object] | None = None) -> None:
        self._provider = provider
        self._outcomes = list(outcomes or [])
        self.calls: list[str] = []
        self.closed = False

    @property
    def provider(self) -> str:
        return self._provider

    def _next(self, model: str) -> object:
        self.calls.append(model)
        if not self._outcomes:
            return "ok"
        return self._outcomes.pop(0)

    async def generate(
        self,
        prompt: str,
        *,
        model: str,
        system: str | None = None,
        temperature: float = 0.0,
        max_output_tokens: int = 1024,
        timeout_s: float = 60.0,
    ) -> TextResult:
        outcome = self._next(model)
        if isinstance(outcome, Exception):
            raise outcome
        return TextResult(
            text=f"{self._provider}:{model}",
            provider=self._provider,
            model=model,
            usage=TokenUsage(input_tokens=1, output_tokens=1, total_tokens=2),
        )

    async def generate_model(
        self,
        prompt: str,
        schema: type[_ModelT],
        *,
        model: str,
        system: str | None = None,
        temperature: float = 0.0,
        max_output_tokens: int = 1024,
        timeout_s: float = 60.0,
    ) -> ModelResult[_ModelT]:
        outcome = self._next(model)
        if isinstance(outcome, Exception):
            raise outcome
        return ModelResult[_ModelT](
            value=schema.model_validate({"label": f"{self._provider}:{model}"}),
            provider=self._provider,
            model=model,
        )

    async def aclose(self) -> None:
        self.closed = True


def write_models_yaml(directory: Path, body: str) -> ModelsConfig:
    """Write a models.yaml into ``directory`` and load it."""
    from ara.config import load_models_config

    (directory / "models.yaml").write_text(body, encoding="utf-8")
    return load_models_config(directory)


TWO_PROVIDER_YAML = """
routes:
  classify:
    - {provider: groq, model: fast-a}
    - {provider: gemini, model: lite-a}
  extract:
    - {provider: gemini, model: lite-a}
    - {provider: groq, model: fast-a}
  reason:
    - {provider: gemini, model: lite-a}
    - {provider: groq, model: fast-a}
  judge:
    - {provider: groq, model: fast-a}
    - {provider: gemini, model: lite-a}
"""


@pytest.fixture
def config(tmp_path: Path) -> ModelsConfig:
    """Two providers, two candidates per task class."""
    return write_models_yaml(tmp_path, TWO_PROVIDER_YAML)


# --------------------------------------------------------------------------- selection
async def test_first_candidate_wins(config: ModelsConfig) -> None:
    groq, gemini = FakeClient("groq"), FakeClient("gemini")
    router = LLMRouter(clients={"groq": groq, "gemini": gemini}, config=config)
    result = await router.generate("classify", "label this")
    assert result.text == "groq:fast-a"
    assert gemini.calls == []
    assert router.last_attempts[0].outcome == "ok"


async def test_task_class_changes_the_provider(config: ModelsConfig) -> None:
    router = LLMRouter(
        clients={"groq": FakeClient("groq"), "gemini": FakeClient("gemini")}, config=config
    )
    assert (await router.generate("reason", "think")).provider == "gemini"
    assert (await router.generate("judge", "score")).provider == "groq"


async def test_structured_routing_returns_a_validated_model(config: ModelsConfig) -> None:
    router = LLMRouter(clients={"groq": FakeClient("groq")}, config=config)
    result = await router.generate_model("classify", "label", Answer)
    assert result.value.label == "groq:fast-a"


async def test_candidate_parameters_are_passed_through(tmp_path: Path) -> None:
    config = write_models_yaml(
        tmp_path,
        """
routes:
  classify:
    - {provider: groq, model: m, temperature: 0.7, max_output_tokens: 99, timeout_s: 12.5}
  extract:
    - {provider: groq, model: m}
  reason:
    - {provider: groq, model: m}
  judge:
    - {provider: groq, model: m}
""",
    )
    recorded: dict[str, object] = {}

    class Recorder(FakeClient):
        async def generate(self, prompt: str, **kwargs: object) -> TextResult:
            recorded.update(kwargs)
            return TextResult(text="ok", provider="groq", model="m")

    router = LLMRouter(clients={"groq": Recorder("groq")}, config=config)
    await router.generate("classify", "hi")
    assert recorded["temperature"] == pytest.approx(0.7)
    assert recorded["max_output_tokens"] == 99
    assert recorded["timeout_s"] == pytest.approx(12.5)


async def test_explicit_max_output_tokens_overrides_the_candidate(config: ModelsConfig) -> None:
    recorded: dict[str, object] = {}

    class Recorder(FakeClient):
        async def generate(self, prompt: str, **kwargs: object) -> TextResult:
            recorded.update(kwargs)
            return TextResult(text="ok", provider="groq", model="fast-a")

    router = LLMRouter(clients={"groq": Recorder("groq")}, config=config)
    await router.generate("classify", "hi", max_output_tokens=7)
    assert recorded["max_output_tokens"] == 7


# --------------------------------------------------------------------------- fall-through
async def test_unconfigured_provider_is_skipped_silently(config: ModelsConfig) -> None:
    """Running with a single provider key is a supported mode, not an error."""
    gemini = FakeClient("gemini")
    router = LLMRouter(clients={"gemini": gemini}, config=config)
    result = await router.generate("classify", "label")
    assert result.provider == "gemini"
    assert [candidate.provider for candidate in router.candidates("classify")] == ["gemini"]


async def test_transient_failure_falls_through_to_the_next_provider(config: ModelsConfig) -> None:
    """The Gemini 503 case: the preferred model is capacity-gated, so move on."""
    groq = FakeClient(
        "groq", outcomes=[LLMUnavailableError("503", provider="groq", model="fast-a")]
    )
    gemini = FakeClient("gemini")
    router = LLMRouter(clients={"groq": groq, "gemini": gemini}, config=config)
    result = await router.generate("classify", "label")
    assert result.provider == "gemini"
    outcomes = [attempt.outcome for attempt in router.last_attempts]
    assert outcomes == ["transient", "ok"]


async def test_permanent_model_failure_also_falls_through(config: ModelsConfig) -> None:
    """A retired model (404) is a fact about the candidate, not about the request."""
    groq = FakeClient(
        "groq",
        outcomes=[LLMError("retired", provider="groq", model="fast-a", status_code=404)],
    )
    router = LLMRouter(clients={"groq": groq, "gemini": FakeClient("gemini")}, config=config)
    assert (await router.generate("classify", "label")).provider == "gemini"
    assert router.last_attempts[0].outcome == "permanent"


async def test_schema_violation_falls_through_to_another_model(config: ModelsConfig) -> None:
    groq = FakeClient(
        "groq", outcomes=[LLMResponseError("bad json", provider="groq", model="fast-a")]
    )
    router = LLMRouter(clients={"groq": groq, "gemini": FakeClient("gemini")}, config=config)
    result = await router.generate_model("classify", "label", Answer)
    assert result.provider == "gemini"


async def test_all_candidates_failing_raises_the_first_error_with_the_trail(
    config: ModelsConfig,
) -> None:
    groq = FakeClient(
        "groq", outcomes=[LLMRateLimitError("quota gone", provider="groq", model="fast-a")]
    )
    gemini = FakeClient(
        "gemini", outcomes=[LLMUnavailableError("high demand", provider="gemini", model="lite-a")]
    )
    router = LLMRouter(clients={"groq": groq, "gemini": gemini}, config=config)
    with pytest.raises(LLMRateLimitError) as excinfo:
        await router.generate("classify", "label")
    assert "quota gone" in excinfo.value.message
    assert "All 2 model candidates" in excinfo.value.message
    assert excinfo.value.context["attempts"] == "groq/fast-a=transient; gemini/lite-a=transient"
    assert excinfo.value.transient is True


async def test_aggregate_error_is_permanent_when_every_failure_was_permanent(
    config: ModelsConfig,
) -> None:
    clients = {
        "groq": FakeClient(
            "groq", outcomes=[LLMError("bad request", provider="groq", transient=False)]
        ),
        "gemini": FakeClient(
            "gemini", outcomes=[LLMError("retired", provider="gemini", transient=False)]
        ),
    }
    router = LLMRouter(clients=clients, config=config)
    with pytest.raises(LLMError) as excinfo:
        await router.generate("classify", "label")
    assert excinfo.value.transient is False


async def test_no_candidate_for_the_task_is_a_config_error(tmp_path: Path) -> None:
    config = write_models_yaml(
        tmp_path,
        """
routes:
  classify:
    - {provider: mistral, model: m}
  extract:
    - {provider: groq, model: m}
  reason:
    - {provider: groq, model: m}
  judge:
    - {provider: groq, model: m}
""",
    )
    router = LLMRouter(clients={"groq": FakeClient("groq")}, config=config)
    with pytest.raises(ConfigError) as excinfo:
        await router.generate("classify", "label")
    assert "classify" in str(excinfo.value)
    assert "config/models.yaml" in str(excinfo.value)


# --------------------------------------------------------------------------- construction
def test_from_settings_keeps_only_configured_providers(
    monkeypatch: pytest.MonkeyPatch,
    make_settings: Callable[..., Settings],
    config: ModelsConfig,
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", DUMMY_CREDENTIAL)
    settings = make_settings()
    router = LLMRouter.from_settings(
        settings,
        clients={"groq": FakeClient("groq"), "gemini": FakeClient("gemini")},
        config=config,
    )
    assert [candidate.provider for candidate in router.candidates("classify")] == ["groq"]


def test_from_settings_without_any_key_is_a_config_error(
    make_settings: Callable[..., Settings], config: ModelsConfig
) -> None:
    with pytest.raises(ConfigError) as excinfo:
        LLMRouter.from_settings(
            make_settings(), clients={"groq": FakeClient("groq")}, config=config
        )
    assert "API_VIABILITY" in str(excinfo.value)


def test_fake_client_satisfies_the_protocol() -> None:
    """Guards the test double itself against drifting from the interface."""
    client: LLMClient = FakeClient("groq")
    assert client.provider == "groq"
