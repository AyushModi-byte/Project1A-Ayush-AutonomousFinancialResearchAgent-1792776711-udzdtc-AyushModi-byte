"""Ranking lessons into strategy hints, and the pure functions a planner applies them with.

``strategy_hints(profile)`` (on :class:`~memory.episodic.EpisodicStore`) ranks the lessons that
apply to a request by ``support``, ``similarity`` to the request's signature and ``recency``
(weights in ``config/episodic.yaml``). The planner (P23) then calls :func:`order_candidates` and
:func:`budget_multiplier`, which are deterministic and have no store behind them, so a plan's
ordering can be tested without one.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime

from pydantic import Field

from ara.models.base import AraModel
from ara.models.memory import QuerySignature
from ara.models.planning import QueryProfile
from memory.episodic_models import Lesson, RankedHint
from memory.episodic_policy import RankingPolicy

__all__ = [
    "OrderedCandidates",
    "budget_multiplier",
    "cosine",
    "order_candidates",
    "rank_lessons",
    "signature_from_profile",
    "structural_similarity",
]


def signature_from_profile(profile: QueryProfile) -> QuerySignature:
    """Return the coarse signature episodic memory is keyed by (PRD §25)."""
    return QuerySignature(
        query_type=profile.query_type.value,
        entity_kinds=tuple(sorted({e.kind.value for e in profile.entities})),
        entity_count=len(profile.entities),
        complexity=profile.complexity,
        has_time_window=bool(profile.periods) or profile.timeframe_note is not None,
    )


def _closeness(a: int, b: int, span: int) -> float:
    return max(0.0, 1.0 - abs(a - b) / span)


def structural_similarity(a: QuerySignature, b: QuerySignature) -> float:
    """Return 0-1 similarity from the signature fields (exact, no embedding)."""
    kinds_a, kinds_b = set(a.entity_kinds), set(b.entity_kinds)
    union = kinds_a | kinds_b
    kinds = len(kinds_a & kinds_b) / len(union) if union else 1.0
    return (
        0.5 * (a.query_type == b.query_type)
        + 0.2 * kinds
        + 0.15 * _closeness(a.complexity, b.complexity, 4)
        + 0.1 * _closeness(a.entity_count, b.entity_count, 5)
        + 0.05 * (a.has_time_window == b.has_time_window)
    )


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Return the cosine of two vectors (0 for a zero vector or a length mismatch)."""
    if len(a) != len(b):
        return 0.0
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def rank_lessons(
    lessons: Sequence[Lesson],
    request: QuerySignature,
    request_vector: Sequence[float] | None,
    episode_info: Mapping[str, tuple[QuerySignature, Sequence[float] | None]],
    now: datetime,
    policy: RankingPolicy,
    top_k: int | None = None,
) -> list[RankedHint]:
    """Rank lessons for a request.

    A lesson's similarity is the best match among the episodes that support it: structural, blended
    with the cosine of the signature embeddings when both vectors exist.
    """
    w = policy.weights
    ranked: list[RankedHint] = []
    for lesson in lessons:
        best = 0.0
        for episode_id in lesson.episode_ids:
            info = episode_info.get(episode_id)
            if info is None:
                continue
            sig, vector = info
            sim = structural_similarity(request, sig)
            if request_vector is not None and vector is not None:
                share = policy.embedding_share
                sim = (1.0 - share) * sim + share * max(0.0, cosine(request_vector, vector))
            best = max(best, sim)
        age = max(0.0, (now - lesson.last_episode_at).total_seconds() / 86400.0)
        recency = 0.5 ** (age / policy.recency_half_life_days)
        support = min(1.0, lesson.support_count / policy.support_saturation)
        score = w["support"] * support + w["similarity"] * best + w["recency"] * recency
        ranked.append(
            RankedHint(
                hint=lesson.as_hint(),
                action=lesson.rule,
                tool=lesson.tool,
                query_type=lesson.query_type,
                score=min(1.0, score),
                similarity=min(1.0, best),
                recency_days=age,
                support_count=lesson.support_count,
            )
        )
    ranked.sort(key=lambda h: (-h.score, h.hint.hint_id))
    return ranked[: top_k or policy.top_k]


class OrderedCandidates(AraModel):
    """The outcome of applying hints to a list of candidate tools."""

    order: tuple[str, ...]
    moved_earlier: tuple[str, ...] = ()
    moved_later: tuple[str, ...] = ()
    applied_hint_ids: tuple[str, ...] = Field(default=())


def order_candidates(candidates: Sequence[str], hints: Sequence[RankedHint]) -> OrderedCandidates:
    """Order candidate tools using hints; unmentioned tools keep their relative order.

    Tools with a ``prefer_early`` hint go first, best-ranked first; tools with an ``avoid_first``
    hint go last (their fallback is asked first); everything else stays in between in its original
    order. A tool with both hints is demoted: a route that keeps failing cannot give the guidance.
    """
    preferred: dict[str, str] = {}
    avoided: dict[str, str] = {}
    for h in hints:
        if h.tool is None or h.tool not in candidates:
            continue
        if h.action == "prefer_early":
            preferred.setdefault(h.tool, h.hint.hint_id)
        elif h.action == "avoid_first":
            avoided.setdefault(h.tool, h.hint.hint_id)
    early = [t for t in preferred if t not in avoided]
    late = [t for t in candidates if t in avoided]
    middle = [t for t in candidates if t not in early and t not in avoided]
    order = (*early, *middle, *late)
    applied = tuple(dict.fromkeys([*(preferred[t] for t in early), *(avoided[t] for t in late)]))
    return OrderedCandidates(
        order=order,
        moved_earlier=tuple(t for t in early if candidates.index(t) > order.index(t)),
        moved_later=tuple(t for t in late if candidates.index(t) < order.index(t)),
        applied_hint_ids=applied,
    )


def budget_multiplier(hints: Sequence[RankedHint], multiplier: float) -> float:
    """Return the factor to apply to the call budget (``multiplier`` if a hint asks, else 1)."""
    return multiplier if any(h.action == "raise_budget" for h in hints) else 1.0
