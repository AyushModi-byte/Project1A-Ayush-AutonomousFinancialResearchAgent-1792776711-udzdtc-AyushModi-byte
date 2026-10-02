"""Suite-wide pytest configuration.

Two guarantees this file provides:

* Tests marked ``@pytest.mark.live`` call real external APIs and are skipped unless ``ARA_LIVE``
  is ``"1"`` (CLAUDE.md §2).
* No test ever reads the developer's real ``.env`` or inherited credentials. ``isolated_env``
  strips every ARA-1 environment variable, and ``make_settings`` constructs
  :class:`~ara.config.Settings` with ``_env_file=None``, so a test asserting "no key configured"
  behaves the same on a developer machine as in CI.
"""

import os
import random
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from agent.fault_injection import FaultConfig, FaultInjector
from ara.config import Settings, get_settings
from ara.tracing import Tracer
from tests.faults.helpers import CountingRunner
from tests.fixtures.tools import FakeClock, FakeSleeper

LIVE_ENV_VAR = "ARA_LIVE"

#: Seed shared by every test that needs randomness, so a CI failure reproduces locally.
DEFAULT_TEST_SEED = 20261002

#: Every environment variable ara.config reads. Cleared for the duration of each test.
_ARA_ENV_VARS = (
    "GOOGLE_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "MISTRAL_API_KEY",
    "FMP_API_KEY",
    "TAVILY_API_KEY",
    "ALPHAVANTAGE_API_KEY",
    "NEWSAPI_KEY",
    "SEC_CONTACT_EMAIL",
    "SEC_APP_NAME",
    "CONFIG_DIR",
    "DATA_DIR",
    "RESULTS_DIR",
    "CHROMA_DIR",
    "LOG_LEVEL",
    "EMBEDDING_MODEL",
    LIVE_ENV_VAR,
)


def live_enabled() -> bool:
    """Return True when live (networked) tests have been explicitly opted into."""
    return os.environ.get(LIVE_ENV_VAR) == "1"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip ``live``-marked tests unless ARA_LIVE=1."""
    if live_enabled():
        return
    skip_live = pytest.mark.skip(reason=f"live test: set {LIVE_ENV_VAR}=1 to run")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture(autouse=True)
def isolated_env(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Isolate every offline test from the developer's environment and ``.env`` file.

    Clearing ``env_file`` in ``Settings.model_config`` is what stops a real ``.env`` from leaking
    in: ``monkeypatch.setitem`` restores the original value afterwards, so nothing persists past
    the test.

    ``live``-marked tests are exempt, because their whole purpose is to use the real credentials.
    """
    if request.node.get_closest_marker("live") is None:
        for name in _ARA_ENV_VARS:
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def make_settings() -> Callable[..., Settings]:
    """Return a factory building :class:`Settings`, isolated by :func:`isolated_env`."""

    def factory(**overrides: Any) -> Settings:
        return Settings(**overrides)

    return factory


@pytest.fixture
def repo_config_dir() -> Path:
    """Return the repository's real ``config/`` directory, for validating the shipped YAML."""
    return Path(__file__).resolve().parent.parent / "config"


# --------------------------------------------------------------------------- determinism fixtures
# CLAUDE.md §2 requires deterministic tests: seeded RNG, injected clock, no real sleeps. These three
# fixtures are the shared way to get that, so a test does not hand-roll its own and drift.


@pytest.fixture
def fake_clock() -> FakeClock:
    """A clock the test advances by hand, for TTLs, deadlines and latency arithmetic."""
    return FakeClock()


@pytest.fixture
def fake_sleeper(fake_clock: FakeClock) -> FakeSleeper:
    """A sleeper that advances :func:`fake_clock` instead of waiting, so no test sleeps for real."""
    return FakeSleeper(fake_clock)


@pytest.fixture
def seeded_rng() -> random.Random:
    """A generator seeded with :data:`DEFAULT_TEST_SEED`.

    One shared seed so that a failure reported from CI is reproducible locally without the test
    having to print its seed.
    """
    return random.Random(DEFAULT_TEST_SEED)  # noqa: S311 - determinism, not secrecy


@pytest.fixture
def injected_registry(
    fake_clock: FakeClock,
) -> Callable[..., tuple[FaultInjector, CountingRunner]]:
    """Return a factory building a :class:`~agent.fault_injection.FaultInjector` over a test runner.

    Yields the injector *and* the runner it wraps, because most assertions need both: what the
    injector returned, and whether the underlying call was made at all. An injected fault must
    replace the call, not follow it, or every rehearsed failure would still spend quota.
    """

    def factory(
        config: FaultConfig | None = None,
        *,
        tracer: Tracer | None = None,
        rng: random.Random | None = None,
    ) -> tuple[FaultInjector, CountingRunner]:
        runner = CountingRunner()
        injector = FaultInjector(runner, config=config, tracer=tracer, clock=fake_clock, rng=rng)
        return injector, runner

    return factory
