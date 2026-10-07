"""Configuration for ``fact_checker`` (T11): thresholds and source-independence groups.

Two files, both data a person reviews: ``config/fact_check.yaml`` (tolerances and confidence caps)
and ``config/source_origins.yaml`` (which sources are the same origin). Both are validated at load
time so a typo is a :class:`~ara.errors.ConfigError`, not a quietly different verdict.
:class:`OriginMap` is the one place that answers "is this source independent of that one".
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Literal, TypeVar
from urllib.parse import urlsplit

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel

__all__ = [
    "FactCheckConfig",
    "Origin",
    "OriginMap",
    "ResolvedOrigin",
    "SourceOrigins",
    "host_of",
    "load_fact_check_config",
    "load_origin_map",
]

OriginKind = Literal["primary", "issuer", "aggregator", "publisher"]
#: Origin kinds that produced the figure rather than relaying or commenting on it.
PRIMARY_KINDS: frozenset[str] = frozenset({"primary", "issuer"})
UNLISTED_TIER = 5


class _Confidence(AraModel):
    verified_cap: float = Field(gt=0.0, le=1.0)
    corroboration_bonus: float = Field(ge=0.0, le=0.2)
    single_primary_cap: float = Field(gt=0.0, le=1.0)
    single_other_cap: float = Field(gt=0.0, le=1.0)
    qualitative_cap: float = Field(gt=0.0, le=1.0)
    tier_weights: dict[int, float]

    @model_validator(mode="after")
    def _ordered(self) -> _Confidence:
        if set(self.tier_weights) != {1, 2, 3, 4, 5}:
            raise ValueError("tier_weights must give a weight for tiers 1 to 5")
        if not self.single_other_cap <= self.single_primary_cap <= self.verified_cap:
            raise ValueError("caps must satisfy single_other <= single_primary <= verified")
        return self


class _Qualitative(AraModel):
    max_passages: int = Field(ge=1, le=20)
    search_results: int = Field(ge=1, le=20)


class FactCheckConfig(AraModel):
    """``config/fact_check.yaml``."""

    version: int
    tolerance_pct: Decimal = Field(gt=0)
    flag_pct: Decimal = Field(gt=0)
    max_rounding_tolerance_pct: Decimal = Field(gt=0)
    min_independent_origins: int = Field(ge=2)
    default_providers: tuple[str, ...] = Field(min_length=1)
    confidence: _Confidence
    qualitative: _Qualitative

    @model_validator(mode="after")
    def _thresholds_ordered(self) -> FactCheckConfig:
        if self.tolerance_pct >= self.flag_pct:
            raise ValueError("tolerance_pct must be below flag_pct")
        if self.max_rounding_tolerance_pct > self.flag_pct:
            raise ValueError("max_rounding_tolerance_pct must not exceed flag_pct")
        return self

    def tier_weight(self, tier: int) -> float:
        """Return the confidence weight of a source tier."""
        return self.confidence.tier_weights[tier]


class Origin(AraModel):
    """One originating pipeline and the channels that relay it."""

    id: str = Field(min_length=2, max_length=40)
    label: str
    kind: OriginKind
    tier: int = Field(ge=1, le=5)
    providers: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()


class SourceOrigins(AraModel):
    """``config/source_origins.yaml``."""

    version: int
    origins: tuple[Origin, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _no_channel_in_two_origins(self) -> SourceOrigins:
        ids = [o.id for o in self.origins]
        if len(set(ids)) != len(ids):
            raise ValueError("an origin id is listed twice")
        seen: dict[str, str] = {}
        for origin in self.origins:
            for channel in (*origin.providers, *origin.domains):
                if channel in seen:
                    raise ValueError(
                        f"{channel!r} is claimed by both {seen[channel]!r} and {origin.id!r}; "
                        "a channel belongs to exactly one origin"
                    )
                seen[channel] = origin.id
        return self


class ResolvedOrigin(AraModel):
    """The origin a source belongs to."""

    id: str
    label: str
    kind: OriginKind
    tier: int = Field(ge=1, le=5)
    listed: bool = Field(description="False when the host is in no group and stands alone.")

    @property
    def is_primary(self) -> bool:
        """Return True when the origin produced the figure rather than relaying it."""
        return self.kind in PRIMARY_KINDS


def host_of(url: str) -> str | None:
    """Return the lower-case host of ``url`` without ``www.``; ``None`` when there is none."""
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return host or None


class OriginMap:
    """Resolves a provider id or a URL to its origin."""

    def __init__(self, sources: SourceOrigins) -> None:
        self._by_provider = {p: o for o in sources.origins for p in o.providers}
        self._by_domain = {d: o for o in sources.origins for d in o.domains}
        self._by_id = {o.id: o for o in sources.origins}

    @staticmethod
    def _resolved(origin: Origin) -> ResolvedOrigin:
        return ResolvedOrigin(
            id=origin.id, label=origin.label, kind=origin.kind, tier=origin.tier, listed=True
        )

    def for_provider(self, provider: str) -> ResolvedOrigin | None:
        """Return the origin of a T04 provider id, or ``None`` if it is not listed."""
        origin = self._by_provider.get(provider)
        return self._resolved(origin) if origin else None

    def for_url(self, url: str, *, tier: int = UNLISTED_TIER) -> ResolvedOrigin | None:
        """Return the origin of a URL's host; an unlisted host is its own origin at ``tier``."""
        host = host_of(url)
        if host is None:
            return None
        labels = host.split(".")
        for start in range(len(labels) - 1):
            origin = self._by_domain.get(".".join(labels[start:]))
            if origin:
                return self._resolved(origin)
        return ResolvedOrigin(
            id=f"domain:{host}", label=host, kind="publisher", tier=tier, listed=False
        )

    def by_name(self, name: str) -> ResolvedOrigin | None:
        """Resolve a caller-supplied source name: an origin id, a provider id or a host/URL."""
        text = name.strip().lower()
        if text in self._by_id:
            return self._resolved(self._by_id[text])
        if text in self._by_provider:
            return self._resolved(self._by_provider[text])
        if "." not in text:
            return None
        return self.for_url(text if "://" in text else f"https://{text}")

    def providers_of(self, origin_id: str) -> tuple[str, ...]:
        """Return the T04 provider ids that relay ``origin_id``."""
        origin = self._by_id.get(origin_id)
        return origin.providers if origin else ()


_M = TypeVar("_M", bound=AraModel)


def _load(path: Path | None, default: str, model: type[_M]) -> _M:
    target = path or project_root() / "config" / default
    try:
        return model.model_validate(yaml.safe_load(target.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(
            f"cannot read the fact-checker configuration at {target}: {str(exc)[:300]}",
            context={"path": str(target)},
        ) from exc


def load_fact_check_config(path: Path | None = None) -> FactCheckConfig:
    """Load and validate ``config/fact_check.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    return _load(path, "fact_check.yaml", FactCheckConfig)


def load_origin_map(path: Path | None = None) -> OriginMap:
    """Load ``config/source_origins.yaml`` into an :class:`OriginMap`.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    return OriginMap(_load(path, "source_origins.yaml", SourceOrigins))
