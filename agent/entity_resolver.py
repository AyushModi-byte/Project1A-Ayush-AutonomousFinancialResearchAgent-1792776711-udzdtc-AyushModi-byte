"""Deterministic entity resolution against the SEC company-tickers table (P21; PRD §14).

The rule is that an identifier comes from the table or it does not exist. The model may *propose*
that "Alphabet" is in the query and that its ticker is "GOOGL"; this module checks the name against
the real registrant list and either confirms it, replaces the guess, or reports the entity as
unresolved. Nothing here guesses.

How a name is matched, strictest first:

1. **alias** - a configured alternative name ("Google" for Alphabet) is rewritten, then matched as
   below. The alias target must itself be in the table, so an alias cannot invent a company.
2. **exact** - the name equals a registrant's *core name* (legal suffixes such as ``Inc``, ``Corp``,
   ``Holdings`` and punctuation removed from the end), so "Apple Inc." and "Apple" both match
   ``Apple Inc.`` but not ``Apple Hospitality REIT``.
3. **prefix** - the name is the leading words of exactly one registrant ("Palantir" for
   ``Palantir Technologies``). Confidence is lower than for an exact match.

Several registrants for one name is ``ambiguous`` and stays unresolved with its candidates listed:
choosing among them is the disambiguator's job (P22), not a guess made here.

A registrant often has several tickers (share classes, preferred stock, notes). The **primary**
ticker is the first one in the table's own order that has no ``-`` (preferreds are written
``JPM-PC``), which is deterministic and needs no market data.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from agent.query_config import QueryAnalysisConfig
from agent.query_models import FlagCode, ProposedEntity, ResolvedEntity
from agent.text_norm import CURLY_APOSTROPHE
from ara.models.enums import EntityKind
from ara.models.primitives import EntityRef
from tools.sec_index import CompanyRef

__all__ = ["Registrant", "TickerTable", "core_tokens", "validate_proposal"]

_WORD = re.compile(r"[a-z0-9]+")
_POSSESSIVE = re.compile(rf"['{CURLY_APOSTROPHE}]s\b")
Resolution = Literal["exact", "alias", "prefix", "ticker_hint", "ambiguous", "unresolved", "n/a"]


@dataclass(frozen=True, slots=True)
class Registrant:
    """One SEC registrant: a CIK, its name as filed, and every ticker it trades under."""

    cik: str
    name: str
    tickers: tuple[str, ...]

    @property
    def primary_ticker(self) -> str:
        """Return the first ticker without a ``-`` (a preferred or note), else the first."""
        plain = [ticker for ticker in self.tickers if "-" not in ticker]
        return (plain or list(self.tickers))[0]


@dataclass(frozen=True, slots=True)
class NameMatch:
    """The outcome of matching a name against the table."""

    resolution: Resolution
    registrant: Registrant | None = None
    candidates: tuple[str, ...] = ()
    via_alias: bool = False


def core_tokens(name: str, suffixes: frozenset[str]) -> tuple[str, ...]:
    """Return a name's lower-case words with trailing legal suffixes removed.

    "AMAZON COM INC" -> ``("amazon",)``; "Wells Fargo & Company/MN" -> ``("wells", "fargo")``.
    A name made only of suffix words keeps its first word rather than becoming empty.
    """
    words = _WORD.findall(_POSSESSIVE.sub("", name.lower()))
    while len(words) > 1 and words[-1] in suffixes:
        words.pop()
    return tuple(words)


class TickerTable:
    """The SEC company-tickers table, indexed for deterministic name resolution.

    Args:
        tickers: Ticker to :class:`~tools.sec_index.CompanyRef`, in the file's own order (which is
            what makes the primary-ticker choice deterministic).
        config: Supplies the alias map and the legal-suffix list.
    """

    def __init__(self, tickers: Mapping[str, CompanyRef], config: QueryAnalysisConfig) -> None:
        self._suffixes = frozenset(config.legal_suffixes)
        self._aliases = {
            core_tokens(key, self._suffixes): core_tokens(value, self._suffixes)
            for key, value in config.aliases.items()
        }
        names: dict[str, str] = {}
        symbols: dict[str, list[str]] = {}
        for ticker, ref in tickers.items():
            names.setdefault(ref.cik, ref.name)
            symbols.setdefault(ref.cik, []).append(ticker.upper())
        self._by_cik = {
            cik: Registrant(cik=cik, name=names[cik], tickers=tuple(symbols[cik])) for cik in names
        }
        self._by_ticker = {ticker.upper(): self._by_cik[ref.cik] for ticker, ref in tickers.items()}
        self._exact: dict[tuple[str, ...], list[str]] = {}
        self._prefix: dict[tuple[str, ...], list[str]] = {}
        for cik, registrant in self._by_cik.items():
            core = core_tokens(registrant.name, self._suffixes)
            self._exact.setdefault(core, []).append(cik)
            for size in range(1, len(core)):
                self._prefix.setdefault(core[:size], []).append(cik)

    # ------------------------------------------------------------------ lookups
    @property
    def suffixes(self) -> frozenset[str]:
        """Return the legal-suffix words this table strips from names."""
        return self._suffixes

    def by_ticker(self, ticker: str) -> Registrant | None:
        """Return the registrant that trades under ``ticker``, or None."""
        return self._by_ticker.get(ticker.strip().upper())

    def has_core(self, tokens: tuple[str, ...]) -> bool:
        """Return True when ``tokens`` is the core name of some registrant (or an alias)."""
        return tokens in self._exact or tokens in self._aliases

    def match_name(self, name: str) -> NameMatch:
        """Match a company name against the table (alias, exact, then unique prefix)."""
        tokens = core_tokens(name, self._suffixes)
        if not tokens:
            return NameMatch("unresolved")
        aliased = self._aliases.get(tokens)
        if aliased is not None:
            inner = self._match_tokens(aliased, allow_prefix=True)
            if inner.registrant is not None:
                return NameMatch("alias", inner.registrant, via_alias=True)
            return NameMatch(inner.resolution, None, inner.candidates, via_alias=True)
        return self._match_tokens(tokens, allow_prefix=True)

    def _match_tokens(self, tokens: tuple[str, ...], *, allow_prefix: bool) -> NameMatch:
        """Exact core match first; a unique registrant sharing the leading words second."""
        exact = self._exact.get(tokens, [])
        if len(exact) == 1:
            return NameMatch("exact", self._by_cik[exact[0]])
        if len(exact) > 1:
            return NameMatch("ambiguous", None, self._names(exact))
        if allow_prefix and (len(tokens) > 1 or len(tokens[0]) >= 4):
            prefixed = self._prefix.get(tokens, [])
            if len(prefixed) == 1:
                return NameMatch("prefix", self._by_cik[prefixed[0]])
            if len(prefixed) > 1:
                return NameMatch("ambiguous", None, self._names(prefixed))
        return NameMatch("unresolved")

    def _names(self, ciks: list[str]) -> tuple[str, ...]:
        """Return up to five registrant names for an ambiguity message."""
        return tuple(self._by_cik[cik].name for cik in ciks[:5])


# ---------------------------------------------------------------------------- proposals
def _entity_ref(
    registrant: Registrant, confidence: float, alias: str, stated_ticker: str | None
) -> EntityRef:
    """Build a company :class:`EntityRef` carrying table identifiers only.

    A ticker the request or the model *stated* is kept when the table confirms it belongs to this
    registrant ("T" for AT&T, whose first-listed symbol is a note), else the primary is used.
    """
    stated = stated_ticker.upper() if stated_ticker else None
    ticker = stated if stated in registrant.tickers else registrant.primary_ticker
    aliases = () if alias.lower() == registrant.name.lower() else (alias,)
    return EntityRef(
        name=registrant.name,
        kind=EntityKind.COMPANY,
        ticker=ticker,
        cik=registrant.cik,
        confidence=confidence,
        aliases=aliases,
    )


def _share_a_word(left: str, right: str, suffixes: frozenset[str]) -> bool:
    """Return True when two names share a significant word (>= 3 letters, not a legal suffix)."""
    first = {w for w in core_tokens(left, suffixes) if len(w) >= 3 and w not in suffixes}
    second = {w for w in core_tokens(right, suffixes) if len(w) >= 3 and w not in suffixes}
    return bool(first & second)


def validate_proposal(
    proposal: ProposedEntity, table: TickerTable
) -> tuple[ResolvedEntity, list[tuple[FlagCode, str]]]:
    """Validate one model-proposed entity against the table.

    The model's ticker is consulted only to cross-check the name. Non-company kinds (sector,
    segment, index, ...) have no registrant and pass through as ``n/a``.

    Returns:
        The resolved entity and any flags that explain a rejection or override.
    """
    flags: list[tuple[FlagCode, str]] = []
    if proposal.kind is not EntityKind.COMPANY:
        ref = EntityRef(name=proposal.name, kind=proposal.kind)
        return ResolvedEntity(entity=ref, resolution="n/a", surface=proposal.name), flags

    match = table.match_name(proposal.name)
    hinted = table.by_ticker(proposal.ticker) if proposal.ticker else None
    if match.registrant is not None:
        confidence = {"exact": 1.0, "alias": 0.95, "prefix": 0.8}[match.resolution]
        if hinted is not None and hinted.cik != match.registrant.cik:
            flags.append(
                (
                    FlagCode.TICKER_HINT_CONFLICT,
                    f"model gave {proposal.ticker} for {proposal.name!r}, which the SEC table "
                    f"assigns to {hinted.name}; the name was resolved to "
                    f"{match.registrant.name} instead",
                )
            )
        elif proposal.ticker and hinted is None:
            flags.append(
                (
                    FlagCode.TICKER_HINT_REJECTED,
                    f"model gave {proposal.ticker!r} for {proposal.name!r}, which is not in the "
                    "SEC table; the table's ticker was used",
                )
            )
        ref = _entity_ref(match.registrant, confidence, proposal.name, proposal.ticker)
        return (
            ResolvedEntity(
                entity=ref,
                resolution=match.resolution,
                surface=proposal.name,
                listing_hint=proposal.listing_hint,
            ),
            flags,
        )
    if hinted is not None and _share_a_word(proposal.name, hinted.name, table.suffixes):
        ref = _entity_ref(hinted, 0.7, proposal.name, proposal.ticker)
        return (
            ResolvedEntity(
                entity=ref,
                resolution="ticker_hint",
                surface=proposal.name,
                listing_hint=proposal.listing_hint,
            ),
            flags,
        )
    if proposal.ticker:
        flags.append(
            (
                FlagCode.TICKER_HINT_REJECTED,
                f"model gave {proposal.ticker!r} for {proposal.name!r}, but "
                + (
                    f"that ticker belongs to {hinted.name}, an unrelated name"
                    if hinted is not None
                    else "no such ticker is in the SEC table"
                ),
            )
        )
    code = (
        FlagCode.ENTITY_AMBIGUOUS if match.resolution == "ambiguous" else FlagCode.ENTITY_UNRESOLVED
    )
    shown = (
        f"matches several registrants ({'; '.join(match.candidates)})"
        if match.candidates
        else "is not in the SEC company-tickers table (private, foreign-listed or unknown)"
    )
    flags.append((code, f"{proposal.name!r} {shown}; no identifier was assigned"))
    ref = EntityRef(
        name=proposal.name,
        kind=EntityKind.COMPANY,
        confidence=0.3 if match.candidates else 0.0,
    )
    return (
        ResolvedEntity(
            entity=ref,
            resolution="ambiguous" if match.candidates else "unresolved",
            surface=proposal.name,
            candidates=match.candidates,
            listing_hint=proposal.listing_hint,
        ),
        flags,
    )
