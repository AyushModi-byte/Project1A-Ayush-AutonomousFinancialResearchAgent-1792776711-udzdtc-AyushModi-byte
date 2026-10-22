"""Which of the companies memory holds belong to the sector a request names (P48; ADR-135).

A request about "the technology sector" "based on the companies you've already researched" has no
company in it. The companies are the ones memory holds records for, filtered to the sector by the
SEC's own SIC code (``config/sectors.yaml``). A company outside the core ranges but listed as
adjacent is kept and labelled, with the reason; every other held company is listed as excluded with
the reason, so the report can say who was left out and why. Nothing here names a company.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import NamedTuple

import yaml
from pydantic import Field, ValidationError

from agent.entity_resolver import TickerTable
from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.enums import EntityKind
from ara.models.primitives import EntityRef
from memory.brief import HeldCompany

__all__ = [
    "Excluded",
    "Member",
    "ScopeResult",
    "SectorConfig",
    "SectorScoper",
    "SicLookup",
    "load_sector_config",
]


class _Adjacent(AraModel):
    sic: int
    label: str
    reason: str


class _Sector(AraModel):
    aliases: tuple[str, ...]
    core: tuple[tuple[int, int], ...]
    adjacent: tuple[_Adjacent, ...] = ()


class SectorConfig(AraModel):
    """``config/sectors.yaml``."""

    version: int
    min_records: int = Field(ge=1)
    max_companies: int = Field(default=8, ge=1, le=30)
    sectors: dict[str, _Sector]

    def find(self, name: str) -> tuple[str, _Sector] | None:
        """Return the sector a request's word names (by name or alias), or None."""
        wanted = name.strip().lower()
        for key, sector in self.sectors.items():
            if wanted == key or wanted in (a.lower() for a in sector.aliases):
                return key, sector
        return None


def load_sector_config(config_dir: Path | None = None) -> SectorConfig:
    """Load and validate ``sectors.yaml``."""
    path = (config_dir or project_root() / "config") / "sectors.yaml"
    try:
        return SectorConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"path": str(path)}) from exc


class SicInfo(NamedTuple):
    """An SEC Standard Industrial Classification."""

    code: int
    description: str | None


SicLookup = Callable[[str], Awaitable[SicInfo | None]]
"""CIK to the company's SIC, or None when the SEC states none."""


class Member(NamedTuple):
    """A held company inside the sector."""

    entity: EntityRef
    records: int
    seeded: bool
    sic: SicInfo
    adjacent_reason: str | None
    """None for a core member; for an adjacent one, why it was kept."""


class Excluded(NamedTuple):
    """A held company left out, and why."""

    ticker: str
    reason: str


class ScopeResult(NamedTuple):
    """The sector's members among the held companies, and who was left out."""

    sector: str
    members: tuple[Member, ...]
    excluded: tuple[Excluded, ...]


class SectorScoper:
    """Filter the held companies to a sector by SIC code."""

    def __init__(self, config: SectorConfig, table: TickerTable, sic_of: SicLookup) -> None:
        self._config = config
        self._table = table
        self._sic_of = sic_of

    def knows(self, name: str) -> bool:
        """Whether ``name`` is a configured sector."""
        return self._config.find(name) is not None

    def _one_per_registrant(self, held: Mapping[str, HeldCompany]) -> dict[str, HeldCompany]:
        """Merge the tickers one registrant trades under (Alphabet's GOOG and GOOGL) into one."""
        groups: dict[str, list[HeldCompany]] = {}
        for ticker, company in held.items():
            registrant = self._table.by_ticker(ticker)
            groups.setdefault(registrant.cik if registrant else f"ticker:{ticker}", []).append(
                company
            )
        merged: dict[str, HeldCompany] = {}
        for rows in groups.values():
            lead = max(rows, key=lambda c: c.records)
            merged[lead.ticker] = lead._replace(
                records=sum(r.records for r in rows),
                seed_records=sum(r.seed_records for r in rows),
                newest=max(r.newest for r in rows),
                oldest=min(r.oldest for r in rows),
            )
        return merged

    async def scope(self, name: str, held: Mapping[str, HeldCompany]) -> ScopeResult | None:
        """Return the sector ``name``'s members among ``held``, or None if it is not configured."""
        found = self._config.find(name)
        if found is None:
            return None
        key, sector = found
        members: list[Member] = []
        excluded: list[Excluded] = []
        for ticker, company in sorted(self._one_per_registrant(held).items()):
            if company.records < self._config.min_records:
                excluded.append(
                    Excluded(ticker, f"only {company.records} record(s) held; not researched")
                )
                continue
            registrant = self._table.by_ticker(ticker)
            if registrant is None:
                excluded.append(Excluded(ticker, "not in the SEC company table"))
                continue
            sic = await self._sic_of(registrant.cik)
            if sic is None:
                excluded.append(Excluded(ticker, "the SEC states no SIC code"))
                continue
            seeded = company.seed_records == company.records
            entity = EntityRef(
                name=registrant.name,
                kind=EntityKind.COMPANY,
                ticker=ticker,
                cik=registrant.cik,
                confidence=1.0,
            )
            if any(lo <= sic.code <= hi for lo, hi in sector.core):
                members.append(Member(entity, company.records, seeded, sic, None))
                continue
            adjacent = next((a for a in sector.adjacent if a.sic == sic.code), None)
            if adjacent is not None:
                members.append(Member(entity, company.records, seeded, sic, adjacent.reason))
            else:
                label = sic.description or "no description"
                excluded.append(Excluded(ticker, f"SIC {sic.code} ({label}) is outside {key}"))
        ranked = sorted(members, key=lambda m: (m.seeded, -m.records, m.entity.ticker or ""))
        cap = self._config.max_companies
        for dropped in ranked[cap:]:
            excluded.append(
                Excluded(dropped.entity.ticker or "", f"beyond the cap of {cap} companies")
            )
        return ScopeResult(key, tuple(ranked[:cap]), tuple(excluded))
