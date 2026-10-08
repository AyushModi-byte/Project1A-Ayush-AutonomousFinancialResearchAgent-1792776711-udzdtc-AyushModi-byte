"""Assemble the validated entity list for a query (P21; PRD §14).

Two sources are merged: what the model *proposed* and what the deterministic scan *found*. The
model's list is only a proposal - each item is checked against the query text (a model may not add
a company the request never mentions) and against the SEC table (a model may not supply an
identifier). The scan covers what the model forgot. Both end as the same
:class:`~agent.query_models.ResolvedEntity`, deduplicated by CIK so "Google" and "Alphabet" are one
entity.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from agent.entity_resolver import TickerTable, core_tokens, validate_proposal
from agent.entity_scan import Mention
from agent.query_config import QueryAnalysisConfig
from agent.query_heuristics import Counts
from agent.query_models import FlagCode, ProposedEntity, ResolvedEntity
from agent.text_norm import straighten_apostrophes
from ara.models.enums import EntityKind
from ara.models.primitives import EntityRef

__all__ = ["EntitySet", "build_entity_set"]

_WORD = re.compile(r"[a-z0-9]+")
_ARTICLE = re.compile(r"^(?:the|a|an)\s+")


@dataclass(frozen=True, slots=True)
class EntitySet:
    """The validated entities of a query, the flags explaining them, and their counts."""

    resolved: tuple[ResolvedEntity, ...]
    flags: tuple[tuple[FlagCode, str], ...]
    counts: Counts


def _catalogue(config: QueryAnalysisConfig) -> dict[str, tuple[EntityKind, str, str | None]]:
    """Map every segment / sector / index phrase (and its name) to its kind, name and parent."""
    table: dict[str, tuple[EntityKind, str, str | None]] = {}
    groups = (
        (EntityKind.SEGMENT, config.segments),
        (EntityKind.SECTOR, config.sectors),
        (EntityKind.INDEX, config.indices),
    )
    for kind, items in groups:
        for item in items:
            parent = getattr(item, "parent", None)
            for term in (*item.terms, item.name):
                table[term.lower()] = (kind, item.name, parent)
    return table


def _key(resolved: ResolvedEntity) -> tuple[str, str]:
    """Return the identity used to deduplicate: CIK for a company, else kind and name."""
    entity = resolved.entity
    if entity.cik is not None:
        return ("cik", entity.cik)
    return (entity.kind.value, entity.name.lower())


def build_entity_set(
    query: str,
    proposals: tuple[ProposedEntity, ...],
    mentions: list[Mention],
    table: TickerTable,
    config: QueryAnalysisConfig,
) -> EntitySet:
    """Validate model proposals, add scan findings, and count the result.

    Args:
        query: The raw request, used to confirm a proposal is actually named in it.
        proposals: The model's entity list; empty on the heuristic path.
        mentions: The deterministic scan's findings.
        table: The SEC table.
        config: Catalogues for segments, sectors and indices.
    """
    catalogue = _catalogue(config)
    words = set(_WORD.findall(straighten_apostrophes(query.lower())))
    flags: list[tuple[FlagCode, str]] = []
    scan_ciks = {
        m.surface: table.match_name(m.name).registrant
        for m in mentions
        if m.kind is EntityKind.COMPANY and m.ticker is None
    }
    scan_ciks |= {m.surface: table.by_ticker(m.ticker) for m in mentions if m.ticker}
    known_ciks = {r.cik for r in scan_ciks.values() if r is not None}

    resolved: dict[tuple[str, str], ResolvedEntity] = {}

    def add(item: ResolvedEntity) -> None:
        resolved.setdefault(_key(item), item)

    for proposal in proposals:
        hit = catalogue.get(_ARTICLE.sub("", proposal.name.lower()).strip())
        if hit is not None:
            proposal = proposal.model_copy(update={"kind": hit[0], "name": hit[1]})
        item, item_flags = validate_proposal(proposal, table)
        in_query = (
            bool(set(core_tokens(proposal.name, table.suffixes)) <= words)
            or (item.entity.cik in known_ciks)
            or hit is not None
        )
        if not in_query:
            flags.append(
                (
                    FlagCode.ENTITY_NOT_IN_QUERY,
                    f"model listed {proposal.name!r}, which the query does not mention; dropped",
                )
            )
            continue
        flags += item_flags
        add(item)

    for mention in mentions:
        if mention.kind is EntityKind.COMPANY:
            proposal = ProposedEntity(
                name=mention.surface if mention.ticker is None else mention.name,
                kind=EntityKind.COMPANY,
                ticker=mention.ticker,
            )
            item, item_flags = validate_proposal(proposal, table)
            item = item.model_copy(update={"surface": mention.surface})
            before = len(resolved)
            add(item)
            if proposals and len(resolved) > before:
                flags.append(
                    (
                        FlagCode.ENTITY_ADDED_BY_TABLE,
                        f"{mention.surface!r} was found by the SEC-table scan but not listed "
                        "by the model",
                    )
                )
                flags += item_flags
        else:
            ref = EntityRef(name=mention.name, kind=mention.kind)
            add(ResolvedEntity(entity=ref, resolution="n/a", surface=mention.surface))

    for item in list(resolved.values()):
        parent = catalogue.get(item.entity.name.lower(), (None, "", None))[2]
        if item.entity.kind is EntityKind.SEGMENT and parent:
            match = table.match_name(parent)
            if match.registrant is None:
                continue
            company, _ = validate_proposal(
                ProposedEntity(name=match.registrant.name, kind=EntityKind.COMPANY), table
            )
            before = len(resolved)
            add(company.model_copy(update={"surface": parent}))
            if len(resolved) > before:
                flags.append(
                    (
                        FlagCode.ENTITY_ADDED_BY_TABLE,
                        f"{company.entity.name} added as the reporter of segment "
                        f"{item.entity.name}",
                    )
                )

    final = tuple(resolved.values())
    return EntitySet(resolved=final, flags=tuple(flags), counts=_count(final, table))


def _count(resolved: tuple[ResolvedEntity, ...], table: TickerTable) -> Counts:
    """Count entities by kind for the type and ambiguity rules."""
    companies = [r for r in resolved if r.entity.kind is EntityKind.COMPANY]
    names: list[str] = []
    for r in companies:
        names += [r.surface.lower(), " ".join(core_tokens(r.entity.name, table.suffixes))]
    return Counts(
        companies=len(companies),
        segments=sum(r.entity.kind is EntityKind.SEGMENT for r in resolved),
        sectors_or_indices=sum(
            r.entity.kind in (EntityKind.SECTOR, EntityKind.INDEX) for r in resolved
        ),
        unresolved=sum(r.entity.cik is None for r in companies),
        company_names=tuple(names),
    )
