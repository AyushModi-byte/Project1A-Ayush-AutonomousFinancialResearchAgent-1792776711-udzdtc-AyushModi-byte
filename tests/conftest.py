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
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from ara.config import Settings, get_settings

LIVE_ENV_VAR = "ARA_LIVE"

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
