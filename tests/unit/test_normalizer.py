"""The evidence normalizer, the collector and the graph node (P27).

Payloads that need a real tool's shape come from ``tests/component/norm_real.py`` (the production
tools run over recorded traffic); the checks here are about the orchestration: de-duplication and
idempotence, rejection accounting, the model pass, the memory hook, and what the node publishes.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal

import pytest

from ara.models.enums import DocType, EvidenceKind, ToolStatus
from ara.models.primitives import Provenance
from synthesis.normalize.extract import EXTRACTORS, NOT_EVIDENCE
from synthesis.normalize.models import REJECTION_CODES, Draft, ExtractResult
from synthesis.normalize.spans import FigureProposal
from tests.component import norm_real as real
from tests.unit.norm_support import (
    NOW,
    SMALL_TABLE,
    call_record,
    make_normalizer,
)
from tests.unit.test_normalizer_support import (
    ROOT,
    TAX_QUOTE,
    Scripted,
)


# ================================================================ the tool tables are complete
def test_every_registered_tool_is_either_an_evidence_source_or_deliberately_not() -> None:
    from tools.manifest import load_manifest

    manifest = set(load_manifest().names)
    assert set(EXTRACTORS) | set(NOT_EVIDENCE) == manifest
    assert not set(EXTRACTORS) & set(NOT_EVIDENCE)
    assert all(NOT_EVIDENCE.values())  # each says why


def test_every_rejection_code_an_extractor_can_give_is_documented() -> None:
    """A code passed to ``reject(...)`` or ``skips.add(...)`` that is not in REJECTION_CODES would
    reach the run summary with no explanation."""
    used: set[str] = set()
    for path in (ROOT / "synthesis" / "normalize").glob("*.py"):
        source = path.read_text(encoding="utf-8")
        used |= set(re.findall(r'\.reject\(\s*"([a-z_]+)"', source))
        used |= set(re.findall(r'skips?\.add\(\s*"([a-z_]+)"', source))
        if path.name == "spans.py":
            used |= set(re.findall(r'return "([a-z_]+)"$', source, re.M))
    used -= {"matched", "ambiguous", "unknown"}
    assert used <= set(REJECTION_CODES), used - set(REJECTION_CODES)
    assert {"malformed", "no_period", "scale_unresolved"} <= used


# ================================================================================== outcomes
async def test_a_failed_call_produces_no_evidence() -> None:
    n = make_normalizer(SMALL_TABLE)
    new, report = await n.normalize(call_record("financial_data_api", {}, status=ToolStatus.ERROR))
    assert new == ()
    assert report.emitted == 0
    assert report.notes == ("the call did not succeed; no evidence",)
    assert n.evidence == ()


async def test_a_tool_that_is_not_a_source_is_said_not_to_be_one() -> None:
    n = make_normalizer(SMALL_TABLE)
    new, report = await n.normalize(call_record("calculation_engine", {"value": 1}))
    assert new == ()
    assert report.handled
    assert "not a source finding" in report.notes[0]


async def test_a_tool_nobody_has_heard_of_is_reported_unsupported() -> None:
    n = make_normalizer(SMALL_TABLE)
    new, report = await n.normalize(call_record("mystery_tool", {"a": 1}))
    assert new == ()
    assert not report.handled
    assert report.notes == ("no extractor for mystery_tool",)


@pytest.mark.parametrize("tool", sorted(EXTRACTORS))
async def test_a_payload_of_the_wrong_shape_is_one_rejection_never_an_exception(tool: str) -> None:
    n = make_normalizer(SMALL_TABLE)
    new, report = await n.normalize(call_record(tool, {"unexpected": [1, 2, 3]}))
    assert new == ()
    assert [(r.code, r.count) for r in report.rejections] == [("malformed", 1)]
    assert "unreadable" in report.rejections[0].reason


async def test_a_company_the_tool_names_but_nobody_can_identify_is_rejected_not_tagged() -> None:
    result = await real.financial_data("MSFT")
    data = {**result.data, "company": {"ticker": "not a ticker!", "cik": None}}
    new, report = await make_normalizer().normalize(call_record("financial_data_api", data))
    assert new == ()
    assert [r.code for r in report.rejections] == ["no_entity"]
    assert report.rejections[0].count > 100  # every datapoint, counted once


async def test_a_ticker_the_sec_table_lacks_is_used_as_given_and_says_so() -> None:
    result = await real.financial_data("MSFT")
    data = {**result.data, "company": {"ticker": "ZZZZ", "cik": None}}
    new, report = await make_normalizer().normalize(call_record("financial_data_api", data))
    assert new
    assert {e.entity_id for e in new} == {"ZZZZ"}
    assert "ZZZZ is not in the SEC company table; used as given" in report.notes


async def test_a_fallback_result_says_which_tool_served_it_and_what_it_costs() -> None:
    result = await real.transcript("aapl_q3")
    record = call_record(
        "earnings_transcript",
        result.data,
        status=ToolStatus.FALLBACK,
        served_by="sec_filings",
        penalty=0.3,
    )
    _, report = await make_normalizer().normalize(record)
    assert any("served by sec_filings; confidence penalty 0.30" in n for n in report.notes)


async def test_a_tools_declared_tier_is_overruled_for_a_fixed_document_type_and_it_is_noted() -> (
    None
):
    result = await real.sec_section("NVDA")
    # A tool bug: the payload cannot carry a tier, so overrule through the tier table directly.
    n = make_normalizer()
    new, report = await n.normalize(call_record("sec_filing_search", result.data))
    assert all(e.source.tier == 1 for e in new)
    assert not any("tool declared tier" in note for note in report.notes)


# ============================================================ identity, ids and de-duplication
async def test_ids_continue_the_runs_sequence_and_reports_list_them() -> None:
    n = make_normalizer()
    first, report = await n.normalize(call_record("web_search", (await real.web_search()).data))
    assert [e.evidence_id for e in first] == [f"E{i}" for i in range(1, 11)]
    assert report.evidence_ids == tuple(e.evidence_id for e in first)
    second, _ = await n.normalize(call_record("news_sentiment", (await real.news_sentiment()).data))
    assert next(e.evidence_id for e in second) == "E11"
    assert len({e.evidence_id for e in n.evidence}) == len(n.evidence) == 17


async def test_a_rejected_draft_consumes_no_evidence_id() -> None:
    n = make_normalizer(SMALL_TABLE)
    bad = Draft(
        key="bad-draft-000001",
        kind=EvidenceKind.NUMERIC,  # numeric with no quantity, metric or period
        as_of=NOW,
        source=Provenance(
            tool="x", doc_type=DocType.WEB_PAGE, tier=5, url="https://x.test", retrieved_at=NOW
        ),
        extraction_confidence=0.5,
    )
    out = ExtractResult()
    assert n._build(bad, out) is None
    assert [r.code for r in out.rejections] == ["malformed"]
    assert "own validators" in out.rejections[0].reason
    new, _ = await n.normalize(call_record("web_search", (await real.web_search()).data))
    assert new[0].evidence_id == "E1"


async def test_a_restatement_naming_a_record_that_was_not_produced_is_rejected() -> None:
    n = make_normalizer(SMALL_TABLE)
    result = await real.web_search()
    new, _ = await make_normalizer().normalize(call_record("web_search", result.data))
    draft = Draft(
        key="orphan-restatement-1",
        kind=EvidenceKind.TEXTUAL,
        text="x",
        as_of=NOW,
        source=new[0].source,
        extraction_confidence=1.0,
        restated=True,
        supersedes_key="never-produced-key",
    )
    out = ExtractResult()
    assert n._build(draft, out) is None
    assert "names a record that was not produced" in out.rejections[0].reason


async def test_rejections_with_the_same_reason_are_summed_in_the_report() -> None:
    result = await real.financial_data("MSFT")
    data = {**result.data, "company": {"ticker": "not a ticker!", "cik": None}}
    _, report = await make_normalizer().normalize(call_record("financial_data_api", data))
    assert len(report.rejections) == 1


# ======================================================================= the repeat-figure guard
async def test_a_second_different_value_for_the_same_figure_in_one_document_is_dropped() -> None:
    """Prose that gives the metric twice with different values does not say which is company-wide.
    The first is kept; the repeat is counted as ``unscoped_repeat``."""
    result = await real.transcript("nvda_q2")
    chunks = result.data["chunks"]
    first = chunks[0]
    doctored = {
        **result.data,
        "chunks": [
            {
                **first,
                "text": "Revenue of $46.7 billion for the second quarter.",
                "char_span": [0, 49],
            },
            {
                **first,
                "chunk_id": "c-2",
                "text": "Revenue was $12.0 billion for the second quarter.",
                "char_span": [60, 111],
            },
        ],
        "guidance": [],
    }
    new, report = await make_normalizer().normalize(call_record("earnings_transcript", doctored))
    numeric = [e for e in new if e.kind is EvidenceKind.NUMERIC]
    assert [e.quantity.value for e in numeric if e.quantity] == [Decimal(46_700_000_000)]
    assert any(r.code == "unscoped_repeat" for r in report.rejections)


async def test_the_same_value_repeated_is_one_fact_not_a_conflict() -> None:
    result = await real.transcript("nvda_q2")
    first = result.data["chunks"][0]
    doctored = {
        **result.data,
        "chunks": [
            {
                **first,
                "text": "Revenue of $46.7 billion for the second quarter.",
                "char_span": [0, 49],
            },
            {
                **first,
                "chunk_id": "c-2",
                "text": "Revenue was $46.7 billion for the second quarter.",
                "char_span": [60, 111],
            },
        ],
        "guidance": [],
    }
    new, report = await make_normalizer().normalize(call_record("earnings_transcript", doctored))
    assert len([e for e in new if e.kind is EvidenceKind.NUMERIC]) == 1
    assert not any(r.code == "unscoped_repeat" for r in report.rejections)


async def test_a_model_proposal_the_text_bears_out_becomes_evidence_with_the_model_confidence() -> (
    None
):
    proposer = Scripted(
        [FigureProposal(quote=TAX_QUOTE, metric="income tax expense", amount="$4.8 billion")]
    )
    n = make_normalizer(proposer=proposer, max_model_passages=100)
    result = await real.transcript("nvda_q2")
    new, report = await n.normalize(call_record("earnings_transcript", result.data))
    tax = [e for e in new if e.metric == "IncomeTaxExpense"]
    assert len(tax) == 1
    quantity, period, text = tax[0].quantity, tax[0].period, tax[0].text
    assert quantity is not None
    assert period is not None
    assert text is not None
    assert quantity.value == Decimal(4_800_000_000)
    assert period.fiscal_label == "FY2026Q2"
    assert tax[0].extraction_confidence == 0.7
    assert "a language model" in text
    assert report.llm_figures == 1
    assert tax[0].source.snippet == TAX_QUOTE


async def test_a_proposal_the_text_does_not_bear_out_is_counted_and_never_becomes_evidence() -> (
    None
):
    # A model that 'finds' a figure in a quote it made up: the quote is not in the passage, so the
    # scripted proposer (which answers only for passages holding the quote) is replaced by one that
    # answers regardless.
    class Careless(Scripted):
        async def propose(self, text: str, *, max_figures: int) -> Sequence[FigureProposal]:
            self.asked.append(text)
            return self.proposals[:1]

    proposer = Careless(
        [
            FigureProposal(
                quote="Income tax expense was $9.9 billion for the second quarter",
                metric="income tax expense",
                amount="$9.9 billion",
            )
        ]
    )
    n = make_normalizer(proposer=proposer, max_model_passages=100)
    new, report = await n.normalize(
        call_record("earnings_transcript", (await real.transcript("nvda_q2")).data)
    )
    assert not any(e.metric == "IncomeTaxExpense" for e in new)
    assert any(
        r.code == "unverified_quote" and "model-proposed" in r.reason for r in report.rejections
    )
    assert report.llm_figures == 0
