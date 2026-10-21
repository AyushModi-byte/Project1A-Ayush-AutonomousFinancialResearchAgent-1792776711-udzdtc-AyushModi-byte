"""Local sentiment models for ``news_sentiment`` (T05): FinBERT, with VADER as the floor.

Both are local and free - no provider quota - and both return a :class:`Score` on one scale,
``[-1, 1]``:

* :class:`VaderScorer` - VADER's *compound* score, with a small finance lexicon laid over it
  (``config/sentiment_lexicon.yaml``; stock VADER scores "beats" as 0 and "misses" as positive).
  Label by VADER's documented +/-0.05 band. Pure Python, instant, always available.
* :class:`FinBertScorer` - ``ProsusAI/finbert``, a BERT fine-tuned on financial text. Score is
  ``P(positive) - P(negative)``; label is the model's most probable class. **Lazy**: nothing is
  imported or downloaded until the first call, because ``torch`` costs seconds and the weights
  ~440 MB; the load runs in a worker thread so the event loop is not blocked.

:func:`score_with_fallback` is the policy: try the preferred scorer for the *whole batch*, and if it
cannot load or run, rescore the whole batch with the fallback and say so. It is whole-batch on
purpose - VADER and FinBERT scores are not the same quantity, so one call must not mix them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol, cast

import yaml
from pydantic import Field, ValidationError

from ara.config import project_root
from ara.errors import ConfigError, ToolUnavailableError
from ara.models.base import AraModel
from tools.sentiment_models import NEUTRAL_BAND, SentimentLabel

__all__ = [
    "FINBERT_MODEL",
    "FinBertScorer",
    "Score",
    "ScorerOutcome",
    "SentimentScorer",
    "VaderScorer",
    "load_finance_lexicon",
    "score_with_fallback",
]

TOOL_NAME: Final[str] = "news_sentiment"
FINBERT_MODEL: Final[str] = "ProsusAI/finbert"
_MAX_TOKENS: Final[int] = 512
_BATCH: Final[int] = 8
#: What loading or running a local model can raise: missing package, missing or corrupt weights,
#: no network to fetch them, out of memory. Anything else is a bug and is allowed to surface.
_MODEL_FAILURES: Final[tuple[type[Exception], ...]] = (
    ImportError,
    OSError,
    RuntimeError,
    ValueError,
    MemoryError,
)


@dataclass(frozen=True, slots=True)
class Score:
    """One text's sentiment."""

    label: SentimentLabel
    score: float


class SentimentScorer(Protocol):
    """Anything that scores texts on the ``[-1, 1]`` scale."""

    name: str

    async def score(self, texts: Sequence[str]) -> list[Score]:
        """Score each text; raise :class:`~ara.errors.ToolUnavailableError` if it cannot run."""
        ...


def label_for(score: float) -> SentimentLabel:
    """Label a signed score by the neutral band, inclusive of its edges.

    Rounded to 9 places first: a mean such as ``(-0.8 - 0.2 + 0.2 + 0.6) / 4`` is
    ``-0.05000000000000001`` in binary floating point and must still sit on the band's edge.
    """
    score = round(score, 9)
    if score > NEUTRAL_BAND:
        return "positive"
    if score < -NEUTRAL_BAND:
        return "negative"
    return "neutral"


# ===================================================================================== VADER
class _Lexicon(AraModel):
    version: int
    entries: dict[str, float] = Field(min_length=1)


def load_finance_lexicon(path: Path | None = None) -> dict[str, float]:
    """Load the finance additions to VADER's lexicon.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable, or a valence is outside VADER's
            -4..+4 scale.
    """
    target = path or project_root() / "config" / "sentiment_lexicon.yaml"
    try:
        document = yaml.safe_load(target.read_text(encoding="utf-8"))
        lexicon = _Lexicon.model_validate(document)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(
            f"cannot read the sentiment lexicon at {target}: {exc}", context={"path": str(target)}
        ) from exc
    bad = {w: v for w, v in lexicon.entries.items() if not -4.0 <= v <= 4.0 or w != w.lower()}
    if bad:
        raise ConfigError(
            f"sentiment lexicon entries must be lower-case with a valence in [-4, 4]: {bad}",
            context={"path": str(target)},
        )
    return lexicon.entries


class VaderScorer:
    """VADER plus a finance lexicon (see the module docstring).

    Args:
        lexicon: Extra ``word -> valence`` entries; ``None`` loads the YAML in ``config/``.
    """

    name = "vader+fin-lexicon"

    def __init__(self, lexicon: dict[str, float] | None = None) -> None:
        # Imported here: the package is a dependency, but this keeps import of the tool cheap.
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

        self._analyzer = SentimentIntensityAnalyzer()
        self._analyzer.lexicon.update(lexicon if lexicon is not None else load_finance_lexicon())

    async def score(self, texts: Sequence[str]) -> list[Score]:
        """Score each text with VADER's compound score."""
        results: list[Score] = []
        for text in texts:
            compound = float(self._analyzer.polarity_scores(text)["compound"])
            results.append(Score(label_for(compound), compound))
        return results


# ================================================================================== FinBERT
Pipeline = Callable[[list[str]], list[list[dict[str, Any]]]]
PipelineFactory = Callable[[str], Pipeline]


def _default_pipeline(model_id: str) -> Pipeline:
    """Build the transformers pipeline. Imports ``torch`` and may download the weights."""
    from transformers import pipeline

    return cast(
        "Pipeline",
        pipeline(
            "text-classification",
            model=model_id,
            top_k=None,
            truncation=True,
            max_length=_MAX_TOKENS,
        ),
    )


class FinBertScorer:
    """FinBERT, loaded on first use.

    Args:
        model_id: A Hugging Face model id with positive/negative/neutral labels.
        factory: Builds the pipeline from the model id. Injected by tests so no weights load.
    """

    name = "finbert"

    def __init__(
        self, model_id: str = FINBERT_MODEL, *, factory: PipelineFactory | None = None
    ) -> None:
        self._model_id = model_id
        self._factory = factory or _default_pipeline
        self._pipeline: Pipeline | None = None
        self._loading: asyncio.Future[Pipeline] | None = None
        self._lock = asyncio.Lock()

    @property
    def loaded(self) -> bool:
        """Return True once the model has been loaded."""
        return self._pipeline is not None

    async def score(self, texts: Sequence[str]) -> list[Score]:
        """Score each text; ``score = P(positive) - P(negative)``.

        Raises:
            ara.errors.ToolUnavailableError: The model could not be loaded or run.
        """
        if not texts:
            return []
        classify = await self._ensure_loaded()
        try:
            rows = await asyncio.to_thread(self._run, classify, list(texts))
        except _MODEL_FAILURES as exc:
            raise _unavailable(self._model_id, "run", exc) from exc
        return [_from_probabilities(row) for row in rows]

    async def _ensure_loaded(self) -> Pipeline:
        # The load runs in a thread that a timeout cannot stop. It is kept as a task (shielded from
        # the caller's cancellation) so a retry waits for the same load instead of starting another.
        async with self._lock:
            if self._pipeline is not None:
                return self._pipeline
            if self._loading is None:
                self._loading = asyncio.ensure_future(
                    asyncio.to_thread(self._factory, self._model_id)
                )
            loading = self._loading
        try:
            pipeline = await asyncio.shield(loading)
        except _MODEL_FAILURES as exc:
            self._loading = None
            raise _unavailable(self._model_id, "load", exc) from exc
        self._pipeline = pipeline
        return pipeline

    @staticmethod
    def _run(classify: Pipeline, texts: list[str]) -> list[list[dict[str, Any]]]:
        rows: list[list[dict[str, Any]]] = []
        for start in range(0, len(texts), _BATCH):
            rows.extend(classify(texts[start : start + _BATCH]))
        return rows


def _unavailable(model_id: str, stage: str, exc: Exception) -> ToolUnavailableError:
    return ToolUnavailableError(
        f"{model_id} could not {stage}: {type(exc).__name__}: {str(exc)[:200]}",
        tool=TOOL_NAME,
        context={"model": model_id, "stage": stage},
    )


def _from_probabilities(row: list[dict[str, Any]]) -> Score:
    """Turn one text's ``[{label, score}, ...]`` into a signed score and the likeliest label."""
    probabilities = {str(item["label"]).lower(): float(item["score"]) for item in row}
    if not {"positive", "negative", "neutral"} <= probabilities.keys():
        raise ToolUnavailableError(
            f"the sentiment model returned labels {sorted(probabilities)}; expected "
            "positive/negative/neutral",
            tool=TOOL_NAME,
        )
    signed = probabilities["positive"] - probabilities["negative"]
    best = max(("positive", "negative", "neutral"), key=lambda k: probabilities[k])
    label: SentimentLabel = best  # type: ignore[assignment]
    return Score(label, max(-1.0, min(1.0, signed)))


# ================================================================================ the policy
@dataclass(frozen=True, slots=True)
class ScorerOutcome:
    """One batch's scores, the model that produced them, and why it was not the first choice."""

    scores: list[Score]
    model: str
    fell_back: bool
    reason: str | None = None


async def score_with_fallback(
    texts: Sequence[str], preferred: SentimentScorer, fallback: SentimentScorer
) -> ScorerOutcome:
    """Score ``texts`` with ``preferred``; on its failure score *all* of them with ``fallback``.

    Raises:
        ara.errors.ToolUnavailableError: Propagated from ``fallback`` if it also cannot run.
    """
    if preferred.name == fallback.name:
        return ScorerOutcome(await fallback.score(texts), fallback.name, False)
    try:
        return ScorerOutcome(await preferred.score(texts), preferred.name, False)
    except ToolUnavailableError as exc:
        scores = await fallback.score(texts)
        return ScorerOutcome(scores, fallback.name, True, exc.message)
