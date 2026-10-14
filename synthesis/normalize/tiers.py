"""Source-reliability tiers for evidence (P27; PRD §34; SYN-001; ERROR_LOG E2).

Loads and validates ``config/source_tiers.yaml`` and answers three questions about a piece of
evidence: *which tier is it* (:meth:`TierTable.decide`), *how much does that tier weigh*
(:meth:`TierTable.weight`), and *may a number resting on it stand alone*
(:meth:`TierTable.meets_numeric_floor`).

**Who decides the tier.** A document type that is itself authoritative is fixed: a 10-K is tier 1
whoever fetched it, and a tool that declares something else is overruled with a note. Where the tool
knows better than the type - a financial-API provider has its own tier, a web page has its
publisher's - the declared tier is used. Where the tool declared nothing, the type's conservative
default applies and the decision says it was a default, not a judgement.

**Validation.** The file is hand-edited and a wrong tier changes which source wins a conflict, so
it is checked at load: tiers 1-5 each present once, weights in [0, 1] and never increasing with the
tier number (the corrected E2 order cannot be reintroduced by a weight edit), every document type a
real :class:`~ara.models.enums.DocType`, every tier in 1-5.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ara.errors import ConfigError
from ara.models.enums import DocType
from synthesis.normalize.config import read_yaml

__all__ = ["TierDecision", "TierTable", "load_tier_table"]

TIERS_FILE: Final[str] = "source_tiers.yaml"
Basis = Literal["doc_type", "declared", "default"]


@dataclass(frozen=True, slots=True)
class TierDecision:
    """The tier given to a piece of evidence, and why."""

    tier: int
    basis: Basis
    note: str | None = None


class _Tier(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    tier: int = Field(ge=1, le=5)
    id: str
    label: str
    weight: float = Field(ge=0.0, le=1.0)
    audited_subtypes: tuple[str, ...] = ()
    reviewed_subtypes: tuple[str, ...] = ()
    never_sole_source: bool = False


class _Policy(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    min_tier_for_numeric_claim: int = Field(ge=1, le=5)
    averaging_allowed: bool = False


class _DocTypes(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fixed: dict[str, int]
    declared: dict[str, int]

    @model_validator(mode="after")
    def _check(self) -> _DocTypes:
        known = {d.value for d in DocType}
        for name, mapping in (("fixed", self.fixed), ("declared", self.declared)):
            for doc_type, tier in mapping.items():
                if doc_type not in known:
                    raise ValueError(f"doc_types.{name}: {doc_type!r} is not a document type")
                if not 1 <= tier <= 5:
                    raise ValueError(f"doc_types.{name}.{doc_type}: tier {tier} is outside 1-5")
        both = set(self.fixed) & set(self.declared)
        if both:
            raise ValueError(f"document types listed as both fixed and declared: {sorted(both)}")
        return self


class _Spec(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    tiers: tuple[_Tier, ...]
    policy: _Policy
    doc_types: _DocTypes

    @model_validator(mode="after")
    def _check(self) -> _Spec:
        numbers = sorted(t.tier for t in self.tiers)
        if numbers != [1, 2, 3, 4, 5]:
            raise ValueError(f"tiers must be exactly 1-5, once each; found {numbers}")
        weights = [t.weight for t in sorted(self.tiers, key=lambda t: t.tier)]
        if any(later > earlier for earlier, later in pairwise(weights)):
            raise ValueError(
                f"tier weights must not increase with the tier number; found {weights} "
                "(ERROR_LOG E2: professional journalism outranks social media)"
            )
        return self


class TierTable:
    """Tier lookups over a validated ``source_tiers.yaml``."""

    def __init__(self, spec: _Spec) -> None:
        self._tiers = {t.tier: t for t in spec.tiers}
        self._policy = spec.policy
        self._doc = spec.doc_types

    # ---------------------------------------------------------------------------- tier facts
    def weight(self, tier: int) -> float:
        """Return the configured weight of ``tier`` (1-5)."""
        return self._tiers[tier].weight

    def label(self, tier: int) -> str:
        """Return the tier's human description."""
        return self._tiers[tier].label

    @property
    def min_tier_for_numeric_claim(self) -> int:
        """The worst (numerically highest) tier a number may rest on and still be reported."""
        return self._policy.min_tier_for_numeric_claim

    def meets_numeric_floor(self, tier: int) -> bool:
        """True when a number from ``tier`` is reliable enough to report on its own."""
        return tier <= self._policy.min_tier_for_numeric_claim

    def never_sole_source(self, tier: int) -> bool:
        """True when evidence of ``tier`` may corroborate but never stand alone (tier 5)."""
        return self._tiers[tier].never_sole_source

    def attestation(self, doc_type: DocType | str) -> Literal["audited", "reviewed"] | None:
        """Say whether a filing's financials are audited (10-K) or only reviewed (10-Q)."""
        value = doc_type.value if isinstance(doc_type, DocType) else doc_type
        for row in self._tiers.values():
            if value in row.audited_subtypes:
                return "audited"
            if value in row.reviewed_subtypes:
                return "reviewed"
        return None

    # --------------------------------------------------------------------------- the decision
    def decide(self, doc_type: DocType | str, declared: int | None = None) -> TierDecision:
        """Return the tier for a document of ``doc_type`` that its tool tiered as ``declared``."""
        value = doc_type.value if isinstance(doc_type, DocType) else str(doc_type)
        valid = declared if declared is not None and 1 <= declared <= 5 else None
        if value in self._doc.fixed:
            fixed = self._doc.fixed[value]
            note = None
            if declared is not None and declared != fixed:
                note = (
                    f"the tool declared tier {declared}; a {value} document is tier {fixed}, "
                    "which takes precedence"
                )
            return TierDecision(fixed, "doc_type", note)
        fallback = self._doc.declared.get(value)
        if valid is not None:
            return TierDecision(valid, "declared")
        note = (
            f"the tool declared tier {declared}, which is outside 1-5; the default applies"
            if declared is not None
            else None
        )
        if fallback is None:
            return TierDecision(
                max(self._tiers),
                "default",
                note or f"no tier rule for document type {value!r}; treated as the lowest tier",
            )
        return TierDecision(fallback, "default", note)


def load_tier_table(config_dir: Path | None = None) -> TierTable:
    """Load and validate ``config/source_tiers.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing or malformed, a tier is absent, weights increase
            with the tier number, or a document type is unknown or tiered outside 1-5.
    """
    raw: dict[str, Any] = read_yaml(TIERS_FILE, config_dir)
    try:
        return TierTable(_Spec.model_validate(raw))
    except ValidationError as exc:
        raise ConfigError(
            f"config/{TIERS_FILE} is invalid: {exc}", context={"file": TIERS_FILE}
        ) from exc
