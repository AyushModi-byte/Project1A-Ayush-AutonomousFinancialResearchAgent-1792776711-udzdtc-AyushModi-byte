"""Suite-wide pytest configuration.

Tests marked ``@pytest.mark.live`` call real external APIs and are skipped unless the
environment variable ``ARA_LIVE`` is ``"1"`` (CLAUDE.md §2).
"""

import os

import pytest

LIVE_ENV_VAR = "ARA_LIVE"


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
