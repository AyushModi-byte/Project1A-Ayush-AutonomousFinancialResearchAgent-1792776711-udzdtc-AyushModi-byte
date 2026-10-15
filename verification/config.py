"""Configuration for the verification pipeline (P31): ``config/verification.yaml``.

Tolerances, penalties, policy patterns and the severity of each finding are data a person reviews.
The file is validated at load time, every pattern is compiled once to prove it, and a mistake is a
:class:`~ara.errors.ConfigError`, never a quietly different verdict. Every number is a policy
default rather than a measurement (TD-172).
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path
from typing import Final

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from verification.models import IssueCode, Severity

__all__ = [
    "PrincipleRule",
    "VerificationConfig",
    "load_verification_config",
]

VERIFICATION_FILE: Final[str] = "verification.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NumericConfig(_Strict):
    """Tolerances for comparing a figure with its evidence."""

    tolerance_pct: Decimal = Field(gt=0, le=10)
    max_rounding_tolerance_pct: Decimal = Field(gt=0, le=20)
    recompute_tolerance_pct: Decimal = Field(ge=0, le=5)
    bare_number_floor: int = Field(ge=0, le=100000)

    @model_validator(mode="after")
    def _ordered(self) -> NumericConfig:
        if self.tolerance_pct > self.max_rounding_tolerance_pct:
            raise ValueError("tolerance_pct must not exceed max_rounding_tolerance_pct")
        return self


class CitationsConfig(_Strict):
    """Citation checks."""

    check_snippets: bool


class TemporalConfig(_Strict):
    """Temporal checks."""

    allow_relabel: bool


class SingleSourceConfig(_Strict):
    """When one origin is not enough."""

    min_independent_origins: int = Field(ge=2, le=5)
    cap_primary: float = Field(gt=0, le=1)
    cap_other: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def _ordered(self) -> SingleSourceConfig:
        if self.cap_other > self.cap_primary:
            raise ValueError("cap_other must not exceed cap_primary")
        return self


class ConfidenceConfig(_Strict):
    """How findings lower a claim's confidence."""

    downgrade_factor: float = Field(gt=0, lt=1)
    floor: float = Field(ge=0, lt=1)
    unscored_cap: float = Field(gt=0, le=1)
    qualitative_cap: float = Field(gt=0, le=1)
    uncheckable_cap: float = Field(gt=0, le=1)


class ContradictionConfig(_Strict):
    """Direction words used to compare a statement with a change in the evidence."""

    direction_up: tuple[str, ...] = Field(min_length=1)
    direction_down: tuple[str, ...] = Field(min_length=1)


class PrincipleRule(_Strict):
    """One research-principle rule (ARCH-004 [OPT])."""

    id: str = Field(min_length=1, max_length=40)
    pattern: str
    requires_metric_prefixes: tuple[str, ...] = Field(min_length=1)
    message: str = Field(min_length=1, max_length=300)

    @property
    def regex(self) -> re.Pattern[str]:
        """Return the compiled pattern."""
        return re.compile(self.pattern, re.IGNORECASE)


class PrinciplesConfig(_Strict):
    """The optional research-principle rules."""

    enabled: bool
    rules: tuple[PrincipleRule, ...]


class PolicyConfig(_Strict):
    """Patterns for investment recommendations and price predictions."""

    recommendation_patterns: tuple[str, ...] = Field(min_length=1)
    prediction_patterns: tuple[str, ...] = Field(min_length=1)
    disclaimer_markers: tuple[str, ...]
    scenario_markers: tuple[str, ...]


class VerificationConfig(_Strict):
    """``config/verification.yaml``."""

    version: int
    numeric: NumericConfig
    citations: CitationsConfig
    temporal: TemporalConfig
    single_source: SingleSourceConfig
    confidence: ConfidenceConfig
    contradiction: ContradictionConfig
    principles: PrinciplesConfig
    policy: PolicyConfig
    severity: dict[IssueCode, Severity]

    @model_validator(mode="after")
    def _complete(self) -> VerificationConfig:
        missing = sorted(code.value for code in IssueCode if code not in self.severity)
        if missing:
            raise ValueError(f"severity has no entry for: {', '.join(missing)}")
        for pattern in (
            *self.policy.recommendation_patterns,
            *self.policy.prediction_patterns,
            *self.policy.disclaimer_markers,
            *self.policy.scenario_markers,
            *(rule.pattern for rule in self.principles.rules),
        ):
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"invalid pattern {pattern!r}: {exc}") from exc
        return self

    def severity_of(self, code: IssueCode) -> Severity:
        """Return what ``code`` does to a claim."""
        return self.severity[code]


def load_verification_config(config_dir: Path | None = None) -> VerificationConfig:
    """Load and validate ``config/verification.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / VERIFICATION_FILE
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return VerificationConfig.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(
            f"cannot read {path}: {exc}", context={"file": VERIFICATION_FILE}
        ) from exc
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
        raise ConfigError(
            f"{path.name} is invalid: {exc.error_count()} error(s): {detail}",
            context={"file": VERIFICATION_FILE},
        ) from exc
