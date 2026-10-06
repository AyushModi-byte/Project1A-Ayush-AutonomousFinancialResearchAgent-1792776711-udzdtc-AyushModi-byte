"""Choosing the peer set for ``peer_comparison`` (T09): the order of sources, and the record.

The order is the Blueprint's chain, with the caller first:

1. **Caller-named peers** (``peers``) override everything: they are validated against SEC and
   annotated, never filtered.
2. **FMP's peer list**, scored on SEC-reported SIC and dated market-cap proximity.
3. **Model suggestions**, only when fewer than ``num_peers`` candidates qualified, and only those
   SEC's registry confirms (:func:`~tools.peer_candidates.validate_proposals`).

Every source that failed is a note, not an error: FMP unavailable means the model and the caller are
the remaining ways in. Only a call that ends with *no* selectable peer raises, with what was tried.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from ara.errors import AraError, DataQualityError
from tools.peer_candidates import PeerProposer, SecDirectory, build_evidence, validate_proposals
from tools.peer_config import PeerPolicy
from tools.peer_fmp import FmpPeerAdapter, MarketCaps
from tools.peer_models import LlmReport, PeerCandidate, PeerSelection, SubjectInfo
from tools.peer_score import Evidence, select_peers

__all__ = ["Chosen", "choose_peers"]


@dataclass(slots=True)
class Chosen:
    """The selection, and the evidence behind each candidate."""

    selection: PeerSelection
    evidence: dict[str, Evidence]
    used_llm: bool


async def _caps(
    fmp: FmpPeerAdapter | None, tickers: list[str], notes: list[str]
) -> MarketCaps | None:
    if fmp is None or not tickers:
        return None
    try:
        return await fmp.market_caps(tickers)
    except AraError as exc:
        notes.append(
            f"FMP market caps unavailable ({type(exc).__name__}): size proximity was not scored"
        )
        return None


def _fill(first: MarketCaps | None, fallback: MarketCaps | None) -> MarketCaps | None:
    """``first``'s caps plus any ``fallback`` cap for a ticker it lacks (never overriding)."""
    if first is None or fallback is None:
        return first or fallback
    for ticker, cap in fallback.caps.items():
        first.caps.setdefault(ticker, cap)
    return first


async def choose_peers(
    subject: SubjectInfo,
    *,
    num_peers: int,
    user_peers: list[str] | None,
    fmp: FmpPeerAdapter | None,
    sec: SecDirectory,
    proposer: PeerProposer | None,
    policy: PeerPolicy,
    now: datetime,
) -> Chosen:
    """Select up to ``num_peers`` peers for ``subject``.

    Raises:
        ara.errors.DataQualityError: No candidate could be selected; the message lists what each
            source yielded.
    """
    notes: list[str] = []
    peer_caps: MarketCaps | None = None
    limit = policy.selection.max_candidates
    sources: dict[str, tuple[str, ...]]
    if user_peers:
        sources = dict.fromkeys(user_peers, ("user",))
    else:
        sources = {}
        if fmp is not None:
            try:
                rows, when, url = await fmp.peers(subject.ticker)
                sources = {r.ticker: ("fmp_peers",) for r in rows[:limit]}
                peer_caps = MarketCaps(
                    retrieved_at=when,
                    url=url,
                    caps={r.ticker: (r.market_cap, None) for r in rows if r.market_cap},
                )
                if not rows:
                    notes.append("FMP returned no peers for this symbol")
            except AraError as exc:
                notes.append(
                    f"FMP peer list unavailable ({type(exc).__name__}: {exc.message[:120]})"
                )
        else:
            notes.append("no FMP adapter is configured")

    caps = _fill(await _caps(fmp, list(sources), notes), peer_caps)
    evidence = await build_evidence(sources, sec, caps, subject=subject.ticker, now=now)
    candidates, rationale = select_peers(
        subject, evidence, num_peers=num_peers, policy=policy, user_supplied=bool(user_peers)
    )
    llm = LlmReport(asked=False)
    used_llm = False
    selected = [c for c in candidates if c.status == "selected"]
    if not user_peers and len(selected) < num_peers and proposer is not None:
        llm, extra = await _ask_model(subject, proposer, sec, set(sources), policy, notes)
        if extra:
            more_caps = await _caps(fmp, extra, notes)
            caps = _fill(caps, more_caps)
            evidence += await build_evidence(
                dict.fromkeys(extra, ("llm",)), sec, more_caps, subject=subject.ticker, now=now
            )
            candidates, rationale = select_peers(
                subject, evidence, num_peers=num_peers, policy=policy, user_supplied=False
            )
            used_llm = any("llm" in c.sources for c in candidates if c.status == "selected")
    elif not user_peers and len(selected) < num_peers:
        notes.append(
            "fewer peers qualified than requested and no language model is configured to suggest "
            "more"
        )

    selected = [c for c in candidates if c.status == "selected"]
    if not selected:
        raise DataQualityError(
            f"no peer could be selected for {subject.ticker}: "
            + (
                f"{len(candidates)} candidate(s) considered, none qualified "
                f"({_reasons(candidates)}); "
                if candidates
                else "no candidates were found; "
            )
            + "; ".join(notes)
            + ". Name peers with the 'peers' argument. No peer is invented."
        )
    method: Literal["user_supplied", "sic_market_cap", "sic_market_cap_llm"] = (
        "user_supplied" if user_peers else ("sic_market_cap_llm" if used_llm else "sic_market_cap")
    )
    return Chosen(
        PeerSelection(
            method=method,
            subject=subject,
            selected=tuple(c.ticker for c in selected),
            candidates=candidates,
            rationale=rationale,
            llm=llm,
            notes=tuple(notes),
        ),
        {e.ticker: e for e in evidence},
        used_llm,
    )


def _reasons(candidates: tuple[PeerCandidate, ...]) -> str:
    return "; ".join(f"{c.ticker}: {c.reason}" for c in candidates[:4])[:300]


async def _ask_model(
    subject: SubjectInfo,
    proposer: PeerProposer,
    sec: SecDirectory,
    known: set[str],
    policy: PeerPolicy,
    notes: list[str],
) -> tuple[LlmReport, list[str]]:
    try:
        proposals = await proposer.propose(
            subject.ticker,
            subject.name,
            subject.industry or (subject.sic.description if subject.sic else None),
            policy.selection.llm_max_suggestions,
        )
    except AraError as exc:
        notes.append(f"model peer suggestions unavailable ({type(exc).__name__})")
        return LlmReport(asked=True), []
    accepted, report = await validate_proposals(proposals, sec, exclude=frozenset({subject.ticker}))
    return report, [t for t in accepted if t not in known]
