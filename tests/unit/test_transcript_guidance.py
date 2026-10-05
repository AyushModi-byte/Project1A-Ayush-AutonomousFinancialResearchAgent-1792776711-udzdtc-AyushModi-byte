"""Guidance extraction: rules on the golden transcripts, and the LLM's claims verified (P10 req. 2).

The rules are tuned against two real calls read in memory on 2026-10-05 (Microsoft's investor page:
25 statements, its whole first-quarter and full-year outlook; a public transcript of Apple's call:
12, its September-quarter guide) - those are not stored; the assertions here are on the synthetic
fixtures and on short invented sentences, one per rule. The LLM is a **scripted double**: what is
under test is that nothing it says is accepted unless it verifies against the transcript.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent.llm.base import ModelResult
from ara.errors import LLMError
from ara.schema import strict_json_schema
from tools.transcript_guidance import (
    GuidanceProposal,
    LlmGuidanceProposer,
    WireItem,
    WireList,
    extract_guidance,
    extract_guidance_document,
    management_text,
    verify_proposals,
)
from tools.transcript_parse import ParsedTranscript, parse_transcript

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "earnings_transcript"


def load(name: str) -> ParsedTranscript:
    return parse_transcript((FIXTURES / f"{name}.txt").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def inline() -> ParsedTranscript:
    return load("inline_layout")


@pytest.fixture(scope="module")
def standalone() -> ParsedTranscript:
    return load("standalone_layout")


def call(*management_lines: str) -> ParsedTranscript:
    """A tiny transcript whose one management speaker says ``management_lines``."""
    body = "\n".join(management_lines)
    return parse_transcript(
        f"Operator: Good day.\nPriya Raman: {body}\nMarcus Ellery: Thank you all.\n"
        "Priya Raman: Goodbye.\nOperator: That concludes the call."
    )


def sentences_found(*lines: str) -> list[str]:
    return [g.text for g in extract_guidance(call(*lines))]


# =========================================================================== the rules
def test_inline_guidance_is_the_outlook_management_gave(inline: ParsedTranscript) -> None:
    found = extract_guidance(inline)
    quantitative = [g for g in found if g.quantitative]
    assert [(g.metric_hint, g.numbers) for g in quantitative] == [
        ("revenue", ("$425 million", "$445 million")),
        ("gross margin", ("52.5%",)),
        ("operating margin", ("18%",)),
        ("capital expenditures", ("$60 million",)),
    ]
    assert quantitative[0].period_hint == "third quarter"
    assert quantitative[2].period_hint == "full-year fiscal 2027"
    assert {g.speaker for g in found} == {"Priya Raman"}
    assert [g.statement_id for g in found] == [f"g-{i:03d}" for i in range(1, len(found) + 1)]


def test_standalone_guidance_includes_tax_rate_and_capex_said_in_the_answers(
    standalone: ParsedTranscript,
) -> None:
    metrics = [(g.metric_hint, g.numbers) for g in extract_guidance(standalone) if g.quantitative]
    assert ("tax rate", ("21%",)) in metrics
    assert ("capital expenditures", ("$60 million",)) in metrics  # said in the Q&A
    assert ("revenue", ("$425 million", "$445 million")) in metrics


def test_every_statement_is_the_sentence_verbatim_at_its_span(
    inline: ParsedTranscript, standalone: ParsedTranscript
) -> None:
    for parsed in (inline, standalone):
        for g in extract_guidance(parsed):
            assert parsed.text[g.char_span[0] : g.char_span[1]] == g.text
            turn = next(
                t for t in parsed.turns if t.char_span[0] <= g.char_span[0] < t.char_span[1]
            )
            assert turn.role == "management"
            assert turn.speaker == g.speaker
            assert all(n in g.text for n in g.numbers)


def test_the_safe_harbour_and_we_do_not_provide_guidance_are_not_guidance(
    inline: ParsedTranscript, standalone: ParsedTranscript
) -> None:
    for parsed in (inline, standalone):
        for g in extract_guidance(parsed):
            assert "forward-looking" not in g.text
            assert "do not provide guidance" not in g.text
    assert not any("foreign exchange" in g.text for g in extract_guidance(inline))


def test_an_analysts_question_about_guidance_is_not_guidance(inline: ParsedTranscript) -> None:
    for g in extract_guidance(inline):
        assert "how much of the third quarter guide" not in g.text
        assert g.speaker != "Elena Voss"


def test_a_qualitative_statement_with_a_period_is_guidance_without_a_number() -> None:
    (g,) = extract_guidance(call("We expect demand to remain strong through the second half."))
    assert (g.quantitative, g.numbers, g.period_hint) == (False, (), "second half")


@pytest.mark.parametrize(
    "sentence",
    [
        "We expect revenue between $425 million and $445 million for the third quarter.",
        "We anticipate capital expenditures of roughly $60 million for the year.",
        "Revenue is expected to be approximately $90 billion in the first quarter.",
        "For fiscal 2027 we project operating margin of about 18%.",
        "We plan to repurchase $15 million of stock in the fourth quarter.",
        "Full year operating margins should be down less than a point.",
        "We are guiding to revenue growth of 9% to 11% for the September quarter.",
    ],
)
def test_forward_statements_with_a_cue_and_a_figure_or_period_are_kept(sentence: str) -> None:
    assert sentences_found(sentence) == [sentence]


@pytest.mark.parametrize(
    "sentence",
    [
        "Revenue was $412.0 million, up 9% from a year ago.",  # a result, not a forecast
        "Capital expenditures were $41 billion including the impact noted in our guide.",
        "Now, to the outlook for our first quarter.",  # a lead-in: no figure, no forward verb
        "We expect to talk about this later.",  # a cue but neither a figure nor a period
        "Our outlook is something we discuss with our board.",
        "We do not provide guidance on foreign exchange for the year.",
        "These forward-looking statements involve risks; we expect results may differ.",
        "We have no obligation to update our expectations for the fiscal year.",
    ],
)
def test_results_lead_ins_and_boilerplate_are_not_guidance(sentence: str) -> None:
    assert sentences_found(sentence) == []


def test_a_decimal_point_and_an_abbreviation_do_not_split_a_sentence() -> None:
    line = "We expect revenue of $64.0 billion in the U.S. and abroad for the fourth quarter."
    (g,) = extract_guidance(call(line))
    assert g.text == line
    assert g.numbers == ("$64.0 billion",)


def test_two_sentences_on_one_line_are_separate_statements() -> None:
    found = sentences_found(
        "We expect revenue of $10 billion in the first quarter. We expect gross margin of 50%."
    )
    assert found == [
        "We expect revenue of $10 billion in the first quarter.",
        "We expect gross margin of 50%.",
    ]


@pytest.mark.parametrize(
    ("sentence", "metric"),
    [
        ("We expect gross margin of about 50% in the first quarter.", "gross margin"),
        ("We expect operating income of $5 billion in the first quarter.", "operating income"),
        ("We expect free cash flow of $2 billion this year.", "free cash flow"),
        ("We expect capex of $60 million for the fiscal year.", "capital expenditures"),
        ("We expect our effective tax rate to be 20% in the fourth quarter.", "tax rate"),
        ("We expect EPS of $2.00 in the next quarter.", "EPS"),
        ("We expect revenue of $9 billion in the third quarter.", "revenue"),
    ],
)
def test_the_metric_hint_names_the_most_specific_metric_mentioned(
    sentence: str, metric: str
) -> None:
    assert [g.metric_hint for g in extract_guidance(call(sentence))] == [metric]


def test_guidance_in_a_document_carries_its_document_index_and_chunk_spans() -> None:
    pieces = [
        ("Revenue was strong.", 100, "rel-001"),
        ("We expect revenue to be $9 billion in the first quarter.", 400, "rel-002"),
    ]
    (g,) = extract_guidance_document(pieces, document=1, first_index=5)
    assert (g.statement_id, g.document, g.chunk_id, g.speaker) == ("g-005", 1, "rel-002", None)
    assert g.char_span == (400, 400 + len(g.text))


# =========================================================================== the LLM, verified
class ScriptedRouter:
    """Returns the proposals it was given, wrapped in the REAL ``ModelResult``; records the call.

    It once returned a look-alike with a ``parsed`` attribute - the very attribute the code
    wrongly read - which is how a green suite hid a bug until the first live call. The real result
    type is used now, so a wrong field name fails here.
    """

    def __init__(self, items: list[GuidanceProposal], error: Exception | None = None) -> None:
        self._items = items
        self._error = error
        self.calls: list[tuple[str, str, str | None]] = []
        self.schemas: list[type] = []

    async def generate_model(
        self, task: str, prompt: str, schema: type, *, system: str | None = None, **_: object
    ) -> ModelResult[WireList]:
        self.calls.append((task, prompt, system))
        self.schemas.append(schema)
        if self._error is not None:
            raise self._error
        wire = WireList(
            items=[
                WireItem(quote=p.quote, metric=p.metric, period=p.period, numbers=p.numbers)
                for p in self._items
            ]
        )
        return ModelResult[WireList](value=wire, provider="test", model="test-model")


def proposal(quote: str, **more: object) -> GuidanceProposal:
    return GuidanceProposal.model_validate({"quote": quote, **more})


def test_a_verbatim_quote_overlapping_a_rules_statement_annotates_it(
    standalone: ParsedTranscript,
) -> None:
    rules = extract_guidance(standalone)
    merged, rejected = verify_proposals(
        standalone,
        rules,
        [
            proposal(
                "we expect revenue to be between $425 million and $445 million",
                metric="Revenue",
                period="Q3 FY27",
                numbers=["$425 million", "$445 million"],
            )
        ],
    )
    assert rejected == 0
    assert len(merged) == len(rules)  # annotated, not duplicated
    annotated = [g for g in merged if g.method == "rules+llm"]
    assert len(annotated) == 1
    assert annotated[0].numbers == ("$425 million", "$445 million")
    assert annotated[0].metric_hint == "revenue"  # the rules' hint is kept; the model fills gaps


def test_a_verbatim_quote_the_rules_missed_is_added_with_a_span_we_computed(
    standalone: ParsedTranscript,
) -> None:
    quote = (
        "Legacy price increases averaged low single digits, and they are included in the "
        "margin outlook we gave."
    )
    rules = extract_guidance(standalone)
    merged, rejected = verify_proposals(
        standalone, rules, [proposal(quote, metric="pricing", period="FY27")]
    )
    assert rejected == 0
    added = [g for g in merged if g.method == "rules+llm"]
    assert len(added) == 1
    assert added[0].text == quote
    assert standalone.text[added[0].char_span[0] : added[0].char_span[1]] == quote
    assert added[0].speaker == "PRIYA RAMAN"
    assert (added[0].metric_hint, added[0].period_hint) == ("pricing", "FY27")
    assert [g.char_span[0] for g in merged] == sorted(g.char_span[0] for g in merged)
    assert [g.statement_id for g in merged] == [f"g-{i:03d}" for i in range(1, len(merged) + 1)]


def test_whitespace_differences_in_a_quote_do_not_defeat_verification(
    standalone: ParsedTranscript,
) -> None:
    merged, rejected = verify_proposals(
        standalone,
        [],
        [proposal("We expect   third quarter gross margin\nto be   approximately 52.5%.")],
    )
    assert rejected == 0
    assert len(merged) == 1
    assert merged[0].text == "We expect third quarter gross margin to be approximately 52.5%."


@pytest.mark.parametrize(
    ("quote", "numbers", "why"),
    [
        (
            "We expect third quarter revenue to be between $500 million and $520 million.",
            [],
            "not in the call",
        ),
        (
            "We expect revenue between $425 million and $445 million",
            ["$999 million"],
            "figure not in the quote",
        ),
        ("We expect revenue", [], "too short to be a citation"),
        ("Thanks for taking my question. Pricing first.", [], "an analyst's words"),
        (
            "Good afternoon, and thank you for joining us today and welcome everyone.",
            [],
            "not in the call",
        ),
        ("", [], "empty"),
    ],
)
def test_a_proposal_that_does_not_verify_is_rejected_and_counted(
    standalone: ParsedTranscript, quote: str, numbers: list[str], why: str
) -> None:
    rules = extract_guidance(standalone)
    try:
        item = proposal(quote, numbers=numbers)
    except ValueError:  # an empty quote cannot even be constructed
        return
    merged, rejected = verify_proposals(standalone, rules, [item])
    assert rejected == 1, why
    assert merged == tuple(g.model_copy(update={"statement_id": g.statement_id}) for g in rules)


def test_the_model_cannot_remove_or_alter_a_rules_statement(standalone: ParsedTranscript) -> None:
    rules = extract_guidance(standalone)
    merged, rejected = verify_proposals(standalone, rules, [])
    assert (merged, rejected) == (rules, 0)
    junk = [proposal(f"invented sentence number {i} about guidance for the year") for i in range(5)]
    merged, rejected = verify_proposals(standalone, rules, junk)
    assert rejected == 5
    assert merged == rules


def test_a_quote_inside_the_ir_or_operator_turn_is_rejected(standalone: ParsedTranscript) -> None:
    merged, rejected = verify_proposals(
        standalone,
        [],
        [proposal("And with that, I will turn the call over to Marcus. Thank you, Dana.")],
    )
    assert rejected == 1
    assert merged == ()


async def test_the_proposer_sends_only_management_text_and_asks_for_exact_quotes(
    standalone: ParsedTranscript,
) -> None:
    router = ScriptedRouter([proposal("x" * 30)])
    proposer = LlmGuidanceProposer(router)
    items = await proposer.propose(management_text(standalone))
    task, prompt, system = router.calls[0]
    assert task == "extract"
    assert "EXACTLY" in (system or "")
    assert "Thanks for taking my question" not in prompt  # an analyst's words
    assert "Penang expansion" in prompt  # management's
    assert len(items) == 1
    assert proposer.truncated is False


async def test_the_proposer_caps_what_it_sends_and_says_it_truncated() -> None:
    router = ScriptedRouter([])
    proposer = LlmGuidanceProposer(router, max_chars=100)
    await proposer.propose("word " * 500)
    assert proposer.truncated is True
    assert len(router.calls[0][1]) < 100 + 500  # the prompt frame plus at most 100 characters


async def test_a_provider_failure_propagates_as_the_typed_error() -> None:
    error = LLMError("groq is down", provider="groq")
    proposer = LlmGuidanceProposer(ScriptedRouter([], error=error))
    with pytest.raises(LLMError, match="groq is down"):
        await proposer.propose("anything")


def test_management_text_excludes_analysts_operators_and_ir(standalone: ParsedTranscript) -> None:
    text = management_text(standalone)
    assert "Penang expansion" in text
    assert "Thanks, and congratulations" not in text  # an analyst
    assert "Please proceed" not in text  # the operator
    assert "turn the call over to Marcus" not in text  # investor relations


# =========================================================================== the wire contract
def _walk(node: object):  # type: ignore[no-untyped-def]
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def test_the_wire_schema_carries_no_length_constraints_and_requires_every_property() -> None:
    """Gemini answered HTTP 400 to ``maxLength``/``maxItems`` on nested objects (found live)."""
    schema = strict_json_schema(WireList)
    forbidden = {"maxLength", "minLength", "maxItems", "minItems", "default", "pattern"}
    for node in _walk(schema):
        assert not forbidden & set(node), forbidden & set(node)
        if "properties" in node:
            assert node["required"] == list(node["properties"])
            assert node["additionalProperties"] is False


async def test_the_proposer_asks_for_the_wire_schema_and_returns_validated_proposals(
    standalone: ParsedTranscript,
) -> None:
    router = ScriptedRouter(
        [proposal("We expect third quarter gross margin to be approximately 52.5%.")]
    )
    proposer = LlmGuidanceProposer(router)
    items = await proposer.propose(management_text(standalone))
    assert router.schemas == [WireList]
    assert [type(i).__name__ for i in items] == ["GuidanceProposal"]
    assert proposer.invalid == 0


async def test_a_model_item_that_breaks_the_limits_is_counted_invalid_not_repaired() -> None:
    """The limits moved off the wire schema, so they are enforced after it - and counted."""
    router = ScriptedRouter([])
    long_quote = "x" * 2_500
    router._items = []
    wire = WireList(
        items=[
            WireItem(quote=long_quote, metric=None, period=None, numbers=[]),
            WireItem(quote="", metric=None, period=None, numbers=[]),
            WireItem(
                quote="A fine quote that is long enough to cite.",
                metric=None,
                period=None,
                numbers=[],
            ),
        ]
    )

    async def generate_model(*_: object, **__: object) -> ModelResult[WireList]:
        return ModelResult[WireList](value=wire, provider="test", model="m")

    router.generate_model = generate_model  # type: ignore[method-assign]
    proposer = LlmGuidanceProposer(router)
    items = await proposer.propose("text")
    assert [i.quote for i in items] == ["A fine quote that is long enough to cite."]
    assert proposer.invalid == 2


def test_safe_harbour_wording_said_by_management_is_not_guidance() -> None:
    """It has a forward verb and a period, so only the exclusion keeps it out.

    A separate IR speaker opens the call, so the executive's turn is scanned (a speaker who says
    "forward-looking" first would be classed as IR and skipped, hiding the rule under test).
    """
    parsed = parse_transcript(
        "Operator: Good day.\n"
        "Dana Whitfield: Welcome everyone, and thank you for joining us today.\n"
        "Priya Raman: We expect actual results to differ materially from these forward-looking "
        "statements in the third quarter.\n"
        "Dana Whitfield: Thank you, Priya.\nPriya Raman: Goodbye.\nOperator: That concludes."
    )
    assert {t.speaker: t.role for t in parsed.turns}["Priya Raman"] == "management"
    assert extract_guidance(parsed) == ()


def test_a_verbatim_quote_too_short_to_be_a_citation_is_rejected(
    standalone: ParsedTranscript,
) -> None:
    merged, rejected = verify_proposals(standalone, [], [proposal("Thanks, Marcus.")])
    assert (merged, rejected) == ((), 1)


def test_a_figure_the_model_lists_that_is_not_in_its_verbatim_quote_is_rejected(
    standalone: ParsedTranscript,
) -> None:
    quote = "We expect third quarter gross margin to be approximately 52.5%."
    merged, rejected = verify_proposals(
        standalone, [], [proposal(quote, numbers=["52.5%", "$999 million"])]
    )
    assert (merged, rejected) == ((), 1)
    merged, rejected = verify_proposals(standalone, [], [proposal(quote, numbers=["52.5%"])])
    assert rejected == 0
    assert len(merged) == 1
