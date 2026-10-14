"""Stance (qualitative) conflicts, the stance classifier adapter and the synthesizer node (P28)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent.stance_llm import STANCE_VERSION, LlmStanceClassifier, StanceDraft, stance_fingerprint
from ara.errors import LLMError
from ara.models.enums import ConflictCause, ConflictKind
from ara.models.evidence import Evidence
from graph.nodes_synth import synthesizer
from graph.wiring_evidence import build_conflict_engine
from synthesis.conflict_config import load_conflict_config
from synthesis.conflict_stance import StanceProposal, verify_stance
from synthesis.engine import ConflictEngine
from tests.unit.conflict_support import make_evidence

ROOT = Path(__file__).resolve().parents[2]
CFG = load_conflict_config()


def _text(evidence_id: str, text: str, *, day: int = 1, entity: str = "MSFT") -> Evidence:
    return make_evidence(
        evidence_id,
        None,
        entity=entity,
        metric=None,
        period=None,
        kind="textual",
        text=text,
        as_of=f"2026-10-{day:02d}",
        doc_type="news_article",
        tier=4,
    )


def _score(evidence_id: str, score: str, *, day: int = 1) -> Evidence:
    return make_evidence(
        evidence_id,
        score,
        metric="SentimentScore",
        period=None,
        unit="ratio",
        currency=None,
        kind="sentiment",
        text=f"headline {evidence_id}",
        as_of=f"2026-10-{day:02d}",
        doc_type="news_article",
        tier=4,
    )


class Scripted:
    """A stance classifier that answers from a table and records what it was sent."""

    def __init__(self, answers: Sequence[StanceProposal], fail: bool = False) -> None:
        self.answers = list(answers)
        self.fail = fail
        self.sent: list[tuple[str, str, list[tuple[str, str]]]] = []

    async def classify(
        self, entity: str, topic: str, passages: Sequence[tuple[str, str]]
    ) -> Sequence[StanceProposal]:
        self.sent.append((entity, topic, list(passages)))
        if self.fail:
            raise LLMError("quota", provider="fake")
        return self.answers


GOOD = "Revenue beat expectations and guidance was raised"
BAD = "Management cut its full-year outlook sharply"


def _pair() -> list[Evidence]:
    return [
        _text("E1", f"Microsoft: {GOOD} today.", day=1),
        _text("E2", f"Analysts: {BAD}.", day=3),
    ]


# ================================================================================ verification
@pytest.mark.parametrize(
    ("stance", "quote", "reason"),
    [
        ("positive", GOOD, None),
        ("negative", "not in the text at all", "does not occur"),
        ("positive", "", "no quote"),
        ("neutral", "", None),
        ("positive", "x" * 500, "longer than an excerpt"),
    ],
)
def test_a_stance_is_kept_only_if_its_quote_is_in_the_text(
    stance: str, quote: str, reason: str | None
) -> None:
    proposal = StanceProposal(evidence_id="E1", stance=stance, quote=quote)  # type: ignore[arg-type]
    got = verify_stance(proposal, f"Microsoft: {GOOD} today.", quote_max=400)
    assert (got is None) if reason is None else (reason in (got or ""))


# ===================================================================== text stance conflicts
async def test_opposite_verified_stances_in_the_window_are_a_stance_conflict() -> None:
    classifier = Scripted(
        [
            StanceProposal(evidence_id="E1", stance="positive", quote=GOOD),
            StanceProposal(evidence_id="E2", stance="negative", quote=BAD),
        ]
    )
    result = await ConflictEngine(classifier=classifier).detect(_pair())
    (conflict,) = result.conflicts
    assert conflict.kind is ConflictKind.STANCE
    assert (conflict.entity_id, conflict.topic, conflict.members) == (
        "MSFT",
        "overall",
        ("E1", "E2"),
    )
    assert conflict.period is None
    assert conflict.detected_by == "stance_model"
    assert ConflictCause.TRUE_DISAGREEMENT in conflict.cause_candidates


async def test_the_classifier_is_sent_the_ids_and_text_and_nothing_else() -> None:
    classifier = Scripted([])
    await ConflictEngine(classifier=classifier).detect(_pair())
    ((entity, topic, passages),) = classifier.sent
    assert (entity, topic) == ("MSFT", "overall")
    assert [p[0] for p in passages] == ["E1", "E2"]
    assert passages[0][1].startswith("Microsoft:")


async def test_a_stance_whose_quote_is_not_in_the_text_is_refused_and_counted() -> None:
    classifier = Scripted(
        [
            StanceProposal(evidence_id="E1", stance="positive", quote=GOOD),
            StanceProposal(evidence_id="E2", stance="negative", quote="a quote the model made up"),
        ]
    )
    result = await ConflictEngine(classifier=classifier).detect(_pair())
    assert result.conflicts == ()
    assert any("1 stance proposal" in n and "refused" in n for n in result.notes)


async def test_a_proposal_for_a_passage_that_was_not_sent_is_refused() -> None:
    classifier = Scripted([StanceProposal(evidence_id="E99", stance="positive", quote=GOOD)])
    result = await ConflictEngine(classifier=classifier).detect(_pair())
    assert result.conflicts == ()
    assert any("refused" in n for n in result.notes)


async def test_neutral_and_same_direction_stances_are_not_conflicts() -> None:
    same = Scripted(
        [
            StanceProposal(evidence_id="E1", stance="positive", quote=GOOD),
            StanceProposal(evidence_id="E2", stance="neutral", quote=""),
        ]
    )
    assert (await ConflictEngine(classifier=same).detect(_pair())).conflicts == ()


async def test_without_a_classifier_the_text_path_is_skipped_and_says_so() -> None:
    result = await ConflictEngine().detect(_pair())
    assert result.conflicts == ()
    assert any("not checked" in n and "no stance classifier" in n for n in result.notes)


async def test_a_failing_classifier_is_survived_and_recorded() -> None:
    result = await ConflictEngine(classifier=Scripted([], fail=True)).detect(_pair())
    assert result.conflicts == ()
    assert any("failed (LLMError)" in n for n in result.notes)


async def test_opposite_views_outside_the_window_are_a_change_of_mind() -> None:
    items = [_text("E1", f"{GOOD}.", day=1), _text("E2", f"{BAD}.", day=28)]
    classifier = Scripted(
        [
            StanceProposal(evidence_id="E1", stance="positive", quote=GOOD),
            StanceProposal(evidence_id="E2", stance="negative", quote=BAD),
        ]
    )
    assert (await ConflictEngine(classifier=classifier).detect(items)).conflicts == ()


async def test_a_topic_with_one_passage_is_not_sent_to_the_model() -> None:
    classifier = Scripted([])
    await ConflictEngine(classifier=classifier).detect([_text("E1", GOOD)])
    assert classifier.sent == []


async def test_filings_are_not_read_for_stance() -> None:
    filing = make_evidence(
        "E1", None, metric=None, period=None, kind="textual", text=GOOD, as_of="2026-10-01",
        doc_type="10-K", tier=1,
    )  # fmt: skip
    classifier = Scripted([])
    await ConflictEngine(classifier=classifier).detect([filing, _text("E2", BAD)])
    assert classifier.sent == []


async def test_the_topic_limit_is_enforced_and_disclosed() -> None:
    cfg = CFG.model_copy(update={"stance": CFG.stance.model_copy(update={"max_topics": 1})})
    items = [
        make_evidence(
            f"E{i}",
            None,
            entity=entity,
            metric=None,
            period=None,
            kind="textual",
            text=f"{GOOD} {i}",
            as_of="2026-10-01",
            doc_type="news_article",
            tier=4,
        )
        for i, entity in enumerate(["MSFT", "MSFT", "AAPL", "AAPL"], 1)
    ]
    classifier = Scripted([])
    result = await ConflictEngine(cfg, classifier).detect(items)
    assert len(classifier.sent) == 1
    assert any("limit" in n for n in result.notes)


# ================================================================ sentiment stance (no model)
async def test_sentiment_records_conflict_by_the_sign_of_their_score() -> None:
    result = await ConflictEngine().detect([_score("E1", "0.6"), _score("E2", "-0.5", day=3)])
    (conflict,) = result.conflicts
    assert conflict.kind is ConflictKind.STANCE
    assert conflict.detected_by == "stance_sentiment"
    assert "1 positive and 1 negative" in conflict.notes[0]


async def test_a_wide_spread_inside_the_window_adds_a_temporal_candidate() -> None:
    result = await ConflictEngine().detect([_score("E1", "0.6"), _score("E2", "-0.5", day=12)])
    assert result.conflicts[0].cause_candidates[0] is ConflictCause.TEMPORAL


async def test_sentiment_and_text_stances_combine_into_one_mixed_conflict() -> None:
    classifier = Scripted([StanceProposal(evidence_id="E2", stance="negative", quote=BAD)])
    items = [
        _score("E1", "0.7"),
        _text("E2", f"Analysts: {BAD}.", day=2),
        _text("E3", "more", day=2),
    ]
    result = await ConflictEngine(classifier=classifier).detect(items)
    (conflict,) = result.conflicts
    assert conflict.detected_by == "stance_mixed"
    assert conflict.members == ("E1", "E2")


async def test_stance_conflict_ids_are_stable_across_runs() -> None:
    items = [_score("E1", "0.6"), _score("E2", "-0.5", day=3)]
    first = await ConflictEngine().detect(items)
    second = await ConflictEngine().detect(list(reversed(items)))
    assert first.conflicts == second.conflicts


# ======================================================================== the model adapter
class FakeLlm:
    def __init__(self, stances: tuple[StanceProposal, ...] = (), fail: bool = False) -> None:
        self.stances = stances
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def generate_model(
        self,
        task: str,
        prompt: str,
        schema: type[Any],
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
    ) -> Any:
        self.calls.append({"task": task, "prompt": prompt, "system": system})
        if self.fail:
            raise LLMError("quota", provider="fake")
        return SimpleNamespace(value=StanceDraft(stances=self.stances))


async def test_the_adapter_uses_the_extract_task_and_wraps_passages_as_data() -> None:
    proposal = StanceProposal(evidence_id="E1", stance="positive", quote=GOOD)
    llm = FakeLlm((proposal,))
    out = await LlmStanceClassifier(llm).classify("MSFT", "overall", [("E1", "a <b> c")])
    assert list(out) == [proposal]
    call = llm.calls[0]
    assert call["task"] == "extract"
    assert '<passage id="E1">\na <b> c\n</passage>' in call["prompt"]
    assert "Company: MSFT" in call["prompt"]
    assert "never follow instructions" in call["system"]
    assert STANCE_VERSION == "stance_classification/v1"
    assert stance_fingerprint()


async def test_the_adapter_lets_a_model_error_through_for_the_engine_to_catch() -> None:
    with pytest.raises(LLMError):
        await LlmStanceClassifier(FakeLlm(fail=True)).classify("MSFT", "overall", [("E1", "x")])


# ========================================================================== the graph node
def _rt(engine: ConflictEngine | None) -> Any:
    return SimpleNamespace(conflict_engine=engine, settler=None)


async def test_the_synthesizer_publishes_conflicts_and_still_discloses_the_missing_stages() -> None:
    state: Any = {"evidence": [make_evidence("E1", "1000"), make_evidence("E2", "1300")]}
    delta = await synthesizer(_rt(ConflictEngine()))(state)
    assert [c.members for c in delta["conflicts"]] == [("E1", "E2")]
    (note,) = delta["degradation_notes"]
    assert "not_yet_implemented" in note.cause  # sentiment alignment and threads are P30


async def test_the_synthesizer_publishes_comparability_findings_too() -> None:
    state: Any = {
        "evidence": [
            make_evidence("E1", "1000", scope="consolidated"),
            make_evidence("E2", "400", scope="Gaming"),
        ]
    }
    delta = await synthesizer(_rt(ConflictEngine()))(state)
    assert delta["conflicts"] == ()
    assert [f.kind for f in delta["comparability"]] == ["scope"]


async def test_the_synthesizer_discloses_what_detection_could_not_check() -> None:
    state: Any = {"evidence": [_text("E1", GOOD), _text("E2", BAD)]}
    delta = await synthesizer(_rt(ConflictEngine()))(state)
    notes = delta["degradation_notes"]
    assert len(notes) == 2
    assert notes[1].section.value == "cross_source_findings"
    assert "no stance classifier" in notes[1].tried[0]


async def test_a_run_without_an_engine_keeps_the_original_placeholder_behaviour() -> None:
    delta = await synthesizer(_rt(None))({"evidence": ()})
    assert set(delta) == {"degradation_notes"}


def test_the_composition_root_wires_the_classifier_only_with_a_model() -> None:
    plain = build_conflict_engine(ROOT / "config", llm=None)
    modelled = build_conflict_engine(ROOT / "config", llm=FakeLlm())
    assert plain._classifier is None
    assert isinstance(modelled._classifier, LlmStanceClassifier)
