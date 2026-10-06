"""Scoring and choosing peers (T09): SIC match, market-cap proximity, and a recorded rationale.

Pure functions; the weights and thresholds are data (``config/peer_selection.yaml``) and policy
defaults, not measurements (TD-067). The evidence for every candidate - which sources proposed it,
its SIC and how closely it matches, its market cap and date, the score - is kept in the result,
because the choice is a judgement a reader may want to overturn.

**What a caller-named peer is.** A user-supplied peer is *never* filtered by SIC or size: the caller
decided. It is still checked against SEC's registry (a ticker SEC does not list cannot be profiled
or compared), annotated with the same evidence, and noted when its industry differs from the
subject's, so the difference is visible rather than silently accepted.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from tools.peer_config import PeerPolicy
from tools.peer_models import PeerCandidate, SicLevel, SubjectInfo
from tools.profile_models import SicInfo, Sourced

__all__ = ["Evidence", "market_cap_score", "select_peers", "sic_level"]

_ORDER: dict[str, int] = {
    "exact": 4,
    "industry_group": 3,
    "major_group": 2,
    "different": 1,
    "unknown": 0,
}


@dataclass(frozen=True, slots=True)
class Evidence:
    """What was learned about one candidate before scoring."""

    ticker: str
    sources: tuple[str, ...]
    name: str | None = None
    cik: str | None = None
    sic: Sourced[SicInfo] | None = None
    market_cap: Sourced[float] | None = None
    rejection: str | None = None
    fiscal_year_end: str | None = None


def sic_level(subject: str | None, candidate: str | None) -> SicLevel:
    """How closely two 4-digit SIC codes match; ``unknown`` when either is missing."""
    if not subject or not candidate:
        return "unknown"
    if subject == candidate:
        return "exact"
    if subject[:3] == candidate[:3]:
        return "industry_group"
    if subject[:2] == candidate[:2]:
        return "major_group"
    return "different"


def market_cap_score(
    subject_cap: float | None, candidate_cap: float | None, span_decades: float
) -> tuple[float | None, float | None]:
    """``(score, ratio)``: 1 at equal size, falling linearly to 0 ``span_decades`` orders away."""
    if not subject_cap or not candidate_cap or subject_cap <= 0 or candidate_cap <= 0:
        return None, None
    ratio = candidate_cap / subject_cap
    return max(0.0, 1.0 - abs(math.log10(ratio)) / span_decades), ratio


def _score(level: SicLevel, cap_score: float | None, policy: PeerPolicy) -> tuple[float, float]:
    """``(sic_score, total)``.

    No market-cap evidence counts as **zero proximity**, not as neutral and not as "ignore the
    size term": a candidate whose size is unknown must not outrank one whose size is known and
    close, which is what dropping the term would do (found live: three unsized SIC matches
    beat a sized one).
    """
    sic_score = getattr(policy.selection.sic_level_score, level)
    weights = policy.selection.weights
    return sic_score, weights.sic * sic_score + weights.market_cap * (cap_score or 0.0)


def select_peers(
    subject: SubjectInfo,
    evidence: Sequence[Evidence],
    *,
    num_peers: int,
    policy: PeerPolicy,
    user_supplied: bool,
) -> tuple[tuple[PeerCandidate, ...], tuple[str, ...]]:
    """Score every candidate and choose; return all candidates (selected first) and a rationale."""
    subject_sic = subject.sic.code if subject.sic else None
    subject_cap = subject.market_cap.value if subject.market_cap else None
    floor = _ORDER[policy.selection.min_sic_level]
    scored: list[tuple[PeerCandidate, float, bool]] = []
    for item in evidence:
        level = sic_level(subject_sic, item.sic.value.code if item.sic else None)
        cap_score, ratio = market_cap_score(
            subject_cap,
            item.market_cap.value if item.market_cap else None,
            policy.selection.market_cap_span_decades,
        )
        sic_score, total = _score(level, cap_score, policy)
        eligible = item.rejection is None and (user_supplied or _ORDER[level] >= floor)
        reason = item.rejection or _why_not(level, subject_sic, item, user_supplied, eligible)
        scored.append(
            (
                PeerCandidate(
                    ticker=item.ticker,
                    name=item.name,
                    cik=item.cik,
                    sources=item.sources,  # type: ignore[arg-type]
                    sic=item.sic,
                    sic_level=level,
                    market_cap=item.market_cap,
                    market_cap_ratio=ratio,
                    sic_score=sic_score,
                    market_cap_score=cap_score,
                    score=round(total, 6),
                    status="rejected",
                    reason=reason or "",
                ),
                abs(math.log10(ratio)) if ratio else 99.0,
                eligible,
            )
        )
    return _choose(scored, num_peers, user_supplied, subject)


def _why_not(
    level: SicLevel, subject_sic: str | None, item: Evidence, user: bool, eligible: bool
) -> str | None:
    if eligible:
        return None
    mine = item.sic.value.code if item.sic else "none"
    if level == "unknown":
        return f"SEC gives no SIC code for {item.ticker}, so its industry cannot be matched"
    return f"different industry: SIC {mine} is outside the subject's major group ({subject_sic})"


def _choose(
    scored: list[tuple[PeerCandidate, float, bool]],
    num_peers: int,
    user_supplied: bool,
    subject: SubjectInfo,
) -> tuple[tuple[PeerCandidate, ...], tuple[str, ...]]:
    eligible = [s for s in scored if s[2]]
    if user_supplied:
        chosen = eligible[:num_peers] if num_peers else eligible
    else:
        chosen = sorted(eligible, key=lambda s: (-s[0].score, s[1], s[0].ticker))[:num_peers]
    chosen_tickers = [s[0].ticker for s in chosen]
    out: list[PeerCandidate] = []
    rationale: list[str] = []
    for cand, _, ok in scored:
        if cand.ticker in chosen_tickers:
            out.append(
                cand.model_copy(
                    update={"status": "selected", "reason": _selected(cand, subject, user_supplied)}
                )
            )
            continue
        reason = (
            cand.reason
            if not ok
            else (
                f"qualified (score {cand.score:.2f}) but ranked below the "
                f"{len(chosen_tickers)} selected"
            )
        )
        out.append(cand.model_copy(update={"reason": reason}))
    out.sort(
        key=lambda c: (
            c.status != "selected",
            chosen_tickers.index(c.ticker) if c.status == "selected" else 0,
            -c.score,
            c.ticker,
        )
    )
    for cand in out:
        if cand.status == "selected":
            rationale.append(f"{cand.ticker}: {cand.reason}")
    return tuple(out), tuple(rationale)


def _selected(cand: PeerCandidate, subject: SubjectInfo, user: bool) -> str:
    parts = [f"proposed by {', '.join(cand.sources)}"]
    if cand.sic:
        parts.append(
            f"SIC {cand.sic.value.code} ({cand.sic_level.replace('_', ' ')} match to "
            f"{subject.sic.code if subject.sic else '?'})"
        )
    else:
        parts.append("no SIC from SEC")
    if cand.market_cap_ratio is not None:
        parts.append(f"market cap {cand.market_cap_ratio:.3g}x the subject's")
    parts.append(f"score {cand.score:.2f}")
    if user:
        parts.insert(0, "named by the caller (not filtered)")
        if cand.sic_level in {"different", "unknown"}:
            parts.append("NOTE: its industry differs from the subject's")
    return "; ".join(parts)
