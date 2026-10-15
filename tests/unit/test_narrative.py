"""Narrative threads: every sentence cites, single-source is labelled (P30)."""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ara.errors import LLMError
from ara.models.evidence import Evidence
from synthesis.bundle import SynthesisBundle, trace_problems
from synthesis.insight_support import cited_ids, uncited_units, units
from synthesis.narrative import ProposedSentence, uncited, verify_sentence
from tests.unit.synth_support import compose, make_composer, news, passage, statement

FORBIDDEN = ("should buy", "will rise", "price target")


def _series(*values: str, origins: tuple[str, ...] = ("sec", "fmp")) -> list[Evidence]:
    labels = ["FY2022", "FY2023", "FY2024", "FY2025"]
    out: list[Evidence] = []
    for n, (label, value) in enumerate(zip(labels, values, strict=False)):
        for k, origin in enumerate(origins):
            out.append(statement(f"S{n}{k}", "XYZ", "Revenue", label, value, origin))
    return out


def _trend(bundle: SynthesisBundle):  # type: ignore[no-untyped-def]
    return next(t for t in bundle.threads if t.theme == "Revenue trend")


# ===================================================================== a corroborated trend thread
async def test_a_trend_thread_cites_every_sentence_and_spans_two_source_types() -> None:
    evidence = _series("100000000000", "120000000000", "150000000000")
    bundle = await compose(evidence)
    thread = _trend(bundle)
    assert thread.source_types == ("regulatory_filing", "structured_data")
    assert thread.single_source is False
    assert uncited(thread.thesis) == []
    assert "Revenue rose 25.0% in FY2024 against FY2023" in thread.thesis
    assert "held by 2 independent origins (high)" in thread.thesis
    assert [n.period.fiscal_label for n in thread.nodes if n.period] == ["FY2023", "FY2024"]
    assert (
        trace_problems(
            [thread],
            [],
            {e.evidence_id for e in evidence},
            {c.calc_id for c in bundle.calculations},
        )
        == []
    )


async def test_a_thread_resting_on_one_kind_of_source_is_labelled_single_source() -> None:
    bundle = await compose(_series("100000000000", "120000000000", origins=("fmp",)))
    thread = _trend(bundle)
    assert thread.single_source is True
    assert thread.source_types == ("structured_data",)
    assert "rests on one kind of source (structured_data)" in thread.thesis
    assert uncited(thread.thesis) == []


async def test_two_mirrors_of_one_origin_are_still_one_kind_of_source() -> None:
    bundle = await compose(_series("100000000000", "120000000000", origins=("fmp", "fmp_web")))
    assert _trend(bundle).single_source is True


async def test_the_thread_confidence_is_its_weakest_record_not_an_average() -> None:
    bundle = await compose(_series("100000000000", "120000000000"))
    thread = _trend(bundle)
    ids = {i for n in thread.nodes for i in n.evidence_ids}
    assert thread.confidence == min(bundle.confidence[i] for i in ids)


# ====================================================================================== counter
async def test_a_record_the_resolution_set_aside_is_recorded_as_counter_evidence() -> None:
    evidence = _series("100000000000", "120000000000")
    evidence.append(statement("X1", "XYZ", "Revenue", "FY2023", "90000000000", "yahoo"))
    thread = _trend(await compose(evidence))
    assert "X1" in thread.counter_evidence_ids
    assert "counter-evidence" in thread.thesis


async def test_sentiment_pointing_the_other_way_is_counter_evidence_to_a_trend() -> None:
    evidence = [
        *_series("100000000000", "120000000000"),
        news("N1", "XYZ", "-0.7"),
        news("N2", "XYZ", "-0.8", 2),
    ]
    bundle = await compose(evidence)
    assert {"N1", "N2"} <= set(_trend(bundle).counter_evidence_ids)
    tone = next(t for t in bundle.threads if "news sentiment" in t.theme)
    assert tone.counter_evidence_ids == ("N1", "N2")
    assert "point in opposite directions" in tone.thesis


# ==================================================================================== risk threads
async def test_a_risk_thread_quotes_the_source_and_sits_beside_the_growth() -> None:
    evidence = [
        *_series("100000000000", "120000000000"),
        passage("K1", "XYZ", "Supply constraints could harm our results.", "news_article", 4),
    ]
    thread = next(t for t in (await compose(evidence)).threads if t.theme == "risk disclosure")
    assert thread.thesis.startswith("XYZ Revenue rose 20.0%")
    assert (
        'The news article states, on supply: "Supply constraints could harm our results."'
        in thread.thesis
    )
    assert uncited(thread.thesis) == []
    assert len(set(thread.source_types)) == 2


async def test_a_thread_never_exceeds_the_models_length_whatever_is_quoted() -> None:
    quote = "Supply constraints " + "and uncertainty " * 18 + "could harm our results."
    texts = [
        passage(f"K{i}", "XYZ", quote.replace("Supply", f"Supply{i}"), "10-K", 1) for i in range(8)
    ]
    topics = ["customer concentration", "export controls", "intense competition", "a lawsuit"]
    texts += [
        passage(f"K{i + 9}", "XYZ", f"We face {t} " + "words " * 50 + ".", "10-K", 1)
        for i, t in enumerate(topics)
    ]
    bundle = await compose([*_series("100000000000", "120000000000"), *texts])
    assert bundle.threads
    assert all(len(t.thesis) <= 2000 for t in bundle.threads)
    assert all(uncited(t.thesis) == [] for t in bundle.threads)


# ===================================================================================== the units
def test_a_citation_ends_a_unit_and_an_abbreviation_does_not_split_one() -> None:
    text = 'The 10-K says: "the U.S. Government may act. It could." [E1] Revenue rose 5%. [C1][E2]'
    assert units(text) == [
        'The 10-K says: "the U.S. Government may act. It could." [E1]',
        "Revenue rose 5%. [C1][E2]",
    ]
    assert uncited_units(text) == []


def test_text_after_the_last_citation_is_uncited() -> None:
    assert uncited_units("Revenue rose [E1] and then something unsupported.") == [
        "and then something unsupported."
    ]
    assert uncited_units("No handles at all.") == ["No handles at all."]
    assert cited_ids("a [E1][C2] b [E1]") == ("E1", "C2")


# ============================================================================ the model sentence
class _Writer:
    def __init__(self, answer: ProposedSentence | None = None, fail: bool = False) -> None:
        self.answer = answer
        self.fail = fail
        self.seen: list[tuple[str, tuple[tuple[str, tuple[str, ...]], ...]]] = []

    async def write(
        self, theme: str, facts: Sequence[tuple[str, tuple[str, ...]]]
    ) -> Sequence[ProposedSentence]:
        self.seen.append((theme, tuple(facts)))
        if self.fail:
            raise LLMError("quota", provider="fake")
        return [self.answer] if self.answer else []


async def _with_writer(writer: _Writer) -> SynthesisBundle:
    return await compose(_series("100000000000", "120000000000"), make_composer(writer=writer))


async def test_a_verified_model_sentence_is_appended_with_its_citations() -> None:
    probe = await compose(_series("100000000000", "120000000000"))
    ids = cited_ids(_trend(probe).thesis)
    writer = _Writer(
        ProposedSentence(text="Revenue grew 20.0% across independent sources.", ids=ids[:2])
    )
    thread = _trend(await _with_writer(writer))
    assert thread.thesis.endswith(
        f"Revenue grew 20.0% across independent sources. [{ids[0]}][{ids[1]}]"
    )
    assert writer.seen[0][0] == "Revenue trend"
    assert all(i for _, i in writer.seen[0][1])  # the model was shown only cited facts


@pytest.mark.parametrize(
    ("text", "ids", "why"),
    [
        ("Revenue grew 20.0%.", ("E999",), "does not hold"),
        ("Revenue grew 20.0%.", (), "cites nothing"),
        ("Revenue grew 37.0%.", ("USE",), "not in the thread"),
        ("Investors should buy this.", ("USE",), "recommendation or prediction"),
        ("Revenue will rise next year.", ("USE",), "recommendation or prediction"),
    ],
)
async def test_a_model_sentence_that_fails_verification_is_dropped_and_noted(
    text: str, ids: tuple[str, ...], why: str
) -> None:
    probe = await compose(_series("100000000000", "120000000000"))
    first = cited_ids(_trend(probe).thesis)[0]
    ids = tuple(first if i == "USE" else i for i in ids)
    bundle = await _with_writer(_Writer(ProposedSentence(text=text, ids=ids)))
    assert _trend(bundle).thesis == _trend(probe).thesis
    assert any("was refused" in n and why in n for n in bundle.notes)


async def test_a_failing_writer_leaves_the_deterministic_thread_and_says_so() -> None:
    bundle = await _with_writer(_Writer(fail=True))
    assert any("thesis summary" in n and "failed" in n for n in bundle.notes)
    assert uncited(_trend(bundle).thesis) == []


def test_verify_sentence_directly() -> None:
    grounding = "Revenue rose 25.0% in FY2025 [C1][E1]."
    ok = ProposedSentence(text="Revenue rose 25% in FY2025.", ids=("E1",))
    assert verify_sentence(ok, {"E1"}, grounding, FORBIDDEN) is None
    stray = ProposedSentence(text="Revenue rose 26% in FY2025.", ids=("E1",))
    assert "26" in (verify_sentence(stray, {"E1"}, grounding, FORBIDDEN) or "")


# ================================================================================= the property
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    st.lists(st.integers(80, 160), min_size=2, max_size=4),
    st.lists(st.sampled_from(["fmp", "yahoo", "av"]), min_size=1, max_size=2, unique=True),
    st.booleans(),
    st.lists(st.sampled_from(["-0.9", "0.9", "0.1"]), max_size=3),
)
async def test_every_thread_and_insight_is_fully_cited_and_resolves(
    values: list[int], origins: list[str], with_filing: bool, scores: list[str]
) -> None:
    """Over generated evidence: no uncited text, no handle that does not resolve, ever."""
    evidence = _series(*(str(v * 1_000_000_000) for v in values), origins=("sec", *origins))
    if with_filing:
        evidence.append(passage("K1", "XYZ", "Intense competition could harm us.", "10-K", 1))
    evidence += [news(f"N{i}", "XYZ", s, day=i + 1) for i, s in enumerate(scores)]
    bundle = await compose(evidence)
    known = {e.evidence_id for e in evidence}
    assert (
        trace_problems(
            bundle.threads, bundle.insights, known, {c.calc_id for c in bundle.calculations}
        )
        == []
    )
    for thread in bundle.threads:
        assert uncited(thread.thesis) == []
        assert thread.single_source == (len(set(thread.source_types)) < 2)


# ================================================================== untraceable output is dropped
async def test_a_thread_or_insight_that_does_not_resolve_is_dropped_and_noted() -> None:
    from ara.models.enums import InsightKind
    from ara.models.synthesis import Insight, InsightPremise, Thread, ThreadNode
    from synthesis.composer import SynthesisComposer

    evidence = _series("100000000000", "120000000000")
    bundle = await compose(evidence)
    good = _trend(bundle)
    bad_thread = Thread(
        thread_id="th_bad",
        theme="x",
        thesis="Revenue rose [E404].",
        nodes=(ThreadNode(label="n", evidence_ids=("S00",)),),
        source_types=("a", "b"),
        confidence=0.5,
    )
    bad_insight = Insight(
        insight_id="ins_bad",
        kind=InsightKind.TREND_INFLECTION,
        statement="Growth slowed [S00].",
        evidence_ids=("S00",),
        confidence=0.5,
        premises=(InsightPremise(text="p", evidence_ids=("E404",)),),
    )
    notes: list[str] = []
    kept_t, kept_i = SynthesisComposer._keep_traceable(
        [good, bad_thread], [bad_insight], evidence, bundle.calculations, notes
    )
    assert kept_t == [good]
    assert kept_i == []
    assert any("not traceable" in n for n in notes)


async def test_only_threads_and_insights_spanning_two_kinds_of_source_are_counted() -> None:
    from synthesis.bundle import cross_source_count
    from synthesis.synth_config import load_synthesis_config

    kinds = load_synthesis_config().narrative.source_types
    corroborated = await compose(_series("100000000000", "120000000000"))
    single = await compose(_series("100000000000", "120000000000", origins=("fmp",)))
    by_id = {e.evidence_id: e for e in _series("100000000000", "120000000000")}
    assert cross_source_count(corroborated.threads, (), by_id, kinds) == 1
    assert cross_source_count(single.threads, (), by_id, kinds) == 0
    assert corroborated.cross_source_instances == 1
    assert single.cross_source_instances == 0
