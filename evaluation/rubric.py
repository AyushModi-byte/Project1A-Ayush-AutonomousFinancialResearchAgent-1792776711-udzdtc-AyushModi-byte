"""Judge rubrics as validated data (P40; PRD §65).

``evaluation/rubrics/*.yaml`` holds one rubric per judged metric: the question put to the judge and,
for a scored rubric, the five anchors that say what each score means. ``_common.yaml`` holds the
protocol settings (samples, the minimum valid samples, the identity terms and injection patterns).
A rubric that lacks an anchor, or a metric named twice, is refused at load.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Final, Literal

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.enums import MetricID

__all__ = ["JudgeSettings", "Rubric", "RubricSet", "load_rubrics"]

RUBRIC_DIR: Final[Path] = Path(__file__).parent / "rubrics"
COMMON_FILE: Final[str] = "_common.yaml"

Kind = Literal["score", "count", "review"]
Inputs = Literal["report", "summary_body", "plan", "periods", "risks", "outlook", "format"]


class JudgeSettings(AraModel):
    """Protocol settings shared by every rubric."""

    version: int
    samples: int = Field(ge=1, le=9)
    min_valid_samples: int = Field(ge=1)
    identity_terms: tuple[str, ...]
    injection_patterns: tuple[str, ...]
    max_input_chars: int = Field(ge=1000)

    @model_validator(mode="after")
    def _check(self) -> JudgeSettings:
        if self.min_valid_samples > self.samples:
            raise ValueError("min_valid_samples exceeds samples")
        for pattern in self.injection_patterns:
            re.compile(pattern)
        return self


class Rubric(AraModel):
    """One metric's rubric. A ``score`` and a ``review`` rubric carry 1-5 anchors."""

    version: int
    metric: MetricID
    kind: Kind
    inputs: Inputs
    question: str = Field(min_length=40)
    anchors: dict[int, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> Rubric:
        if self.kind == "count":
            if self.anchors:
                raise ValueError(f"{self.metric.value}: a count rubric has no anchors")
        elif sorted(self.anchors) != [1, 2, 3, 4, 5] or not all(
            len(text) >= 10 for text in self.anchors.values()
        ):
            raise ValueError(f"{self.metric.value}: a {self.kind} rubric needs anchors 1 to 5")
        return self

    @property
    def key(self) -> str:
        """A name for the cache and the trail: the metric, and ``review`` for a companion rubric."""
        return f"{self.metric.value}:{self.kind}:v{self.version}"


class RubricSet(AraModel):
    """All rubrics with the shared settings."""

    settings: JudgeSettings
    rubrics: tuple[Rubric, ...]

    def get(self, metric: MetricID, *, review: bool = False) -> Rubric:
        """Return the rubric of ``metric`` (its judge-only rubric, or its companion review)."""
        for rubric in self.rubrics:
            if rubric.metric is metric and (rubric.kind == "review") is review:
                return rubric
        raise ConfigError(f"no {'review ' if review else ''}rubric for {metric.value}")


def _read(path: Path) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path.name}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path.name} does not hold a mapping")
    return raw


def load_rubrics(directory: Path | None = None) -> RubricSet:
    """Load and validate every rubric.

    Raises:
        ara.errors.ConfigError: A file is unreadable or invalid, or two rubrics share a key.
    """
    folder = directory or RUBRIC_DIR
    try:
        settings = JudgeSettings.model_validate(_read(folder / COMMON_FILE))
        rubrics = tuple(
            Rubric.model_validate(_read(path))
            for path in sorted(folder.glob("*.yaml"))
            if path.name != COMMON_FILE
        )
    except (ValidationError, ValueError, re.error) as exc:
        raise ConfigError(f"the judge rubrics are invalid: {str(exc)[:600]}") from exc
    keys = [r.key for r in rubrics]
    if len(set(keys)) != len(keys):
        raise ConfigError("two rubrics share a metric and kind")
    return RubricSet(settings=settings, rubrics=rubrics)
