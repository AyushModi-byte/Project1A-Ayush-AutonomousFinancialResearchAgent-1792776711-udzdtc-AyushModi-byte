"""Source-independence groups: which sources are one originating pipeline (PRD §39, P29).

``config/source_origins.yaml`` lists the originating datasets. Two sources corroborate each other
only if they are different *origins*; several channels relaying one pipeline count once.
:class:`OriginMap` is the one place that answers "which origin is this source", for the fact
checker (T11) and for triangulation (P29). It lives in ``ara`` because ``tools`` and ``synthesis``
may not import each other (Blueprint §13).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.primitives import Provenance

__all__ = [
    "PRIMARY_KINDS",
    "UNLISTED_TIER",
    "Origin",
    "OriginMap",
    "ResolvedOrigin",
    "SourceOrigins",
    "host_of",
    "load_origin_map",
]

OriginKind = Literal["primary", "issuer", "aggregator", "publisher"]
#: Origin kinds that produced the figure rather than relaying or commenting on it.
PRIMARY_KINDS: frozenset[str] = frozenset({"primary", "issuer"})
UNLISTED_TIER = 5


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

    def for_provenance(self, source: Provenance) -> ResolvedOrigin:
        """Return the origin of a stored record: its URL's host, else SEC for an accession.

        A record with neither is its own origin named ``tool:<tool>``, so it never merges with
        another source it cannot be shown to share a pipeline with.
        """
        if source.url and (by_url := self.for_url(source.url, tier=source.tier)):
            return by_url
        if source.accession and (sec := self.by_name("sec_edgar")):
            return sec
        return ResolvedOrigin(
            id=f"tool:{source.tool}",
            label=source.tool,
            kind="publisher",
            tier=source.tier,
            listed=False,
        )


def load_origin_map(path: Path | None = None) -> OriginMap:
    """Load ``config/source_origins.yaml`` into an :class:`OriginMap`.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    target = path or project_root() / "config" / "source_origins.yaml"
    try:
        return OriginMap(SourceOrigins.model_validate(yaml.safe_load(target.read_text("utf-8"))))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(
            f"cannot read the source-origin configuration at {target}: {str(exc)[:300]}",
            context={"path": str(target)},
        ) from exc
