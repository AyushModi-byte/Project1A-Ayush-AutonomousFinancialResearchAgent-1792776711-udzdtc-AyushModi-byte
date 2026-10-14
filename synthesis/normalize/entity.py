"""Entity normalisation: which company a record is about (P27; PRD §32, §55; Blueprint §8).

Every evidence record carries an ``entity_id`` that is a **ticker**, because the cross-company
contamination filter (PRD §55) and the memory write guard both work on tickers. This module turns
whatever a source offered - a ticker, a CIK, a registered name, a nickname, a product, an
executive - into that one identifier, or into nothing.

**Authority.** The SEC's company-tickers table (passed in as :class:`Registrant` records; this
package never fetches it) decides who a ticker, a CIK or a registered name belongs to.
``config/entity_dictionary.yaml`` adds only nicknames and product names. Executives are added at run
time from the company-profile tool's own output (:meth:`EntityDirectory.add_executives`), never from
a list typed into the repository.

**Conservatism.** A name that two registrants share resolves to nothing, not to the first of them. A
company with several tickers resolves to one canonical ticker per CIK (the first the table lists),
so "GOOG" and "GOOGL" evidence meets under one id. In free text only distinctive mentions tag a
record: dictionary terms, tickers written the way filings write them (``NASDAQ: MSFT``, ``$MSFT``),
and registered names of two or more words. A lone common word that happens to be a company name
("Target") is not enough, and a text that mentions two companies has no single entity.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ara.errors import ConfigError
from ara.models.primitives import TICKER_RE
from synthesis.normalize.config import read_yaml

__all__ = [
    "EntityDirectory",
    "EntityMatch",
    "EntityMention",
    "Registrant",
    "load_entity_dictionary",
]

DICTIONARY_FILE: Final[str] = "entity_dictionary.yaml"
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9.&'\-]*")
_EXCHANGE_TICKER = re.compile(
    r"(?:\b(?:NASDAQ|NYSE(?:\s+American)?|AMEX|OTC|TSX|LSE)\s*:\s*|\$)(?P<t>[A-Z]{1,5}(?:\.[A-Z])?)\b"
)
Via = Literal["ticker", "cik", "name", "alias", "product", "executive"]


@dataclass(frozen=True, slots=True)
class Registrant:
    """One row of the SEC company-tickers table."""

    ticker: str
    cik: str
    name: str


@dataclass(frozen=True, slots=True)
class EntityMatch:
    """A resolved entity."""

    ticker: str
    """The canonical ticker (the first the table lists for this CIK)."""
    cik: str
    name: str
    via: Via


@dataclass(frozen=True, slots=True)
class EntityMention:
    """A company mentioned in a piece of text."""

    match: EntityMatch
    start: int
    end: int
    text: str


class _Company(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ticker: str
    aliases: tuple[str, ...] = ()
    products: tuple[str, ...] = ()


class _Dictionary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int
    legal_suffixes: tuple[str, ...] = Field(min_length=1)
    companies: tuple[_Company, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> _Dictionary:
        owner: dict[str, str] = {}
        for company in self.companies:
            if not TICKER_RE.match(company.ticker):
                raise ValueError(f"{company.ticker!r} is not a ticker symbol")
            for term in (*company.aliases, *company.products):
                key = _key(term)
                if not key:
                    raise ValueError(f"term {term!r} of {company.ticker} has no letters or digits")
                if owner.setdefault(key, company.ticker) != company.ticker:
                    raise ValueError(f"{term!r} belongs to both {owner[key]} and {company.ticker}")
        return self


def _key(text: str) -> str:
    return _NON_ALNUM.sub("", text.lower())


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(t for t in _NON_ALNUM.split(text.lower()) if t)


def _phrase(term: str) -> re.Pattern[str]:
    """Whole-phrase, case-insensitive; spaces and hyphens in the term are interchangeable."""
    parts = [re.escape(p) for p in re.split(r"[\s\-]+", term.strip()) if p]
    return re.compile(r"(?<![A-Za-z0-9])" + r"[\s\-]+".join(parts) + r"(?![A-Za-z0-9])", re.I)


@dataclass(frozen=True, slots=True)
class _Term:
    """A dictionary or executive term: the words as written, whose it is, and what kind."""

    text: str
    ticker: str
    via: Via


class EntityDirectory:
    """Resolve identifiers and names to a canonical ticker; tag text with the companies in it."""

    def __init__(
        self,
        registrants: Iterable[Registrant],
        *,
        legal_suffixes: Iterable[str],
        companies: Iterable[_Company] = (),
    ) -> None:
        self._suffixes = frozenset(s.lower() for s in legal_suffixes)
        self._by_cik: dict[str, EntityMatch] = {}
        self._cik_of: dict[str, str] = {}
        self._by_core: dict[str, set[str]] = {}
        for r in registrants:
            cik = r.cik.strip().lstrip("0") or "0"
            ticker = r.ticker.strip().upper()
            self._by_cik.setdefault(cik, EntityMatch(ticker, cik.zfill(10), r.name, "ticker"))
            self._cik_of.setdefault(ticker, cik)
            self._by_core.setdefault(self._core(r.name), set()).add(cik)
        self._terms: dict[str, _Term] = {}
        for company in companies:
            ticker = company.ticker.upper()
            for text in company.aliases:
                self._terms[_key(text)] = _Term(text, ticker, "alias")
            for text in company.products:
                self._terms[_key(text)] = _Term(text, ticker, "product")
        self._executives: dict[str, _Term] = {}
        self._scanner: list[tuple[re.Pattern[str], _Term]] = []
        self._rebuild_scanner()

    # ---------------------------------------------------------------------------- name handling
    def _core(self, name: str) -> str:
        """The registered name with trailing legal-form words removed, in comparison form."""
        words = list(_tokens(name))
        while len(words) > 1 and words[-1] in self._suffixes:
            words.pop()
        return " ".join(words)

    def _entity(self, ticker: str, via: Via) -> EntityMatch | None:
        cik = self._cik_of.get(ticker.upper())
        if cik is None:
            return None
        base = self._by_cik[cik]
        return EntityMatch(base.ticker, base.cik, base.name, via)

    def _unique_name(self, name: str) -> EntityMatch | None:
        ciks = self._by_core.get(self._core(name), set())
        if len(ciks) != 1:
            return None
        base = self._by_cik[next(iter(ciks))]
        return EntityMatch(base.ticker, base.cik, base.name, "name")

    # --------------------------------------------------------------------------------- lookups
    def resolve_ticker(self, raw: str) -> EntityMatch | None:
        """Resolve a ticker (any case) or a CIK, as a tool argument carries them."""
        text = raw.strip()
        if text.isdigit():
            base = self._by_cik.get(text.lstrip("0") or "0")
            return None if base is None else EntityMatch(base.ticker, base.cik, base.name, "cik")
        return self._entity(text, "ticker")

    def resolve(self, raw: str) -> EntityMatch | None:
        """Resolve free-form text to a company.

        Accepts a CIK, an upper-case ticker, a nickname, a product, a registered name or a
        registered executive.

        Returns None when nothing matches or when a name is shared by two registrants; an ambiguous
        name is not resolved to either. A ticker must be written in capitals here, because "On",
        "A" and "Target" are words as well as symbols.
        """
        text = raw.strip()
        if not text:
            return None
        if text.isdigit() or text == text.upper():
            found = self.resolve_ticker(text)
            if found is not None:
                return found
        term = self._terms.get(_key(text)) or self._executives.get(_key(text))
        if term is not None:
            return self._entity(term.ticker, term.via)
        return self._unique_name(text)

    def canonical_ticker(self, raw: str | None) -> str | None:
        """Return the canonical ticker for ``raw``, or None when it does not resolve."""
        found = self.resolve(raw) if raw else None
        return None if found is None else found.ticker

    def names_of(self, ticker: str) -> frozenset[str]:
        """Return the lower-case names a text may use for ``ticker`` as itself.

        The registered name without its legal form, the dictionary aliases and the ticker;
        used to tell "NVIDIA's revenue" (the whole company) from "Gaming revenue" (a part).
        """
        found = self.resolve_ticker(ticker)
        if found is None:
            return frozenset()
        names = {self._core(found.name), found.ticker.lower()}
        names |= {
            t.text.lower()
            for t in self._terms.values()
            if t.ticker == found.ticker and t.via == "alias"
        }
        return frozenset(n for n in names if n)

    # ---------------------------------------------------------------------------- executives
    def add_executives(self, ticker: str, names: Iterable[str]) -> int:
        """Register executive names read from a tool's output for ``ticker``; return how many.

        A name already tied to a different company is left with its first owner: two people who
        share a name must not tag a text for either.
        """
        found = self.resolve_ticker(ticker)
        if found is None:
            return 0
        added = 0
        for name in names:
            key = _key(name)
            if len(_tokens(name)) < 2 or not key:
                continue
            held = self._executives.setdefault(key, _Term(name, found.ticker, "executive"))
            added += held.ticker == found.ticker
        self._rebuild_scanner()
        return added

    # ------------------------------------------------------------------------------- scanning
    def _rebuild_scanner(self) -> None:
        terms = [*self._terms.values(), *self._executives.values()]
        terms.sort(key=lambda t: -len(t.text))
        self._scanner = [(_phrase(t.text), t) for t in terms]

    def find(self, text: str) -> list[EntityMention]:
        """Return the companies mentioned in ``text``, in order of appearance.

        Distinctive mentions only: dictionary aliases and products, registered executives, tickers
        in exchange or ``$TICKER`` form, and registered names of two or more words.
        """
        found: list[EntityMention] = []
        taken: list[tuple[int, int]] = []

        def add(match: EntityMatch | None, start: int, end: int) -> None:
            if match is None or any(start < hi and lo < end for lo, hi in taken):
                return
            taken.append((start, end))
            found.append(EntityMention(match, start, end, text[start:end]))

        for pattern, term in self._scanner:
            for m in pattern.finditer(text):
                add(self._entity(term.ticker, term.via), m.start(), m.end())
        for m in _EXCHANGE_TICKER.finditer(text):
            add(self._entity(m.group("t"), "ticker"), m.start("t"), m.end("t"))
        for start, end, match in self._multiword_names(text):
            add(match, start, end)
        return sorted(found, key=lambda x: x.start)

    def _multiword_names(self, text: str) -> list[tuple[int, int, EntityMatch]]:
        words = [(m.group(0), m.start(), m.end()) for m in _WORD.finditer(text)]
        out: list[tuple[int, int, EntityMatch]] = []
        for size in (4, 3, 2):
            for i in range(len(words) - size + 1):
                window = words[i : i + size]
                if not all(w[0][0].isupper() for w in window):
                    continue
                match = self._unique_name(" ".join(w[0] for w in window))
                if match is not None:
                    out.append((window[0][1], window[-1][2], match))
        return out

    def sole_entity(self, text: str) -> EntityMatch | None:
        """Return the one company ``text`` is about, or None when it names none or several."""
        mentions = self.find(text)
        if len({m.match.ticker for m in mentions}) != 1:
            return None
        return mentions[0].match


def load_entity_dictionary(
    registrants: Iterable[Registrant], config_dir: Path | None = None
) -> EntityDirectory:
    """Build the directory from the SEC table and ``config/entity_dictionary.yaml``.

    Raises:
        ara.errors.ConfigError: The dictionary is missing, malformed or lists a term twice.
    """
    try:
        spec = _Dictionary.model_validate(read_yaml(DICTIONARY_FILE, config_dir))
    except ValidationError as exc:
        raise ConfigError(
            f"config/{DICTIONARY_FILE} is invalid: {exc}", context={"file": DICTIONARY_FILE}
        ) from exc
    return EntityDirectory(
        registrants, legal_suffixes=spec.legal_suffixes, companies=spec.companies
    )
