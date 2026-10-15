"""Claim classification (P31; Blueprint §10 stage 2): which kind of check a claim needs.

A claim is one of numeric, entity, temporal, qualitative or interpretation. The class decides what
is *required* of the claim, not what is checked: policy, citation and entity checks run on every
claim that has something to check.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final

from ara.models.enums import ClaimKind
from ara.models.report import Claim

__all__ = ["ClaimClass", "classify", "fiscal_labels"]

_FISCAL: Final = re.compile(r"\bFY\d{4}(?:Q[1-4]|H[12])?\b|\bfiscal\s+(?:year\s+)?\d{4}\b", re.I)


class ClaimClass(StrEnum):
    """What a claim asserts."""

    NUMERIC = "numeric"
    ENTITY = "entity"
    TEMPORAL = "temporal"
    QUALITATIVE = "qualitative"
    INTERPRETATION = "interpretation"


def fiscal_labels(text: str) -> list[str]:
    """Return the fiscal-period labels written in ``text``, as written."""
    return [m.group(0) for m in _FISCAL.finditer(text)]


def classify(claim: Claim, *, has_figures: bool) -> ClaimClass:
    """Return the class of ``claim``.

    Args:
        claim: The claim.
        has_figures: Whether the sweep found a figure in its text.
    """
    if claim.kind is ClaimKind.INTERPRETATION:
        return ClaimClass.INTERPRETATION
    if claim.numeric is not None or has_figures:
        return ClaimClass.NUMERIC
    if claim.period is not None or fiscal_labels(claim.text):
        return ClaimClass.TEMPORAL
    if claim.entity_id is not None:
        return ClaimClass.ENTITY
    return ClaimClass.QUALITATIVE
