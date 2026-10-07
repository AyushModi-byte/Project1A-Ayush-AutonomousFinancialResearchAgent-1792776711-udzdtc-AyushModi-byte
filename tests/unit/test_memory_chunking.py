"""Chunker golden tests per document type, built from the real tool result models (P15)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Literal

from hypothesis import given, settings
from hypothesis import strategies as st

from ara.models.enums import Unit
from ara.models.primitives import Quantity
from memory.chunking import (
    chunk_news,
    chunk_sec,
    chunk_transcript,
    split_text,
    statement_records,
)
from memory.policy import ChunkingPolicy, load_memory_policy
from tools.fin_models import DataPoint
from tools.sec_models import TextChunk
from tools.transcript_models import TranscriptChunk

POLICY = load_memory_policy().chunking
SMALL = ChunkingPolicy(max_chars=200, overlap_chars=30, min_chars=20, news_prefix_chars=80)


# ----------------------------------------------------------------------------------- splitting
def test_short_text_is_one_piece_and_paragraphs_are_kept_whole() -> None:
    text = "First paragraph here.\n\nSecond paragraph here."
    assert split_text(text, POLICY) == ["First paragraph here.\n\nSecond paragraph here."]
    assert split_text("   \n\n  ", POLICY) == []


def test_paragraphs_pack_up_to_the_limit_then_start_a_new_piece() -> None:
    paragraphs = [f"Paragraph number {i} " + "word " * 15 for i in range(6)]
    pieces = split_text("\n\n".join(paragraphs), SMALL)
    assert len(pieces) > 1
    assert all(len(p) <= SMALL.max_chars for p in pieces)
    joined = " ".join(" ".join(pieces).split())
    assert joined == " ".join(" ".join(paragraphs).split())  # nothing lost or reordered


def test_an_over_long_paragraph_splits_at_sentences() -> None:
    sentences = [f"Sentence {i} states a distinct fact about the business." for i in range(12)]
    pieces = split_text(" ".join(sentences), SMALL)
    assert all(len(p) <= SMALL.max_chars for p in pieces)
    assert all(p.rstrip().endswith(".") for p in pieces)  # cut on sentence boundaries


def test_an_over_long_sentence_splits_at_words_with_an_overlap() -> None:
    sentence = " ".join(f"w{i}" for i in range(120))
    pieces = split_text(sentence, SMALL)
    assert len(pieces) > 2
    assert all(len(p) <= SMALL.max_chars for p in pieces)
    first_tail = pieces[0].split()[-3:]
    assert all(word in pieces[1].split() for word in first_tail)  # continuation overlap


def test_a_tiny_trailing_fragment_is_merged_into_the_previous_piece() -> None:
    """Found on a real 10-K: a final fragment under min_chars used to crash the merge."""
    body = "x" * 120 + "\n\n" + "tail."
    pieces = split_text(body, SMALL)
    assert "tail." in pieces[-1]
    assert "tail." not in pieces  # the fragment was not left on its own
    assert pieces[-1].startswith("x")


@settings(max_examples=60, deadline=None, derandomize=True)
@given(st.lists(st.text(alphabet="abcdefg .", min_size=1, max_size=400), min_size=1, max_size=8))
def test_split_text_never_exceeds_the_limit_and_keeps_every_word(parts: list[str]) -> None:
    text = "\n\n".join(parts)
    pieces = split_text(text, SMALL)
    assert all(len(p) <= SMALL.max_chars for p in pieces)
    kept = set(" ".join(pieces).split())
    assert set(text.split()) <= kept


# ----------------------------------------------------------------------------------- SEC
def sec_chunk(
    index: int, kind: Literal["section", "risk_factor"], title: str | None, text: str
) -> TextChunk:
    return TextChunk(
        index=index,
        kind=kind,
        title=title,
        text=text,
        char_span=(0, len(text)),
    )


def test_sec_risk_factors_keep_their_boundaries_header_and_stable_key() -> None:
    chunks = [
        sec_chunk(0, "risk_factor", "Cybersecurity threats", "We face cyber threats."),
        sec_chunk(1, "risk_factor", "Foreign exchange", "Currency moves affect revenue."),
    ]
    out = chunk_sec(
        chunks,
        ticker="MSFT",
        form="10-K",
        section_key="item_1a",
        section_title="Item 1A. Risk Factors",
        fiscal_label="FY2025",
        policy=POLICY,
    )
    assert [c.chunk_type for c in out] == ["risk_factor", "risk_factor"]
    assert out[0].text == (
        "MSFT 10-K FY2025 | Item 1A. Risk Factors | Cybersecurity threats\nWe face cyber threats."
    )
    assert [c.chunk_key for c in out] == [
        "MSFT|10-K|item_1a|cybersecurity-threats",
        "MSFT|10-K|item_1a|foreign-exchange",
    ]


def test_a_filing_section_is_chunked_by_part_and_a_long_one_is_split_with_numbered_keys() -> None:
    long_text = "\n\n".join(f"Paragraph {i}. " + "Revenue grew. " * 40 for i in range(6))
    out = chunk_sec(
        [sec_chunk(0, "section", None, long_text)],
        ticker="AAPL",
        form="10-K",
        section_key="item_7",
        section_title="Item 7. MD&A",
        fiscal_label=None,
        policy=SMALL,
    )
    assert len(out) > 1
    assert all(c.chunk_type == "sec_section" for c in out)
    assert out[0].chunk_key == "AAPL|10-K|item_7|part-0#1"
    assert out[1].chunk_key == "AAPL|10-K|item_7|part-0#2"
    assert all(c.text.startswith("AAPL 10-K | Item 7. MD&A\n") for c in out)
    assert all(len(c.text) <= SMALL.max_chars for c in out)


# ----------------------------------------------------------------------------------- transcripts
def test_a_qa_pair_stays_one_chunk_with_its_speakers_in_the_header() -> None:
    chunk = TranscriptChunk(
        chunk_id="qa-3",
        kind="qa_pair",
        speakers=("Analyst A", "Amy Hood"),
        question_speaker="Analyst A",
        text="Q: How is Azure demand? A: Demand exceeded supply this quarter.",
        char_span=(0, 60),
        words=11,
    )
    (out,) = chunk_transcript([chunk], ticker="MSFT", fiscal_label="FY2026Q4", policy=POLICY)
    assert out.chunk_type == "qa_pair"
    assert out.text == (
        "MSFT earnings call FY2026Q4 | qa pair | Analyst A, Amy Hood\n"
        "Q: How is Azure demand? A: Demand exceeded supply this quarter."
    )
    assert out.chunk_key == "MSFT|transcript|FY2026Q4|qa-3"


# ----------------------------------------------------------------------------------- news
ARTICLE = (
    "Microsoft raises cloud forecast after strong quarter, executives say demand for AI services "
    "is outpacing capacity.\n\n"
    "Azure revenue grew 39 percent as customers adopted AI tools.\n\n"
    "Analysts said capital spending would stay elevated through next year."
)


def test_news_paragraphs_carry_the_headline_and_the_lead_prefix() -> None:
    out = chunk_news("Microsoft raises cloud forecast", ARTICLE, publisher="Reuters", policy=POLICY)
    assert len(out) == 3
    assert all(c.chunk_type == "news_paragraph" and c.chunk_key is None for c in out)
    assert out[0].text.startswith(
        "Microsoft raises cloud forecast (Reuters)\nMicrosoft raises cloud"
    )
    for later in out[1:]:
        assert later.text.startswith(
            "Microsoft raises cloud forecast (Reuters)\nMicrosoft raises cloud"
        )
    assert out[1].text.endswith("Azure revenue grew 39 percent as customers adopted AI tools.")
    assert out[2].text.endswith("through next year.")


def test_the_news_prefix_is_capped_and_tiny_or_empty_bodies_yield_nothing() -> None:
    capped = ChunkingPolicy(max_chars=600, overlap_chars=30, min_chars=20, news_prefix_chars=80)
    out = chunk_news("Headline", ARTICLE, publisher=None, policy=capped)
    assert out[1].text.split("\n")[1] == ARTICLE.split("\n\n")[0][:80]
    assert chunk_news("Headline", "", publisher=None, policy=POLICY) == []
    assert (
        len(chunk_news("H", "Lead paragraph of the story.\n\nok", publisher=None, policy=POLICY))
        == 1
    )


# ----------------------------------------------------------------------------------- statements
def point(metric: str, value: str, label: str, end: date, provider: str = "fmp") -> DataPoint:
    return DataPoint(
        metric=metric,
        quantity=Quantity(value=Decimal(value), unit=Unit.CURRENCY, currency="USD"),
        period_end=end,
        fiscal_label=label,
        provider=provider,  # type: ignore[arg-type]
        source_field=f"{metric}Field",
    )


def test_statements_become_one_json_record_per_period_and_provider_and_are_not_embedded() -> None:
    points = [
        point("Revenue", "281724000000", "FY2025", date(2025, 6, 30)),
        point("NetIncome", "101832000000", "FY2025", date(2025, 6, 30)),
        point("Revenue", "245122000000", "FY2024", date(2024, 6, 30)),
        point("Revenue", "281724000000", "FY2025", date(2025, 6, 30), provider="sec_xbrl"),
    ]
    out = statement_records(points, ticker="MSFT", statement_type="income statement")
    assert [c.chunk_key for c in out] == [
        "MSFT|income-statement|FY2024|fmp",
        "MSFT|income-statement|FY2025|fmp",
        "MSFT|income-statement|FY2025|sec_xbrl",
    ]
    assert all(c.structured and c.chunk_type == "statement" for c in out)
    fy2025 = json.loads(out[1].text)
    assert fy2025 == {
        "ticker": "MSFT",
        "statement_type": "income statement",
        "fiscal_label": "FY2025",
        "period_end": "2025-06-30",
        "provider": "fmp",
        "metrics": {
            "NetIncome": {
                "value": "101832000000",
                "unit": "currency",
                "currency": "USD",
                "source_field": "NetIncomeField",
            },
            "Revenue": {
                "value": "281724000000",
                "unit": "currency",
                "currency": "USD",
                "source_field": "RevenueField",
            },
        },
    }
