"""Policy and segment-mapping configuration for ``peer_comparison`` (T09).

Both files are data a person reviews (``config/peer_selection.yaml``,
``config/peer_segments.yaml``), validated here so a typo is a
:class:`~ara.errors.ConfigError` at load time, not a silently different ranking. Every threshold
in them is a policy default, said so in the files and in TD-067.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, TypeVar

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = [
    "DerivedMetric",
    "PeerPolicy",
    "SegmentGroup",
    "SegmentMapping",
    "SegmentMember",
    "load_peer_policy",
    "load_segment_mapping",
]


class _Weights(AraModel):
    sic: float = Field(ge=0.0)
    market_cap: float = Field(ge=0.0)

    @model_validator(mode="after")
    def _sum_to_one(self) -> _Weights:
        if abs(self.sic + self.market_cap - 1.0) > 1e-9:
            raise ValueError("selection weights must sum to 1")
        return self


class _SicScores(AraModel):
    exact: float = Field(ge=0.0, le=1.0)
    industry_group: float = Field(ge=0.0, le=1.0)
    major_group: float = Field(ge=0.0, le=1.0)
    different: float = Field(ge=0.0, le=1.0)
    unknown: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _ordered(self) -> _SicScores:
        if not self.exact >= self.industry_group >= self.major_group >= self.different:
            raise ValueError("sic_level_score must not increase as the match gets looser")
        return self


class _Selection(AraModel):
    sic_level_score: _SicScores
    min_sic_level: Literal["exact", "industry_group", "major_group", "different"]
    weights: _Weights
    market_cap_span_decades: float = Field(gt=0.0)
    max_candidates: int = Field(ge=1, le=40)
    llm_max_suggestions: int = Field(ge=1, le=20)


class _Alignment(AraModel):
    tolerance_days: int = Field(ge=0, le=366)


class DerivedMetric(AraModel):
    """A metric the calculation engine, not this tool, derives."""

    operation: str
    inputs: tuple[str, ...]
    periods: int = Field(ge=1)


class _Matrix(AraModel):
    default_metrics: tuple[str, ...] = Field(min_length=1)
    max_peers: int = Field(ge=1, le=20)
    ascending_metrics: frozenset[str]
    derived_metrics: dict[str, DerivedMetric]


class PeerPolicy(AraModel):
    """``config/peer_selection.yaml``."""

    version: int
    selection: _Selection
    alignment: _Alignment
    matrix: _Matrix


class SegmentMember(AraModel):
    """One company's mapped segment."""

    ticker: str
    segment: str
    comparability: Literal["reported_segment", "proxy"]
    layout: Literal["blocks", "rows"]
    label: str
    revenue_label: str | None = None
    operating_income_label: str | None = None
    revenue_heading: str | None = None
    operating_income_heading: str | None = None
    caveats: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _labels_for_layout(self) -> SegmentMember:
        if self.layout == "blocks" and not (self.revenue_label and self.operating_income_label):
            raise ValueError(
                f"{self.ticker}: layout 'blocks' needs revenue_label and operating_income_label"
            )
        if self.layout == "rows" and not (self.revenue_heading and self.operating_income_heading):
            raise ValueError(
                f"{self.ticker}: layout 'rows' needs revenue_heading and operating_income_heading"
            )
        return self


class SegmentGroup(AraModel):
    """A set of companies whose mapped segments are compared."""

    title: str
    common_caveats: tuple[str, ...] = Field(min_length=1)
    members: tuple[SegmentMember, ...] = Field(min_length=2)

    @model_validator(mode="after")
    def _unique_tickers(self) -> SegmentGroup:
        tickers = [m.ticker for m in self.members]
        if len(set(tickers)) != len(tickers):
            raise ValueError("a segment group lists a ticker twice")
        return self


class SegmentMapping(AraModel):
    """``config/peer_segments.yaml``."""

    version: int
    groups: dict[str, SegmentGroup] = Field(min_length=1)


_M = TypeVar("_M", bound=AraModel)


def _load(path: Path | None, default: str, model: type[_M]) -> _M:
    target = path or project_root() / "config" / default
    try:
        return model.model_validate(yaml.safe_load(target.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(
            f"cannot read the peer configuration at {target}: {str(exc)[:300]}",
            context={"path": str(target)},
        ) from exc


def load_peer_policy(path: Path | None = None) -> PeerPolicy:
    """Load and validate ``config/peer_selection.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    return _load(path, "peer_selection.yaml", PeerPolicy)


def load_segment_mapping(path: Path | None = None) -> SegmentMapping:
    """Load and validate ``config/peer_segments.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    return _load(path, "peer_segments.yaml", SegmentMapping)
