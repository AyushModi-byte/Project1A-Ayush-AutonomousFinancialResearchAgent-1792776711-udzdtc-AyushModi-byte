"""The committed metrics can be recomputed from the committed run artefacts (P57)."""

from __future__ import annotations

import pytest

from ara.config import project_root
from scripts.reproduce_metrics import compare


@pytest.mark.parametrize("challenge", range(1, 9))
def test_the_automated_metrics_of_a_challenge_reproduce_exactly(challenge: int) -> None:
    compared, differences = compare(project_root(), challenge)
    assert compared >= 12
    assert differences == []
