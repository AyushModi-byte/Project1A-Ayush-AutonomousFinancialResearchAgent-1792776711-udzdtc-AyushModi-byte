"""Publisher → source-tier mapping for web search results (PRD section 34; ADR-038).

Reads the ``web_publishers`` section of ``config/source_tiers.yaml`` and answers one question per
search result: *how much does this publisher's word count?* The answer is a tier from 1 (regulatory
filing) to 5 (unverified), plus the **basis** - ``mapped`` (the domain is listed), ``heuristic`` (an
investor-relations host pattern) or ``unclassified`` (a default).

The basis is the honest part. An unlisted site is not *judged* tier 5, it is *not yet classified*
and treated conservatively, and the result says so, so a reviewer can tell a measured judgement
from a default and add the domain to the config to change it.

Validation is strict because the file is hand-edited: a domain listed under two tiers, an upper-case
or scheme-qualified entry, or a tier outside 1-5 is a :class:`~ara.errors.ConfigError` at load time,
not a silently-wrong tier at 2 a.m. in the middle of a run.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError

__all__ = ["PublisherTiering", "TierBasis", "TierDecision", "load_publisher_tiering"]

TierBasis = Literal["mapped", "heuristic", "unclassified"]
_DOMAIN_CHARS: Final = set("abcdefghijklmnopqrstuvwxyz0123456789.-")


@dataclass(frozen=True, slots=True)
class TierDecision:
    """The tier given to one publisher, and why."""

    tier: int
    basis: TierBasis
    matched: str | None = None
    """The listed domain or prefix that matched, for the audit trail."""


class _Section(BaseModel):
    """The ``web_publishers`` section of ``config/source_tiers.yaml``."""

    model_config = ConfigDict(extra="forbid")

    default_tier: int = Field(ge=1, le=5)
    default_basis: Literal["unclassified"] = "unclassified"
    management_host_prefixes: tuple[str, ...] = ()
    domains: dict[int, tuple[str, ...]]

    @model_validator(mode="after")
    def _check(self) -> _Section:
        seen: dict[str, int] = {}
        for tier, listed in self.domains.items():
            if not 1 <= tier <= 5:
                raise ValueError(f"tier {tier} is outside 1-5")
            for domain in listed:
                if (
                    domain != domain.lower()
                    or not set(domain) <= _DOMAIN_CHARS
                    or "." not in domain
                ):
                    raise ValueError(
                        f"{domain!r} is not a bare lower-case domain (no scheme, path or capitals)"
                    )
                if domain in seen:
                    raise ValueError(
                        f"{domain!r} is listed under tier {seen[domain]} and tier {tier}"
                    )
                seen[domain] = tier
        return self


class PublisherTiering:
    """Maps a host to a source tier by longest domain-suffix match.

    Args:
        default_tier: Tier given to an unlisted host.
        domains: Listed domain → tier.
        management_prefixes: Host prefixes that identify an issuer's own investor-relations site.
    """

    def __init__(
        self,
        *,
        default_tier: int,
        domains: dict[str, int],
        management_prefixes: tuple[str, ...] = (),
    ) -> None:
        self._default = default_tier
        self._domains = dict(domains)
        self._prefixes = management_prefixes

    def tier_for(self, host: str) -> TierDecision:
        """Return the tier for ``host`` (already canonical: lower-case, no ``www.``)."""
        host = host.lower().strip(".")
        best: str | None = None
        for domain in self._domains:
            if (host == domain or host.endswith("." + domain)) and (
                best is None or len(domain) > len(best)
            ):
                best = domain
        if best is not None:
            return TierDecision(self._domains[best], "mapped", best)
        for prefix in self._prefixes:
            if host.startswith(prefix):
                return TierDecision(3, "heuristic", prefix)
        return TierDecision(self._default, "unclassified")

    @property
    def listed(self) -> dict[str, int]:
        """Return a copy of the listed domain → tier mapping."""
        return dict(self._domains)


def load_publisher_tiering(path: Path | None = None) -> PublisherTiering:
    """Load and validate the publisher mapping.

    Raises:
        ara.errors.ConfigError: If the file or section is missing or invalid.
    """
    target = path or project_root() / "config" / "source_tiers.yaml"
    try:
        document: Any = yaml.safe_load(target.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(
            f"cannot read the publisher tier mapping at {target}: {exc}",
            context={"path": str(target)},
        ) from exc
    raw = document.get("web_publishers") if isinstance(document, dict) else None
    if raw is None:
        raise ConfigError(
            f"{target} has no 'web_publishers' section; web search results cannot be tiered",
            context={"path": str(target)},
        )
    try:
        section = _Section.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(
            f"{target} web_publishers is invalid: {exc.errors()[0]['msg']}",
            context={"path": str(target)},
        ) from exc
    return PublisherTiering(
        default_tier=section.default_tier,
        domains={d: tier for tier, listed in section.domains.items() for d in listed},
        management_prefixes=section.management_host_prefixes,
    )
