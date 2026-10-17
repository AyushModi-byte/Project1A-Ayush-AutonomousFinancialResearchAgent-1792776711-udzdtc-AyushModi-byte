"""Gold benchmark summaries and the rules that validate them (P41; PRD §66).

A gold summary is written by a person from primary filings. This module holds its shape and the
checks that keep it honest: an ``AUTHORED`` summary needs an author and a date, enough facts, themes
and risk items, and **every numeric fact needs an SEC accession number**; a ``NOT_AUTHORED`` stub
may carry no content at all, so a template can never pass as a benchmark.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from typing import Final

import yaml
from pydantic import Field, ValidationError, field_validator, model_validator

from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = [
    "BenchmarkRules",
    "Citation",
    "GoldFact",
    "GoldStatus",
    "GoldSummary",
    "GoldTheme",
    "RiskReference",
    "load_rules",
]

RULES_FILE: Final[Path] = Path(__file__).parent / "rules.yaml"


class GoldStatus(StrEnum):
    """Whether a person has written the summary."""

    NOT_AUTHORED = "NOT_AUTHORED"
    AUTHORED = "AUTHORED"


class BenchmarkRules(AraModel):
    """``rules.yaml``."""

    version: int
    min_key_facts: int = Field(ge=1)
    min_themes: int = Field(ge=1)
    min_risk_items: int = Field(ge=1)
    accession_pattern: str
    units: tuple[str, ...]
    scales: tuple[str, ...]
    numeric_tolerance: float = Field(gt=0, lt=0.1)
    pairwise_samples: int = Field(ge=1, le=9)

    @field_validator("accession_pattern")
    @classmethod
    def _compiles(cls, value: str) -> str:
        re.compile(value)
        return value


def load_rules(path: Path | None = None) -> BenchmarkRules:
    """Load the benchmark rules.

    Raises:
        ara.errors.ConfigError: The file is unreadable or invalid.
    """
    target = path or RULES_FILE
    try:
        return BenchmarkRules.model_validate(yaml.safe_load(target.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(f"cannot load benchmark rules: {str(exc)[:300]}") from exc


class Citation(AraModel):
    """Where a gold fact is in a primary document."""

    accession: str = Field(min_length=1)
    url: str | None = None
    section: str | None = None
    """Item or table, e.g. "Item 8, income statement"."""


class GoldFact(AraModel):
    """One numeric fact of the gold summary."""

    fact_id: str = Field(min_length=1)
    metric: str = Field(min_length=1)
    """The metric name the evidence store uses (config/metrics_registry.yaml), e.g. ``Revenue``."""
    period: str = Field(min_length=2)
    """The fiscal label under the company's own calendar, e.g. ``FY2025``."""
    value: str
    unit: str
    scale: str = "units"
    citation: Citation

    @field_validator("value")
    @classmethod
    def _decimal(cls, value: str) -> str:
        try:
            Decimal(value)
        except InvalidOperation as exc:
            raise ValueError(f"value {value!r} is not a number") from exc
        return value


class GoldTheme(AraModel):
    """A theme the report is expected to cover, with the terms that show it does."""

    theme_id: str = Field(min_length=1)
    name: str = Field(min_length=3)
    terms: tuple[str, ...] = Field(min_length=1)


class RiskReference(AraModel):
    """The filing's risk-factor list the report is measured against."""

    accession: str | None = None
    items: tuple[str, ...] = ()


class GoldSummary(AraModel):
    """A gold research summary for one company."""

    version: int
    company: str = Field(min_length=2)
    ticker: str = Field(min_length=1)
    status: GoldStatus
    cik: str | None = None
    fiscal_year: str | None = None
    authored_by: str | None = None
    authored_on: str | None = None
    key_facts: tuple[GoldFact, ...] = ()
    required_themes: tuple[GoldTheme, ...] = ()
    risk_factors: RiskReference = RiskReference()
    notes: str = ""

    @model_validator(mode="after")
    def _stub_is_empty(self) -> GoldSummary:
        if self.status is GoldStatus.NOT_AUTHORED and (
            self.key_facts
            or self.required_themes
            or self.risk_factors.items
            or self.authored_by
            or self.authored_on
        ):
            raise ValueError(
                f"{self.ticker}: a NOT_AUTHORED summary must carry no content, author or date"
            )
        return self

    def problems(self, rules: BenchmarkRules) -> list[str]:
        """Return every way this summary breaks ``rules`` (empty for a valid one)."""
        if self.status is GoldStatus.NOT_AUTHORED:
            return []
        out: list[str] = []
        if not self.authored_by or not self.authored_on:
            out.append("an AUTHORED summary needs authored_by and authored_on")
        if not self.fiscal_year:
            out.append("an AUTHORED summary needs fiscal_year")
        if len(self.key_facts) < rules.min_key_facts:
            out.append(f"{len(self.key_facts)} key facts, at least {rules.min_key_facts} needed")
        if len(self.required_themes) < rules.min_themes:
            out.append(f"{len(self.required_themes)} themes, at least {rules.min_themes} needed")
        if len(self.risk_factors.items) < rules.min_risk_items or not self.risk_factors.accession:
            out.append(
                f"the risk-factor reference needs an accession and at least "
                f"{rules.min_risk_items} items"
            )
        pattern = re.compile(rules.accession_pattern)
        ids = [f.fact_id for f in self.key_facts]
        for dup in sorted({i for i in ids if ids.count(i) > 1}):
            out.append(f"fact id {dup} is used twice")
        for fact in self.key_facts:
            if not pattern.match(fact.citation.accession):
                out.append(
                    f"fact {fact.fact_id}: accession {fact.citation.accession!r} is not an SEC "
                    "accession number (0001234567-26-000001)"
                )
            if fact.unit not in rules.units:
                out.append(f"fact {fact.fact_id}: unit {fact.unit!r} is not one of {rules.units}")
            if fact.scale not in rules.scales:
                out.append(
                    f"fact {fact.fact_id}: scale {fact.scale!r} is not one of {rules.scales}"
                )
        theme_ids = [t.theme_id for t in self.required_themes]
        for dup in sorted({i for i in theme_ids if theme_ids.count(i) > 1}):
            out.append(f"theme id {dup} is used twice")
        if self.risk_factors.accession and not pattern.match(self.risk_factors.accession):
            out.append("the risk-factor accession is not an SEC accession number")
        return out
