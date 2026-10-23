"""Shared helpers and fixtures for test_long_term_memory and its parts (split in P57)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.unit.memory_support import Rig, make_rig

SEC_ARGS = {"ticker": "ALFA", "filing_type": "10-K", "year": 2025, "section": "risk_factors"}


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return make_rig(tmp_path)


__all__ = ["SEC_ARGS", "rig"]
