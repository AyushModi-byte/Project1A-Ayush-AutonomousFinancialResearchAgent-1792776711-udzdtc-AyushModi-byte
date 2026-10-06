"""Turning candidate tickers into scored evidence, and validating model suggestions (T09).

Every candidate - from FMP's peer list, from a model, or named by the caller - goes through the same
check against **SEC's own registry**: a ticker SEC does not list is rejected with that reason, and
one it lists contributes its legal name and its SIC code (read from SEC's submissions file, the only
source ARA-1 trusts for industry). Market caps arrive in one FMP batch, dated.

**Model suggestions are untrusted.** A model may propose a ticker that does not exist, that SEC
lists under another company, or one that is the subject itself. A suggestion is accepted only if the
ticker is in SEC's registry *and* the company name the model gave agrees with SEC's name for it
(case, punctuation and corporate suffix aside); otherwise it is dropped and the reason recorded in
:class:`~tools.peer_models.LlmReport`. The wire schema is flat - Gemini answers HTTP 400 to length
limits on nested objects (P10) - and limits are applied after parsing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel

from ara.errors import AraError, EntityNotFoundError
from tools.peer_fmp import MarketCaps
from tools.peer_models import LlmReport
from tools.peer_score import Evidence
from tools.profile_conflicts import core_name_tokens
from tools.profile_models import Origin, SicInfo, Sourced
from tools.sec_index import CompanyRef, Submissions

__all__ = [
    "LlmPeerProposer",
    "PeerProposal",
    "PeerProposer",
    "SecDirectory",
    "build_evidence",
    "validate_proposals",
]


class SecDirectory(Protocol):
    """The slice of :class:`~tools.sec_client.EdgarClient` this module uses."""

    async def resolve_ticker(self, ticker: str) -> CompanyRef:
        """Resolve a ticker from SEC's registry."""
        ...

    async def submissions(self, cik: str) -> Submissions:
        """Return a company's identity facts and filing index."""
        ...


@dataclass(frozen=True, slots=True)
class PeerProposal:
    """One model suggestion, untrusted."""

    ticker: str
    name: str
    reason: str


class PeerProposer(Protocol):
    """Anything that can suggest peers for a company."""

    async def propose(
        self, ticker: str, name: str, industry: str | None, limit: int
    ) -> Sequence[PeerProposal]:
        """Return suggestions; raise :class:`~ara.errors.LLMError` on a provider failure."""
        ...


class _WirePeer(BaseModel):
    ticker: str
    name: str
    reason: str


class _WirePeers(BaseModel):
    peers: list[_WirePeer]


_SYSTEM = (
    "You suggest publicly listed companies that are direct competitors or close comparables of a "
    "named company, for a financial research tool. Give the exact US stock ticker and the "
    "company's own name for each. Suggest only companies you are certain are listed in the US; "
    "never invent a ticker. Return JSON only."
)


class LlmPeerProposer:
    """Suggests peers with a model routed for the ``reason`` task.

    Args:
        router: An :class:`agent.llm.router.LLMRouter` (or anything with its ``generate_model``).
    """

    def __init__(self, router: object) -> None:
        self._router = router

    async def propose(
        self, ticker: str, name: str, industry: str | None, limit: int
    ) -> Sequence[PeerProposal]:
        """Ask the model; every suggestion is untrusted until :func:`validate_proposals`."""
        where = f" in the {industry} industry" if industry else ""
        prompt = (
            f"Suggest up to {limit} peers of {name} ({ticker}){where}. Return "
            '{"peers": [{"ticker": ..., "name": ..., "reason": ...}]}.'
        )
        result = await self._router.generate_model(  # type: ignore[attr-defined]
            "reason", prompt, _WirePeers, system=_SYSTEM, max_output_tokens=600
        )
        return [
            PeerProposal(p.ticker.strip().upper(), p.name.strip(), p.reason.strip()[:200])
            for p in result.value.peers[:limit]
            if p.ticker.strip()
        ]


async def validate_proposals(
    proposals: Sequence[PeerProposal], sec: SecDirectory, *, exclude: frozenset[str]
) -> tuple[list[str], LlmReport]:
    """Keep the suggestions SEC confirms; report the rest with the reason.

    Returns:
        ``(accepted tickers, report)``.
    """
    accepted: list[str] = []
    rejected: dict[str, str] = {}
    for proposal in proposals:
        ticker = proposal.ticker
        if ticker in exclude or ticker in accepted:
            rejected[ticker] = "the subject itself or already proposed"
            continue
        try:
            company = await sec.resolve_ticker(ticker)
        except EntityNotFoundError:
            rejected[ticker] = "not in SEC's registry (a mistyped, private or delisted ticker)"
            continue
        if not _subset(proposal.name, company.name):  # equal names are subsets of each other
            rejected[ticker] = (
                f"SEC lists {ticker} as {company.name!r}, not {proposal.name!r}: wrong company"
            )
            continue
        accepted.append(ticker)
    report = LlmReport(
        asked=True,
        proposed=tuple(p.ticker for p in proposals),
        accepted=tuple(accepted),
        rejected=rejected,
    )
    return accepted, report


def _subset(proposed: str, sec_name: str) -> bool:
    """True when one name's distinctive words are all in the other's ("Oracle" in "ORACLE CORP")."""
    first, second = set(core_name_tokens(proposed)), set(core_name_tokens(sec_name))
    return bool(first) and bool(second) and (first <= second or second <= first)


async def build_evidence(
    tickers: Mapping[str, tuple[str, ...]],
    sec: SecDirectory,
    caps: MarketCaps | None,
    *,
    subject: str,
    now: datetime,
) -> list[Evidence]:
    """Evidence for each candidate: SEC identity and SIC, and the dated market cap if FMP gave one.

    Args:
        tickers: Candidate ticker -> the sources that proposed it.
        sec: SEC's registry and submissions.
        caps: FMP's batch market caps, or None if FMP was unavailable.
        subject: The subject's ticker, which is never its own peer.
        now: Retrieval time stamped on SEC-derived values.
    """
    items = [(t, s) for t, s in tickers.items() if t != subject]
    return list(await asyncio.gather(*(_one(t, s, sec, caps, now) for t, s in items)))


async def _one(
    ticker: str, sources: tuple[str, ...], sec: SecDirectory, caps: MarketCaps | None, now: datetime
) -> Evidence:
    try:
        company = await sec.resolve_ticker(ticker)
    except EntityNotFoundError:
        return Evidence(
            ticker, sources, rejection="not in SEC's registry: private, mistyped, or too new"
        )
    try:
        subs = await sec.submissions(company.cik)
    except AraError as exc:
        return Evidence(
            ticker,
            sources,
            name=company.name,
            cik=company.cik,
            rejection=f"SEC's filing record could not be read ({type(exc).__name__})",
        )
    sic = (
        Sourced(
            value=SicInfo(code=subs.sic, description=subs.sic_description),
            origin=Origin(
                source="sec_submissions",
                as_of=now.astimezone(UTC).date(),
                url=f"https://data.sec.gov/submissions/CIK{company.cik}.json",
                retrieved_at=now,
                note="SEC's submissions file is current as of retrieval",
            ),
        )
        if subs.sic and len(subs.sic) == 4 and subs.sic.isdigit()
        else None
    )
    cap = None
    if caps is not None and ticker in caps.caps:
        value, stamp = caps.caps[ticker]
        cap = Sourced(
            value=value,
            origin=Origin(
                source="fmp",
                as_of=stamp or caps.retrieved_at.date(),
                url=caps.url,
                retrieved_at=caps.retrieved_at,
                note=None if stamp else "FMP stated no date; dated by retrieval",
            ),
        )
    return Evidence(
        ticker,
        sources,
        name=company.name,
        cik=company.cik,
        sic=sic,
        market_cap=cap,
        fiscal_year_end=subs.fiscal_year_end,
    )
