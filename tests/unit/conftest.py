"""Unit-test fixtures shared across modules (P15)."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator

import pytest
import structlog

from tests.unit.episodic_support import OPEN_STORES
from tests.unit.memory_support import OPEN_RIGS


@pytest.fixture(autouse=True)
def _close_memory_rigs() -> Iterator[None]:
    """Close the structured (SQLite) stores any memory test opened, so no handle leaks."""
    yield
    while OPEN_RIGS:
        OPEN_RIGS.pop().structured.close()
    while OPEN_STORES:
        with contextlib.suppress(Exception):
            OPEN_STORES.pop().close()


@pytest.fixture(autouse=True)
def _restore_logging_defaults() -> Iterator[None]:
    """Undo any ``configure_logging`` a test (the CLI runs one) left bound to a captured stream.

    pytest closes its captured stderr after each test; a later test that logged through a
    configuration still pointing at it would fail with "I/O operation on closed file".
    """
    yield
    structlog.reset_defaults()
