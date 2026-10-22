"""Scope a request about earlier research to the companies memory holds (P48; ADR-135).

"Based on the companies you've already researched, what themes emerge across the technology
sector?" names a sector and no company. The companies are the ones memory holds records for that
the SEC classifies in that sector (``config/sectors.yaml``); the run then researches those, and the
choice, the rule and the companies left out are disclosed as assumptions.
"""

from __future__ import annotations

from collections import defaultdict

from agent.sector_scope import Excluded, Member, ScopeResult
from ara.models.enums import EntityKind, QueryType
from ara.models.planning import Assumption, QueryProfile
from ara.models.primitives import EntityRef
from graph.runtime import GraphRuntime

__all__ = ["MemoryScope", "scope_to_memory"]

_SELECTED = "memory_scope"
_LEFT_OUT = "memory_scope_left_out"


class MemoryScope:
    """The scoped profile and the assumptions that disclose the choice."""

    def __init__(self, profile: QueryProfile, assumptions: tuple[Assumption, ...]) -> None:
        self.profile = profile
        self.assumptions = assumptions


def _name(member: Member) -> str:
    return f"{member.entity.name} ({member.entity.ticker})"


def _selected(scope: ScopeResult) -> Assumption:
    names = ", ".join(_name(m) for m in scope.members)
    seeded = [m.entity.ticker for m in scope.members if m.seeded]
    adjacent = [m for m in scope.members if m.adjacent_reason]
    rule = (
        f"A held company is in the {scope.sector} sector when the SEC's SIC code puts it there "
        "(config/sectors.yaml); a name list is never used."
    )
    if seeded:
        rule += (
            f" Held only from the seed corpus (verbatim filing extracts, not earlier research): "
            f"{', '.join(t for t in seeded if t)}."
        )
    if adjacent:
        notes = "; ".join(
            f"{m.entity.ticker}: SIC {m.sic.code} ({m.sic.description or 'no description'}), "
            f"{m.adjacent_reason}"
            for m in adjacent
        )
        rule += f" Kept as adjacent: {notes}."
    return Assumption(
        assumption_id=_SELECTED,
        dimension="companies drawn from memory",
        chosen=f"the {len(scope.members)} {scope.sector} companies memory holds: {names}"[:500],
        alternatives=(
            "core technology companies only (drop the adjacent ones)",
            "name the companies to include",
        ),
        rationale=rule[:1000],
        confidence=0.8,
    )


def _left_out(excluded: tuple[Excluded, ...]) -> Assumption | None:
    if not excluded:
        return None
    groups: dict[str, list[str]] = defaultdict(list)
    for item in excluded:
        reason = (
            "outside the sector"
            if "is outside" in item.reason
            else "beyond the cap of companies"
            if item.reason.startswith("beyond the cap")
            else item.reason
        )
        groups[reason].append(item.ticker)
    text = "; ".join(f"{', '.join(tickers)} ({reason})" for reason, tickers in groups.items())
    return Assumption(
        assumption_id=_LEFT_OUT,
        dimension="held companies left out",
        chosen=text[:500],
        alternatives=(),
        rationale="Memory holds these tickers too; they are not in the requested sector or were "
        "not researched enough to draw on."[:1000],
        confidence=0.8,
    )


async def scope_to_memory(
    rt: GraphRuntime, profile: QueryProfile
) -> tuple[MemoryScope | None, str | None]:
    """Return the scoped profile, or why no scope was made (None, reason).

    Scoping applies to a memory-synthesis request that names a sector and no company.
    """
    if profile.query_type is not QueryType.MEMORY_SYNTHESIS or rt.memory is None:
        return None, None
    if rt.sector_scoper is None or any(e.kind is EntityKind.COMPANY for e in profile.entities):
        return None, None
    sector = next((e for e in profile.entities if e.kind is EntityKind.SECTOR), None)
    if sector is None:
        return None, "the request names no sector to scope memory by"
    held = await rt.memory.held_companies()
    scope = await rt.sector_scoper.scope(sector.name, held)
    if scope is None:
        return None, f"no sector rule is configured for {sector.name!r}"
    if not scope.members:
        return None, f"memory holds no researched {sector.name} company"
    companies: tuple[EntityRef, ...] = tuple(m.entity for m in scope.members)
    assumptions = [_selected(scope)]
    left_out = _left_out(scope.excluded)
    if left_out is not None:
        assumptions.append(left_out)
    scoped = profile.model_copy(update={"entities": (*profile.entities, *companies)})
    return MemoryScope(scoped, tuple(assumptions)), None
