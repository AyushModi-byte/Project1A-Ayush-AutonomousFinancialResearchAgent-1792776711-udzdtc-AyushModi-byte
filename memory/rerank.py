"""Re-ranking: the weighted score, age decay, and an optional local cross-encoder (PRD §24, §27).

Final score = ``w_sim * similarity + w_tier * tier_weight + w_rec * recency`` with the
specification's
weights 0.5 / 0.25 / 0.25 (``config/memory.yaml``). Each term is 0-1, so the score is too, and
:class:`~ara.models.recall.ScoreParts` records the terms so a ranking can be explained.

* **similarity** - cosine of the query and the record's vector; when a cross-encoder is configured
  and
  loads, its sigmoid-scaled relevance score replaces the cosine for the candidates it rescored (a
  cross-encoder reads query and passage together, so it is the better judge of relevance; cosine
  remains the first-stage recall measure and the near-duplicate measure).
* **tier** - the source-tier weight from ``config/source_tiers.yaml`` (corrected ordering, ERROR_LOG
  E2): filings 1.0, structured APIs 0.85, management 0.70, news 0.50, social 0.20.
* **recency** - ``0.5 ** (age / half_life)``: 1 for new, 0.5 at one half-life.

The cross-encoder is *optional and lazily loaded*: constructing the adapter downloads nothing, and a
load failure degrades to the weighted-cosine ranking with the fact disclosed on the result, not to a
failed recall.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Sequence
from typing import Any, Protocol, cast

from ara.errors import AraError
from ara.models.recall import ScoreParts

__all__ = [
    "CrossEncoderReranker",
    "RerankError",
    "Reranker",
    "combine",
    "confidence_decay",
    "recency",
]


class RerankError(AraError):
    """The cross-encoder could not be loaded or run; recall falls back to weighted cosine."""


class Reranker(Protocol):
    """Scores query/passage relevance, 0-1."""

    @property
    def name(self) -> str:
        """Model identifier, reported on the recall result."""
        ...

    async def score(self, query: str, passages: Sequence[str]) -> list[float]:
        """Return one 0-1 relevance score per passage.

        Raises:
            RerankError: The model could not be loaded or run.
        """
        ...


def recency(age_days: float, half_life_days: float) -> float:
    """Return the age decay: 1.0 now, 0.5 after one half-life, never below 0."""
    if half_life_days <= 0:
        raise ValueError("half_life_days must be positive")
    return float(0.5 ** (max(0.0, age_days) / half_life_days))


def confidence_decay(confidence: float, age_days: float, half_life_days: float) -> float:
    """Return stored confidence decayed by age (PRD §24 "confidence-decayed by age")."""
    return confidence * recency(age_days, half_life_days)


def combine(
    similarity: float, tier_weight: float, recency_term: float, weights: tuple[float, float, float]
) -> tuple[float, ScoreParts]:
    """Return the weighted score (clamped to 0-1) and its terms.

    Args:
        similarity: Cosine similarity, which may be negative for an unrelated passage; a negative
            similarity contributes nothing rather than subtracting from tier and recency.
        tier_weight: Source-tier weight.
        recency_term: Age decay.
        weights: ``(similarity, tier, recency)`` weights.
    """
    w_sim, w_tier, w_rec = weights
    score = w_sim * max(0.0, similarity) + w_tier * tier_weight + w_rec * recency_term
    return max(0.0, min(1.0, score)), ScoreParts(
        similarity=similarity, tier=tier_weight, recency=recency_term, weights=weights
    )


class CrossEncoderReranker:
    """Local cross-encoder (sentence-transformers ``CrossEncoder``), loaded on first use.

    Args:
        model_name: Hugging Face model id.
        loader: Factory returning an object with ``predict(pairs) -> sequence of float``; the real
            loader is used by default. Injected in tests so they need neither torch nor network.
    """

    def __init__(self, model_name: str, *, loader: Callable[[str], Any] | None = None) -> None:
        self._name = model_name
        self._loader = loader or _default_loader
        self._model: Any = None

    @property
    def name(self) -> str:
        """Model identifier."""
        return self._name

    @property
    def is_loaded(self) -> bool:
        """True once the model has been instantiated."""
        return self._model is not None

    async def score(self, query: str, passages: Sequence[str]) -> list[float]:
        """Return sigmoid-scaled relevance per passage, off the event loop."""
        if not passages:
            return []
        return await asyncio.to_thread(self._score, query, list(passages))

    def _score(self, query: str, passages: list[str]) -> list[float]:
        if self._model is None:
            self._model = self._loader(self._name)
        try:
            raw = self._model.predict([(query, p) for p in passages])
            return [1.0 / (1.0 + math.exp(-float(x))) for x in raw]
        except Exception as exc:  # torch/transformers raise many types
            raise RerankError(
                f"cross-encoder {self._name!r} failed: {type(exc).__name__}",
                context={"model": self._name},
            ) from exc


def _default_loader(model_name: str) -> Any:
    try:
        from sentence_transformers import CrossEncoder
    except ImportError as exc:  # pragma: no cover - declared dependency
        raise RerankError("sentence-transformers is not installed") from exc
    try:
        return cast(Any, CrossEncoder(model_name))
    except Exception as exc:  # download or load failure
        raise RerankError(
            f"could not load cross-encoder {model_name!r}: {type(exc).__name__}",
            context={"model": model_name},
        ) from exc
