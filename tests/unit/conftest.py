"""Unit-test fixtures shared across modules (P15)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.unit.memory_support import OPEN_RIGS


@pytest.fixture(autouse=True)
def _close_memory_rigs() -> Iterator[None]:
    """Close the structured (SQLite) stores any memory test opened, so no handle leaks."""
    yield
    while OPEN_RIGS:
        OPEN_RIGS.pop().structured.close()
