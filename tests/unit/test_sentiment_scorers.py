"""Local sentiment models: golden finance phrases, FinBERT mechanics, and the fallback policy (P11).

FinBERT itself is **not** loaded here (440 MB of weights, seconds of ``torch`` import): the tests
inject a pipeline *factory* that returns FinBERT-shaped output, so what is tested is this code's
use of it - lazy loading, probability maths, label choice, failure classification. That the real
weights score the same phrases sensibly is proved by ``tests/component/test_sentiment_live.py``
(``ARA_LIVE=1``).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from ara.errors import ConfigError, ToolUnavailableError
from tools.sentiment_scorers import (
    FinBertScorer,
    Score,
    SentimentScorer,
    VaderScorer,
    label_for,
    load_finance_lexicon,
    score_with_fallback,
)

# (headline, expected label, exact VADER+lexicon compound). The first four are the phrases stock
# VADER got wrong (config/sentiment_lexicon.yaml header): 0.00, +0.25, 0.00 and 0.00.
GOLDEN = [
    ("Apple beats earnings estimates and raises full-year guidance", "positive", 0.6124),
    ("Tesla misses delivery targets as profit plunges", "negative", -0.5574),
    ("Analyst downgrades stock to sell", "negative", -0.4939),
    ("Firm announces layoffs of 5,000 workers", "negative", -0.4588),
    ("Microsoft shares surge after record cloud revenue", "positive", 0.5574),
    ("Shares rally as profit tops forecasts", "positive", 0.7845),
    ("Company cuts guidance amid weak demand", "negative", -0.6808),
    ("Regulators open probe into bank over lending", "negative", -0.4215),
    ("Tesla recalls 100,000 vehicles over seat belt defect", "negative", -0.5994),
    ("Dividend raised, buyback approved", "positive", 0.7351),
    ("The company will hold its annual meeting on Tuesday", "neutral", 0.0),
]


@pytest.fixture(scope="module")
def vader() -> VaderScorer:
    return VaderScorer()


# ===================================================================================== VADER
@pytest.mark.parametrize(("text", "label", "compound"), GOLDEN)
async def test_vader_scores_finance_headlines_deterministically(
    vader: VaderScorer, text: str, label: str, compound: float
) -> None:
    [first] = await vader.score([text])
    [again] = await vader.score([text])
    assert first == again
    assert first.label == label
    assert first.score == pytest.approx(compound, abs=1e-4)


async def test_the_finance_lexicon_is_what_fixes_the_stock_misreadings() -> None:
    stock = VaderScorer(lexicon={"zzz-unused": 1.0})
    tuned = VaderScorer()
    beat = "Apple beats earnings estimates and raises full-year guidance"
    miss = "Tesla misses delivery targets as profit plunges"
    assert (await stock.score([beat]))[0].label == "neutral"
    assert (await stock.score([miss]))[0].label == "positive"  # the wrong way round
    assert (await tuned.score([beat]))[0].label == "positive"
    assert (await tuned.score([miss]))[0].label == "negative"


async def test_a_known_limit_multiword_phrases_are_not_understood(vader: VaderScorer) -> None:
    """'fall short of estimates' is negative to a reader; a token lexicon cannot see it (TD-055)."""
    [score] = await vader.score(["Earnings fall short of estimates"])
    assert score.label == "neutral"


async def test_an_empty_batch_scores_to_an_empty_list(vader: VaderScorer) -> None:
    assert await vader.score([]) == []


@pytest.mark.parametrize(
    ("value", "label"),
    [
        (0.0, "neutral"),
        (0.05, "neutral"),
        (-0.05, "neutral"),
        (0.0501, "positive"),
        (-0.0501, "negative"),
        (1.0, "positive"),
    ],
)
def test_the_neutral_band_is_inclusive_at_five_hundredths(value: float, label: str) -> None:
    assert label_for(value) == label


# ================================================================================ the lexicon
def test_the_shipped_lexicon_is_valid_and_covers_the_documented_failures() -> None:
    lexicon = load_finance_lexicon()
    assert {"beats", "misses", "downgrades", "layoffs"} <= lexicon.keys()
    assert all(-4.0 <= v <= 4.0 for v in lexicon.values())
    assert lexicon["beats"] > 0 > lexicon["misses"]


@pytest.mark.parametrize(
    "body",
    [
        "version: 1\nentries: {Beats: 1.0}\n",  # upper-case key
        "version: 1\nentries: {beats: 9.0}\n",  # outside VADER's scale
        "version: 1\nentries: {}\n",  # empty
        "entries: not-a-mapping\n",
        ": : :",  # not YAML
    ],
)
def test_a_bad_lexicon_is_a_config_error(tmp_path: Path, body: str) -> None:
    path = tmp_path / "lex.yaml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_finance_lexicon(path)


def test_a_missing_lexicon_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_finance_lexicon(tmp_path / "nope.yaml")


# =================================================================================== FinBERT
def probabilities(positive: float, negative: float, neutral: float) -> list[dict[str, Any]]:
    """One text's output in the shape of ``pipeline(..., top_k=None)``, unordered on purpose."""
    return [
        {"label": "neutral", "score": neutral},
        {"label": "positive", "score": positive},
        {"label": "negative", "score": negative},
    ]


class FakePipeline:
    """Answers per text from a table; records each call so batching is observable."""

    def __init__(self, table: dict[str, list[dict[str, Any]]]) -> None:
        self.table = table
        self.calls: list[list[str]] = []

    def __call__(self, texts: list[str]) -> list[list[dict[str, Any]]]:
        self.calls.append(list(texts))
        return [self.table[t] for t in texts]


async def test_finbert_score_is_p_positive_minus_p_negative() -> None:
    fake = FakePipeline(
        {
            "up": probabilities(0.8162, 0.0863, 0.0976),
            "down": probabilities(0.0139, 0.9661, 0.0200),
            "flat": probabilities(0.0208, 0.0384, 0.9409),
        }
    )
    scorer = FinBertScorer(factory=lambda _model: fake)
    up, down, flat = await scorer.score(["up", "down", "flat"])
    assert up.label == "positive"
    assert up.score == pytest.approx(0.7299)
    assert down.label == "negative"
    assert down.score == pytest.approx(-0.9522)
    assert flat.label == "neutral"
    assert flat.score == pytest.approx(-0.0176)


async def test_the_label_is_the_likeliest_class_even_when_the_signed_score_is_small() -> None:
    """P(pos)=.34 P(neg)=.33 P(neu)=.33: the score is ~0 but the model's pick is positive."""
    scorer = FinBertScorer(factory=lambda _m: FakePipeline({"t": probabilities(0.34, 0.33, 0.33)}))
    [score] = await scorer.score(["t"])
    assert score.label == "positive"
    assert score.score == pytest.approx(0.01)


async def test_the_model_is_loaded_lazily_once_and_only_when_first_used() -> None:
    built: list[str] = []
    fake = FakePipeline({"a": probabilities(0.5, 0.2, 0.3)})

    def factory(model_id: str) -> FakePipeline:
        built.append(model_id)
        return fake

    scorer = FinBertScorer("some/model", factory=factory)
    assert built == []
    assert not scorer.loaded
    await scorer.score([])  # an empty batch must not load 440 MB
    assert built == []
    await scorer.score(["a"])
    await scorer.score(["a"])
    assert built == ["some/model"]
    assert scorer.loaded


async def test_texts_are_scored_in_batches_of_eight_in_order() -> None:
    texts = [f"t{i}" for i in range(19)]
    fake = FakePipeline({t: probabilities(0.9, 0.05, 0.05) for t in texts})
    result = await FinBertScorer(factory=lambda _m: fake).score(texts)
    assert [len(c) for c in fake.calls] == [8, 8, 3]
    assert [t for call in fake.calls for t in call] == texts
    assert len(result) == 19


@pytest.mark.parametrize(
    "failure", [ImportError("no torch"), OSError("no weights"), RuntimeError("oom")]
)
async def test_a_load_failure_is_tool_unavailable_not_a_crash(failure: Exception) -> None:
    def factory(_model: str) -> FakePipeline:
        raise failure

    with pytest.raises(ToolUnavailableError, match="could not load"):
        await FinBertScorer(factory=factory).score(["x"])


async def test_a_run_failure_is_tool_unavailable() -> None:
    def broken(_texts: list[str]) -> list[list[dict[str, Any]]]:
        raise RuntimeError("CUDA out of memory")

    with pytest.raises(ToolUnavailableError, match="could not run"):
        await FinBertScorer(factory=lambda _m: broken).score(["x"])


async def test_a_bug_is_not_swallowed_as_unavailability() -> None:
    def factory(_model: str) -> FakePipeline:
        raise KeyError("a programming error")

    with pytest.raises(KeyError):
        await FinBertScorer(factory=factory).score(["x"])


async def test_unexpected_labels_are_rejected_rather_than_misread() -> None:
    fake = FakePipeline(
        {"t": [{"label": "LABEL_0", "score": 0.9}, {"label": "LABEL_1", "score": 0.1}]}
    )
    with pytest.raises(ToolUnavailableError, match="expected positive/negative/neutral"):
        await FinBertScorer(factory=lambda _m: fake).score(["t"])


async def test_label_case_does_not_matter() -> None:
    row = [
        {"label": "Positive", "score": 0.7},
        {"label": "NEGATIVE", "score": 0.2},
        {"label": "Neutral", "score": 0.1},
    ]
    [score] = await FinBertScorer(factory=lambda _m: FakePipeline({"t": row})).score(["t"])
    assert score.label == "positive"
    assert score.score == pytest.approx(0.5)


# ============================================================================ the policy
class Stub:
    def __init__(self, name: str, *, fail: bool = False) -> None:
        self.name = name
        self.fail = fail
        self.calls = 0

    async def score(self, texts: Sequence[str]) -> list[Score]:
        self.calls += 1
        if self.fail:
            raise ToolUnavailableError(f"{self.name} down", tool="news_sentiment")
        return [Score("positive", 0.5) for _ in texts]


async def test_the_preferred_model_is_used_when_it_works() -> None:
    preferred, floor = Stub("finbert"), Stub("vader")
    outcome = await score_with_fallback(["a", "b"], preferred, floor)
    assert (outcome.model, outcome.fell_back, outcome.reason) == ("finbert", False, None)
    assert floor.calls == 0


async def test_a_failing_preferred_model_rescores_the_whole_batch_with_the_fallback() -> None:
    preferred, floor = Stub("finbert", fail=True), Stub("vader")
    outcome = await score_with_fallback(["a", "b", "c"], preferred, floor)
    assert outcome.model == "vader"
    assert outcome.fell_back
    assert outcome.reason == "finbert down"
    assert len(outcome.scores) == 3
    assert floor.calls == 1


async def test_when_both_fail_the_fallbacks_error_surfaces() -> None:
    with pytest.raises(ToolUnavailableError, match="vader down"):
        await score_with_fallback(["a"], Stub("finbert", fail=True), Stub("vader", fail=True))


async def test_using_the_same_scorer_for_both_is_not_a_fallback() -> None:
    only = Stub("vader")
    outcome = await score_with_fallback(["a"], only, only)
    assert not outcome.fell_back
    assert only.calls == 1


def test_the_scorers_satisfy_the_protocol() -> None:
    scorers: list[SentimentScorer] = [
        VaderScorer(),
        FinBertScorer(factory=lambda _m: FakePipeline({})),
    ]
    assert [s.name for s in scorers] == ["vader+fin-lexicon", "finbert"]
