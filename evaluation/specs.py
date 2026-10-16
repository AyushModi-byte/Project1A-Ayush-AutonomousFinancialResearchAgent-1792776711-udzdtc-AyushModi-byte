"""The metric specifications as validated models (P38; PRD §62-§63).

``evaluation/metric_specs.yaml`` is the single definition of the 22 source metrics.
:func:`load_specs` refuses a file that misses a metric, repeats one, omits a required field or
carries an attainment rule the scorer cannot apply. It also guards the Error Audit: AB-4 must stay
a ratio, the form the source itself defines (ERROR_LOG.md E1), never the product its note states.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Final, Literal

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.enums import MetricID

__all__ = [
    "AB4_FORMULA",
    "Attainment",
    "MetricSpec",
    "MetricSpecs",
    "Target",
    "load_specs",
]

SPECS_FILE: Final[str] = "metric_specs.yaml"
#: The corrected AB-4 formula (ERROR_LOG.md E1): a ratio, never a product.
AB4_FORMULA: Final[str] = "memory_hits / total_external_api_calls"
_PRODUCT: Final[tuple[str, ...]] = ("*", " x ", "multipl", "times")


class Target(AraModel):
    """The source's stated target for a metric."""

    comparator: Literal["gte", "gt", "lte", "lt", "eq", "rubric", "none"]
    value: float | None = None
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def _value_unless_rubric(self) -> Target:
        needs_value = self.comparator not in {"rubric", "none"}
        if needs_value and self.value is None:
            raise ValueError(f"target comparator {self.comparator!r} needs a value")
        return self

    def met(self, value: float) -> bool | None:
        """Return whether ``value`` meets the target (``None``: the source gives no threshold)."""
        if self.value is None:
            return None
        target = self.value
        checks = {
            "gte": value >= target,
            "gt": value > target,
            "lte": value <= target,
            "lt": value < target,
            "eq": value == target,
        }
        return checks.get(self.comparator)


class _AtLeast(AraModel):
    kind: Literal["at_least"]
    target: float = Field(gt=0)


class _AtMostZero(AraModel):
    kind: Literal["at_most_zero"]
    limit: float = Field(gt=0)


class _AtMost(AraModel):
    kind: Literal["at_most"]
    target: float = Field(gt=0)


class _Rubric(AraModel):
    kind: Literal["rubric"]
    minimum: float
    maximum: float

    @model_validator(mode="after")
    def _ordered(self) -> _Rubric:
        if self.maximum <= self.minimum:
            raise ValueError("a rubric's maximum must exceed its minimum")
        return self


Attainment = Annotated[_AtLeast | _AtMostZero | _AtMost | _Rubric, Field(discriminator="kind")]


class Implementation(AraModel):
    """Where the engine lands."""

    prompt: str = Field(pattern=r"^P\d+$")
    module: str = Field(min_length=1)
    judge_prompt: str | None = Field(default=None, pattern=r"^P\d+$")


class Correction(AraModel):
    """An Error Audit finding that governs a formula."""

    error: str = Field(pattern=r"^E\d+$")
    source_text: str = Field(min_length=1)
    rejected_expression: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class MetricSpec(AraModel):
    """One metric's specification (every field is required, P38 req. 1)."""

    id: MetricID
    name: str = Field(min_length=1)
    category: str = Field(min_length=1)
    kind: Literal["auto", "judge", "auto+judge"]
    definition: str = Field(min_length=10)
    formula: str = Field(min_length=3)
    inputs: tuple[str, ...] = Field(min_length=1)
    calculation: str = Field(min_length=10)
    unit: str = Field(min_length=1, max_length=24)
    expected_range: tuple[float | None, float | None]
    target: Target
    attainment: Attainment
    edge_cases: tuple[str, ...] = Field(min_length=1)
    limitations: str = Field(min_length=5)
    implementation: Implementation
    test_strategy: str = Field(min_length=5)
    source: str = Field(min_length=3)
    correction: Correction | None = None

    @model_validator(mode="after")
    def _consistent(self) -> MetricSpec:
        low, high = self.expected_range
        if low is not None and high is not None and low > high:
            raise ValueError(f"{self.id.value}: expected_range is reversed")
        judged = self.kind != "auto"
        if (
            judged
            and self.implementation.prompt == "P39"
            and self.implementation.judge_prompt is None
        ):
            raise ValueError(f"{self.id.value}: an auto+judge metric names its judge prompt")
        if self.kind == "judge" and self.implementation.prompt != "P40":
            raise ValueError(f"{self.id.value}: a judge metric is implemented in P40")
        return self

    @property
    def automated(self) -> bool:
        """Return True when an automated part exists (``auto`` or ``auto+judge``)."""
        return self.kind != "judge"

    @property
    def judged(self) -> bool:
        """Return True when a judge part exists (``judge`` or ``auto+judge``)."""
        return self.kind != "auto"


class MetricSpecs(AraModel):
    """``evaluation/metric_specs.yaml``."""

    version: int
    metrics: tuple[MetricSpec, ...]

    @model_validator(mode="after")
    def _complete_and_guarded(self) -> MetricSpecs:
        ids = [m.id for m in self.metrics]
        repeated = sorted({i.value for i in ids if ids.count(i) > 1})
        if repeated:
            raise ValueError(f"metrics repeated: {repeated}")
        missing = sorted(i.value for i in MetricID if i not in ids)
        if missing:
            raise ValueError(f"metrics missing from the specification: {missing}")
        spec = {m.id: m for m in self.metrics}[MetricID.AB_4]
        if spec.formula != AB4_FORMULA or any(p in spec.formula for p in _PRODUCT):
            raise ValueError(
                f"AB-4's formula must be {AB4_FORMULA!r} (ERROR_LOG.md E1), not {spec.formula!r}"
            )
        if spec.correction is None or spec.correction.error != "E1":
            raise ValueError("AB-4 must record the E1 correction it implements")
        return self

    def by_id(self) -> Mapping[MetricID, MetricSpec]:
        """Return the specifications keyed by metric id, in source order."""
        return {m.id: m for m in self.metrics}

    def get(self, metric: MetricID) -> MetricSpec:
        """Return the specification of ``metric``."""
        return self.by_id()[metric]


def load_specs(path: Path | None = None) -> MetricSpecs:
    """Load and validate the metric specifications.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    target = path or project_root() / "evaluation" / SPECS_FILE
    try:
        raw: Any = yaml.safe_load(target.read_text(encoding="utf-8"))
        return MetricSpecs.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {target}: {exc}", context={"file": SPECS_FILE}) from exc
    except (ValidationError, ValueError) as exc:
        raise ConfigError(
            f"{target.name} is invalid: {str(exc)[:600]}", context={"file": SPECS_FILE}
        ) from exc
