"""``config/drafter.yaml``: what the drafter shows and how much (P37; PRD §44-45)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = ["DrafterConfig", "load_drafter_config"]

DRAFTER_FILE: Final[str] = "drafter.yaml"


class _Depth(AraModel):
    statements_per_page: int = Field(ge=1)
    floor: int = Field(ge=1)
    ceiling: int = Field(ge=1)

    @model_validator(mode="after")
    def _ordered(self) -> _Depth:
        if self.floor > self.ceiling:
            raise ValueError("depth.floor exceeds depth.ceiling")
        return self


class _Financial(AraModel):
    years: int = Field(ge=1, le=10)
    headline_metrics: tuple[str, ...] = Field(min_length=1)
    chart_metrics: tuple[str, ...] = ()
    labels: dict[str, str] = Field(default_factory=dict)


class _Profile(AraModel):
    description_max_chars: int = Field(ge=100)
    fiscal_year_phrase: str = Field(min_length=3)
    headquarters_phrase: str = Field(min_length=3)
    executive_scope: str = Field(min_length=3)


class _Texts(AraModel):
    doc_types: tuple[str, ...] = Field(min_length=1)
    max_chars: int = Field(ge=80)
    cues: tuple[str, ...] = ()


class _Threads(AraModel):
    uncertainty_phrases: tuple[str, ...] = ()


class _Outlook(AraModel):
    assumptions: tuple[str, ...] = Field(min_length=1)
    max_scenarios: int = Field(ge=0, le=10)


class _Earnings(AraModel):
    consensus_window_days: int = Field(ge=1, le=365)
    consensus_cues: tuple[str, ...] = Field(min_length=1)
    guidance_cues: tuple[str, ...] = Field(min_length=1)
    boilerplate: tuple[str, ...] = ()
    commentary_cue: str = Field(min_length=3)
    max_quotes: int = Field(ge=1, le=6)
    quote_max_chars: int = Field(ge=80)


class _Segments(AraModel):
    share_cues: tuple[str, ...] = Field(min_length=1)
    max_quotes: int = Field(ge=1, le=6)
    quote_max_chars: int = Field(ge=80)


class _Dimension(AraModel):
    cues: tuple[str, ...] = Field(min_length=1)
    test: str = Field(pattern="^(market|operating)$")
    cause: str = Field(min_length=3)


class _Investigation(AraModel):
    growth_metrics: tuple[str, ...] = Field(min_length=1)
    max_claims: int = Field(ge=1, le=20)
    quote_max_chars: int = Field(ge=80)
    negative_share_supported: float = Field(gt=0, le=1)
    dimensions: dict[str, _Dimension] = Field(min_length=1)


class ThemeDimension(AraModel):
    label: str = Field(min_length=3)
    kind: str = Field(pattern="^(risk|opportunity)$")
    cues: tuple[str, ...] = Field(min_length=1)
    upside: tuple[str, ...] = ()
    downside: tuple[str, ...] = ()


class _Themes(AraModel):
    min_companies: int = Field(ge=2, le=10)
    max_themes: int = Field(ge=1, le=20)
    quotes_per_company: int = Field(ge=1, le=5)
    quote_max_chars: int = Field(ge=80)
    stale_days: int = Field(ge=1, le=3650)
    dimensions: dict[str, ThemeDimension] = Field(min_length=1)


class _RiskRegister(AraModel):
    taxonomy: dict[str, tuple[str, ...]] = Field(min_length=1)
    heading_cues: tuple[str, ...] = Field(min_length=1)
    heading_max_chars: int = Field(ge=80)
    news_doc_types: tuple[str, ...] = Field(min_length=1)
    news_days: int = Field(ge=1, le=730)
    shared_words: int = Field(ge=1, le=10)
    word_min_chars: int = Field(ge=3, le=12)
    emerging_max: int = Field(ge=0, le=10)
    indicators: dict[str, tuple[str, str]] = Field(default_factory=dict)
    margin_category: str = Field(min_length=3)


class _Summary(AraModel):
    max_items: int = Field(ge=1, le=20)
    percent_places: int = Field(ge=0, le=3)


class DrafterConfig(AraModel):
    """``config/drafter.yaml``."""

    version: int
    depth: _Depth
    threads: _Threads
    financial: _Financial
    profile: _Profile
    developments: _Texts
    risk: _Texts
    outlook: _Outlook
    earnings: _Earnings
    risk_register: _RiskRegister
    segments: _Segments
    investigation: _Investigation
    themes: _Themes
    summary: _Summary

    def budget(self, max_pages: int, content_sections: int) -> int:
        """Return how many items one section may hold for a report of ``max_pages`` pages."""
        total = max_pages * self.depth.statements_per_page
        share = math.ceil(total / max(content_sections, 1))
        return max(self.depth.floor, min(self.depth.ceiling, share))


def load_drafter_config(config_dir: Path | None = None) -> DrafterConfig:
    """Load and validate ``config/drafter.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / DRAFTER_FILE
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        return DrafterConfig.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"file": DRAFTER_FILE}) from exc
    except (ValidationError, ValueError) as exc:
        raise ConfigError(
            f"{path.name} is invalid: {str(exc)[:400]}", context={"file": DRAFTER_FILE}
        ) from exc
