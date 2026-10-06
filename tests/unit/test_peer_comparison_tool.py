"""``peer_comparison`` orchestration: both modes, every degradation, and what each costs (P13).

T08, T04 and T01 are scripted doubles returning the *real* result models (``peer_support``); FMP
and SEC peer discovery are the doubles of ``test_peer_candidates``. What the real services return is
replayed in ``tests/component/test_peer_comparison_component.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any, cast

import pytest
from pydantic import BaseModel

from ara.errors import (
    AraError,
    DataQualityError,
    EntityNotFoundError,
    LLMUnavailableError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolUnavailableError,
)
from ara.models.enums import ToolStatus, Unit
from ara.models.evidence import ToolResult
from tests.fixtures.tools import FakeClock
from tests.unit.peer_support import NOW, fin, profile_data, result, segment_filing
from tests.unit.test_peer_candidates import FakeFmp, FakeSec, Proposer, proposals
from tools.fin_models import FinancialData, FinancialDataArgs
from tools.peer_comparison import PeerComparisonTool
from tools.peer_models import PeerComparisonArgs, PeerComparisonData
from tools.sec_client import EdgarClient
from tools.sec_models import SecFilingArgs

FY26 = (date(2026, 6, 30), "FY2026")
FY25 = (date(2025, 6, 30), "FY2025")
DEC25, DEC24 = (date(2025, 12, 31), "FY2025"), (date(2024, 12, 31), "FY2024")
SEP25, SEP24 = (date(2025, 9, 27), "FY2025"), (date(2024, 9, 28), "FY2024")


class Profile:
    def __init__(self, outcome: Any = None) -> None:
        self.outcome = outcome or profile_data()
        self.calls: list[str] = []

    async def run(self, args: BaseModel) -> ToolResult:
        self.calls.append(getattr(args, "ticker", "?"))
        if isinstance(self.outcome, AraError):
            raise self.outcome
        return result(self.outcome, "company_profile")


class Financial:
    """Serves ``financial_data_api`` from ``(ticker, statement, provider) -> data | error``."""

    def __init__(self, table: Mapping[tuple[str, str, str], Any]) -> None:
        self.table = table
        self.calls: list[FinancialDataArgs] = []

    async def run(self, args: BaseModel) -> ToolResult:
        assert isinstance(args, FinancialDataArgs)
        self.calls.append(args)
        outcome = self.table.get((args.ticker, args.statement_type, args.providers[0]))
        if outcome is None:
            raise EntityNotFoundError(f"{args.ticker} unknown", tool="financial_data_api")
        if isinstance(outcome, AraError):
            raise outcome
        return result(outcome)


class Filings:
    def __init__(self, notes: Mapping[str, Any]) -> None:
        self.notes = notes
        self.calls: list[SecFilingArgs] = []

    async def run(self, args: BaseModel) -> ToolResult:
        assert isinstance(args, SecFilingArgs)
        self.calls.append(args)
        outcome = self.notes[args.ticker]
        if isinstance(outcome, AraError):
            raise outcome
        return result(outcome, "sec_filing_search")


class Engine:
    async def compute(self, operation: str, inputs: Mapping[str, Decimal]) -> Decimal | None:
        if operation == "growth":
            return inputs["current"] / inputs["prior"] - 1
        return inputs["numerator"] / inputs["denominator"]


def statements() -> dict[tuple[str, str, str], Any]:
    """MSFT (June), GOOGL (December), AAPL (September): Revenue and OperatingMargin, two years."""

    def inc(t: str, periods: list[tuple[date, str]], vals: list[str]) -> FinancialData:
        return fin(t, "income", periods, {"Revenue": vals})

    def rat(t: str, periods: list[tuple[date, str]], vals: list[str]) -> FinancialData:
        return fin(
            t, "ratios", periods, {"OperatingMargin": vals}, units={"OperatingMargin": Unit.RATIO}
        )

    return {
        ("MSFT", "income", "fmp"): inc("MSFT", [FY26, FY25], ["331", "281"]),
        ("MSFT", "ratios", "fmp"): rat("MSFT", [FY26, FY25], ["0.46", "0.45"]),
        ("GOOGL", "income", "fmp"): inc("GOOGL", [DEC25, DEC24], ["402", "350"]),
        ("GOOGL", "ratios", "fmp"): rat("GOOGL", [DEC25, DEC24], ["0.32", "0.32"]),
        ("AAPL", "income", "fmp"): inc("AAPL", [SEP25, SEP24], ["416", "391"]),
        ("AAPL", "ratios", "fmp"): rat("AAPL", [SEP25, SEP24], ["0.32", "0.31"]),
    }


SEC_COMPANIES: dict[str, tuple[str, str | None]] = {
    "GOOGL": ("Alphabet Inc.", "7370"),
    "AAPL": ("Apple Inc.", "3571"),
    "ORCL": ("ORACLE CORP", "7372"),
    "CRM": ("Salesforce, Inc.", "7372"),
}


def tool(
    *,
    profile: Profile | None = None,
    financial: Financial | None = None,
    filings: Filings | None = None,
    fmp: Any = None,
    proposer: Any = None,
    calculator: Any = None,
) -> PeerComparisonTool:
    return PeerComparisonTool(
        profile or Profile(),
        financial or Financial(statements()),
        filings or Filings({}),
        cast(EdgarClient, FakeSec(SEC_COMPANIES)),
        fmp=fmp,
        proposer=proposer,
        calculator=calculator,
        clock=FakeClock(NOW),
    )


async def run(t: PeerComparisonTool, **args: Any) -> tuple[ToolResult, PeerComparisonData]:
    args.setdefault("ticker", "MSFT")
    out = await t.run(PeerComparisonArgs.model_validate(args))
    return out, PeerComparisonData.model_validate(out.data)


USER = {"peers": ["GOOGL", "AAPL"], "metrics": ["Revenue", "OperatingMargin"]}


# ============================================================================== company mode
async def test_a_company_mode_run_returns_a_ranked_matrix_with_provenance_on_every_cell() -> None:
    out, d = await run(tool(), **USER)
    assert out.status is ToolStatus.OK
    assert out.confidence_penalty == 0.0
    assert d.mode == "company"
    assert d.subject == "MSFT"
    assert d.selection is not None
    assert d.selection.method == "user_supplied"
    assert d.selection.selected == ("GOOGL", "AAPL")
    [revenue, margin] = d.rows
    assert [c.ticker for c in revenue.cells] == ["MSFT", "GOOGL", "AAPL"]
    assert [str(c.value) for c in revenue.cells] == ["331", "402", "416"]
    assert {r.ticker: r.rank for r in revenue.ranks} == {"MSFT": 3, "GOOGL": 2, "AAPL": 1}
    assert {r.ticker: r.rank for r in margin.ranks} == {
        "MSFT": 1,
        "GOOGL": 2,
        "AAPL": 2,
    }  # a real tie
    assert set(margin.ranks[1].tied_with) == {"AAPL"}
    for row in d.rows:
        for cell in row.cells:
            assert cell.provider == "fmp"
            assert cell.source_field
            assert cell.period_end
            assert cell.retrieved_at
            assert cell.url == "https://fmp.example/data"
            assert cell.tier == 2


async def test_misaligned_fiscal_periods_are_flagged_with_their_gaps() -> None:
    """Acceptance: misaligned fiscal periods flagged. June vs December vs September year ends."""
    _, d = await run(tool(), **USER)
    a = d.alignment
    assert a.status == "misaligned"
    assert a.tolerance_days == 45
    by = {c.ticker: c for c in a.companies}
    assert (
        by["MSFT"].gap_days_vs_subject,
        by["GOOGL"].gap_days_vs_subject,
        by["AAPL"].gap_days_vs_subject,
    ) == (0, 181, 276)
    assert by["GOOGL"].fiscal_year_end == "1231"
    assert by["MSFT"].fiscal_year_end == "0630"
    assert "No calendarisation is applied" in a.note


async def test_one_t04_call_is_made_per_company_per_statement_asking_fmp_first() -> None:
    fin_tool = Financial(statements())
    await run(tool(financial=fin_tool), **USER)
    assert len(fin_tool.calls) == 6
    assert {(c.ticker, c.statement_type) for c in fin_tool.calls} == {
        (t, s) for t in ("MSFT", "GOOGL", "AAPL") for s in ("income", "ratios")
    }
    assert all(
        c.providers == ["fmp"] and c.period == "annual" and c.years == 2 for c in fin_tool.calls
    )
    assert {tuple(c.metrics or ()) for c in fin_tool.calls} == {("Revenue",), ("OperatingMargin",)}


async def test_the_subject_is_profiled_once_and_its_profile_is_not_re_fetched_for_peers() -> None:
    profile = Profile()
    await run(tool(profile=profile), **USER)
    assert profile.calls == ["MSFT"]


async def test_when_fmp_cannot_serve_a_company_sec_xbrl_does_and_the_cell_says_so() -> None:
    table = statements()
    table[("GOOGL", "income", "fmp")] = QuotaExhaustedError("spent", tool="financial_data_api")
    table[("GOOGL", "income", "sec_xbrl")] = fin(
        "GOOGL", "income", [DEC25, DEC24], {"Revenue": ["402", "350"]}, provider="sec_xbrl"
    )
    fin_tool = Financial(table)
    out, d = await run(tool(financial=fin_tool), **USER)
    cell = next(c for c in d.rows[0].cells if c.ticker == "GOOGL")
    assert (cell.provider, cell.tier) == ("sec_xbrl", 1)
    assert str(cell.value) == "402"
    assert any("GOOGL (income): FMP did not serve this company" in x for x in d.disclosures)
    assert [
        c.providers for c in fin_tool.calls if c.ticker == "GOOGL" and c.statement_type == "income"
    ] == [["fmp"], ["sec_xbrl"]]
    assert out.status is ToolStatus.OK  # every cell still has a value


async def test_a_company_no_provider_serves_has_none_cells_with_reasons_and_is_partial() -> None:
    table = statements()
    for statement in ("income", "ratios"):
        table[("AAPL", statement, "fmp")] = QuotaExhaustedError("spent", tool="financial_data_api")
        table[("AAPL", statement, "sec_xbrl")] = ToolUnavailableError(
            "503", tool="financial_data_api"
        )
    out, d = await run(tool(financial=Financial(table)), **USER)
    cell = next(c for c in d.rows[0].cells if c.ticker == "AAPL")
    assert cell.value is None
    assert "QuotaExhaustedError: spent" in (cell.reason or "")
    assert next(r for r in d.rows[0].ranks if r.ticker == "AAPL").rank is None
    assert out.status is ToolStatus.PARTIAL
    assert {r.ticker: r.rank for r in d.rows[0].ranks if r.rank} == {"MSFT": 2, "GOOGL": 1}


async def test_a_requested_fiscal_year_compares_each_companys_own_label() -> None:
    _, d = await run(tool(), fiscal_year=2025, **USER)
    assert [str(c.value) for c in d.rows[0].cells] == ["281", "402", "416"]
    assert {c.fiscal_label for c in d.rows[0].cells} == {"FY2025"}


async def test_a_fiscal_year_a_company_lacks_is_a_reason_naming_what_it_has() -> None:
    _, d = await run(tool(), fiscal_year=2024, **USER)
    msft = d.rows[0].cells[0]
    assert msft.value is None
    assert msft.reason == "no period labelled FY2024 (has FY2026, FY2025)"


async def test_the_default_metric_set_is_used_when_none_are_requested() -> None:
    table = statements()
    t = tool(financial=Financial({}))  # nothing served: only the metric plan is under test
    out, d = await run(t, peers=["GOOGL"])
    assert [r.metric for r in d.rows] == [
        "Revenue",
        "NetIncome",
        "GrossMargin",
        "OperatingMargin",
        "NetMargin",
    ]
    assert table
    assert out.status is ToolStatus.PARTIAL


async def test_a_derived_metric_without_an_engine_is_listed_as_skipped_naming_the_dependency() -> (
    None
):
    out, d = await run(tool(), metrics=["Revenue", "RevenueGrowthYoY"], peers=["GOOGL", "AAPL"])
    [skipped] = d.skipped_metrics
    assert skipped.metric == "RevenueGrowthYoY"
    assert skipped.depends_on == "calculation_engine"
    assert [r.metric for r in d.rows] == ["Revenue"]
    assert d.calculation_engine_available is False
    assert out.status is ToolStatus.PARTIAL
    assert any("RevenueGrowthYoY not computed" in x for x in d.disclosures)


async def test_with_an_engine_a_growth_metric_is_computed_through_it_with_a_formula() -> None:
    out, d = await run(
        tool(calculator=Engine()), metrics=["RevenueGrowthYoY"], peers=["GOOGL", "AAPL"]
    )
    [row] = d.rows
    by = {c.ticker: c for c in row.cells}
    assert by["MSFT"].value == Decimal(331) / Decimal(281) - 1
    assert by["MSFT"].provider == "calculation_engine"
    assert by["MSFT"].derived
    assert (by["MSFT"].source_field or "").startswith("derived: growth(Revenue")
    assert d.calculation_engine_available is True
    assert d.skipped_metrics == ()
    assert row.notes
    assert "derived" in row.notes[0]
    assert out.status is ToolStatus.OK


async def test_only_metrics_t04_cannot_supply_is_a_data_quality_error() -> None:
    with pytest.raises(
        DataQualityError, match="none of the requested metrics can be fetched: Vibes"
    ):
        await run(tool(), metrics=["Vibes"], peers=["GOOGL"])


async def test_an_unknown_subject_propagates_entity_not_found_from_the_profile() -> None:
    profile = Profile(EntityNotFoundError("SEC lists no registrant", tool="company_profile"))
    with pytest.raises(EntityNotFoundError):
        await run(tool(profile=profile), **USER)


# ============================================================================ peer selection
async def test_without_named_peers_fmps_list_is_scored_and_the_rationale_is_in_the_result() -> None:
    fmp = FakeFmp([("ORCL", 4.2e11), ("AAPL", 4.8e12)], {"AAPL": 4.8e12, "ORCL": 4.2e11})
    table = statements()
    table[("ORCL", "income", "fmp")] = fin(
        "ORCL", "income", [FY26, FY25], {"Revenue": ["67", "57"]}
    )
    table[("ORCL", "ratios", "fmp")] = fin(
        "ORCL", "ratios", [FY26, FY25], {"OperatingMargin": ["0.3", "0.3"]}
    )
    out, d = await run(
        tool(fmp=fmp, financial=Financial(table)), num_peers=1, metrics=USER["metrics"]
    )
    assert d.selection is not None
    assert d.selection.method == "sic_market_cap"
    assert d.selection.selected == ("ORCL",)
    assert [c.ticker for c in d.selection.candidates] == ["ORCL", "AAPL"]
    assert d.selection.rationale[0].startswith(
        "ORCL: proposed by fmp_peers; SIC 7372 (exact match to 7372)"
    )
    assert d.selection.candidates[1].reason.startswith("different industry")
    assert out.confidence_penalty == 0.0


async def test_a_model_suggested_peer_costs_ten_points_of_confidence() -> None:
    fmp = FakeFmp(QuotaExhaustedError("spent", tool="company_profile"))
    table = statements()
    for statement, metric, vals in (
        ("income", "Revenue", ["67", "57"]),
        ("ratios", "OperatingMargin", ["0.3", "0.3"]),
    ):
        table[("ORCL", statement, "fmp")] = fin("ORCL", statement, [FY26, FY25], {metric: vals})  # type: ignore[arg-type]
    out, d = await run(
        tool(fmp=fmp, proposer=Proposer(proposals(("ORCL", "Oracle"))), financial=Financial(table)),
        num_peers=1,
        metrics=USER["metrics"],
    )
    assert d.selection is not None
    assert d.selection.method == "sic_market_cap_llm"
    assert out.confidence_penalty == pytest.approx(0.10)


async def test_a_failed_model_and_fmp_with_no_peer_left_ends_in_a_clear_error() -> None:
    fmp = FakeFmp(QuotaExhaustedError("spent", tool="company_profile"))
    with pytest.raises(DataQualityError, match="no peer could be selected for MSFT"):
        await run(
            tool(fmp=fmp, proposer=Proposer(LLMUnavailableError("503", provider="gemini"))),
            **{"metrics": ["Revenue"]},
        )


async def test_fewer_peers_than_requested_makes_the_call_partial() -> None:
    fmp = FakeFmp([("GOOGL", 4.2e12)], {"GOOGL": 4.2e12})
    out, d = await run(tool(fmp=fmp), num_peers=4, metrics=["Revenue"])
    assert d.selection is not None
    assert d.selection.selected == ("GOOGL",)
    assert out.status is ToolStatus.PARTIAL


async def test_a_named_peer_sec_rejects_is_partial_with_the_reason_recorded() -> None:
    out, d = await run(tool(), peers=["GOOGL", "PRIVATE"], metrics=["Revenue"])
    assert d.selection is not None
    assert d.selection.selected == ("GOOGL",)
    assert out.status is ToolStatus.PARTIAL
    private = next(c for c in d.selection.candidates if c.ticker == "PRIVATE")
    assert private.status == "rejected"
    assert "not in SEC's registry" in private.reason


async def test_naming_the_peers_wanted_is_complete_whatever_num_peers_says() -> None:
    out, _ = await run(tool(), num_peers=10, **USER)
    assert out.status is ToolStatus.OK


async def test_provenance_covers_the_profile_the_figures_and_each_peers_evidence() -> None:
    out, _ = await run(tool(), **USER)
    tools = {p.tool for p in out.provenance}
    assert "company_profile" in tools or "peer_comparison" in tools
    snippets = " ".join(p.snippet or "" for p in out.provenance)
    assert "GOOGL" in snippets
    assert "AAPL" in snippets
    assert len(out.provenance) == len(
        {(p.url, p.accession, p.as_of, p.snippet) for p in out.provenance}
    )


async def test_the_matrix_is_deterministic() -> None:
    first, _ = await run(tool(), **USER)
    second, _ = await run(tool(), **USER)
    assert first.data == second.data


# ============================================================================== segment mode
AMZN = """\
Information on reportable segments (in millions):
Year Ended December 31,
2023 | | 2024 | | 2025
North America
Net sales | $ | 352,828 | | | $ | 387,497 | | | $ | 426,305
Operating income | $ | 14,877 | | | $ | 24,967 | | | $ | 29,619
AWS
Net sales | $ | 90,757 | | | $ | 107,556 | | | $ | 128,725
Operating income | $ | 24,631 | | | $ | 39,834 | | | $ | 45,606
Consolidated
"""
MSFT = """\
(In millions)
Year Ended June 30, | | | 2026 | | | | 2025 | | | | 2024
Intelligent Cloud
Revenue | | $ | 137,791 | | | $ | 106,265 | | | $ | 87,464
Operating income | | $ | 56,972 | | | $ | 44,589 | | | $ | 37,813
"""
GOOGL = """\
The following table presents revenue and profit (in millions):
2023 | | 2024 | | 2025
Revenues:
Google Services | $ | 272,543 | | | $ | 304,930 | | | $ | 342,721
Google Cloud | 33,088 | | | 43,229 | | | 58,705
Total revenues | $ | 307,394
Operating income (loss):
Google Services | $ | 95,858 | | | $ | 121,263 | | | $ | 139,404
Google Cloud | 1,716 | | | 6,112 | | | 13,910
"""


def notes() -> dict[str, Any]:
    return {
        "AMZN": segment_filing("AMZN", AMZN),
        "MSFT": segment_filing("MSFT", MSFT, period=date(2026, 6, 30), fye="0630"),
        "GOOGL": segment_filing("GOOGL", GOOGL),
    }


SEGMENT = {"mode": "segment", "segment_group": "cloud_infrastructure", "ticker": ""}


async def test_segment_mode_compares_the_configured_segments_with_provenance() -> None:
    filings = Filings(notes())
    out, d = await run(tool(filings=filings), **SEGMENT)
    assert d.mode == "segment"
    assert d.subject is None
    assert d.selection is None
    assert d.segment is not None
    revenue = d.rows[0]
    assert revenue.metric == "SegmentRevenue"
    by = {c.ticker: c for c in revenue.cells}
    assert str(by["AMZN"].value) == "128725000000"
    assert str(by["MSFT"].value) == "137791000000"
    assert str(by["GOOGL"].value) == "58705000000"
    assert by["GOOGL"].currency == "USD"
    assert {r.ticker: r.rank for r in revenue.ranks} == {"AMZN": 2, "MSFT": 1, "GOOGL": 3}
    for cell in revenue.cells:
        assert cell.provider == "sec_filing_search"
        assert cell.tier == 1
        assert cell.accession
        assert cell.url
        assert (cell.source_field or "").startswith("10-K segment note:")
    assert [(c.ticker, c.section, c.filing_type) for c in filings.calls] == [
        ("AMZN", "segment_note", "10-K"),
        ("MSFT", "segment_note", "10-K"),
        ("GOOGL", "segment_note", "10-K"),
    ] or len(filings.calls) == 3
    assert len(out.provenance) == 3
    assert all(p.accession for p in out.provenance)


async def test_a_proxy_member_is_marked_on_its_cells_and_the_comparison_is_not_like_for_like() -> (
    None
):
    """Acceptance (segment mode): comparability caveats are rendered, not buried."""
    out, d = await run(tool(filings=Filings(notes())), **SEGMENT)
    assert d.segment is not None
    assert d.segment.like_for_like is False
    assert out.status is ToolStatus.PARTIAL
    msft = next(c for c in d.rows[0].cells if c.ticker == "MSFT")
    assert msft.comparability == "proxy"
    assert "Azure is NOT separately disclosed" in (msft.reason or "")
    assert (
        next(c for c in d.rows[0].cells if c.ticker == "AMZN").comparability == "reported_segment"
    )
    text = "\n".join(d.segment.caveats)
    assert "Group: Segment boundaries are each company's own" in text
    assert "MSFT (Intelligent Cloud; PROXY - not the business itself):" in text
    assert "AMZN (AWS; reported segment):" in text
    assert "Google Cloud is a reported segment" in text
    assert "not a like-for-like comparison" in " ".join(d.disclosures)
    assert d.segment.market_share.startswith("not computed: market share needs a cited third-party")


async def test_segment_periods_that_end_months_apart_are_flagged_misaligned() -> None:
    _, d = await run(tool(filings=Filings(notes())), **SEGMENT)
    assert d.alignment.status == "misaligned"
    assert {c.ticker: c.gap_days_vs_subject for c in d.alignment.companies}["MSFT"] == 181


async def test_the_prior_year_is_kept_on_each_member_for_the_engine() -> None:
    _, d = await run(tool(filings=Filings(notes())), **SEGMENT)
    assert d.segment is not None
    by = {m.ticker: m for m in d.segment.members}
    assert str(by["AMZN"].revenue_prior) == "107556000000"
    assert by["MSFT"].fiscal_year == 2026
    assert str(by["MSFT"].operating_income_prior) == "44589000000"
    assert by["GOOGL"].origin is not None
    assert by["GOOGL"].origin.accession == "0000000001-26-000001"


async def test_an_unreadable_member_is_unavailable_and_the_others_still_compared() -> None:
    table = notes()
    table["AMZN"] = ToolUnavailableError("SEC 503", tool="sec_filing_search")
    _, d = await run(tool(filings=Filings(table)), **SEGMENT)
    assert d.segment is not None
    by = {m.ticker: m for m in d.segment.members}
    assert by["AMZN"].status == "unavailable"
    assert "ToolUnavailableError: SEC 503" in (by["AMZN"].detail or "")
    amzn = next(c for c in d.rows[0].cells if c.ticker == "AMZN")
    assert amzn.value is None
    assert "segment figures unavailable" in (amzn.reason or "")
    assert {r.ticker: r.rank for r in d.rows[0].ranks if r.rank} == {"MSFT": 1, "GOOGL": 2}
    assert any("AMZN (AWS) could not be read" in x for x in d.disclosures)


async def test_a_layout_the_parser_does_not_understand_is_unavailable_with_what_was_not_found() -> (
    None
):
    table = notes()
    table["GOOGL"] = segment_filing("GOOGL", "A note with no table at all.")
    _, d = await run(tool(filings=Filings(table)), **SEGMENT)
    assert d.segment is not None
    googl = next(m for m in d.segment.members if m.ticker == "GOOGL")
    assert googl.status == "unavailable"
    assert "SegmentParseError" in (googl.detail or "")
    assert "no heading 'Revenues:'" in (googl.detail or "")


async def test_a_filing_with_no_segment_section_says_what_t01_noted() -> None:
    bare = segment_filing("AMZN", "x").model_copy(
        update={"section": None, "notes": ("No segment note could be located in this filing.",)}
    )
    table = notes() | {"AMZN": bare}
    _, d = await run(tool(filings=Filings(table)), **SEGMENT)
    assert d.segment is not None
    assert "No segment note could be located" in (
        next(m for m in d.segment.members if m.ticker == "AMZN").detail or ""
    )


async def test_a_filing_with_no_period_of_report_cannot_be_dated_so_it_is_unavailable() -> None:
    table = notes() | {"AMZN": segment_filing("AMZN", AMZN, period=None)}
    _, d = await run(tool(filings=Filings(table)), **SEGMENT)
    assert d.segment is not None
    assert "no period-of-report date" in (
        next(m for m in d.segment.members if m.ticker == "AMZN").detail or ""
    )


async def test_segment_operating_margin_needs_the_engine_and_is_skipped_without_one() -> None:
    out, d = await run(
        tool(filings=Filings(notes())),
        metrics=["SegmentRevenue", "SegmentOperatingMargin"],
        **SEGMENT,
    )
    assert [s.metric for s in d.skipped_metrics] == ["SegmentOperatingMargin"]
    assert [r.metric for r in d.rows] == ["SegmentRevenue"]
    assert out.status is ToolStatus.PARTIAL


async def test_with_an_engine_the_segment_margin_and_growth_are_computed() -> None:
    _, d = await run(
        tool(filings=Filings(notes()), calculator=Engine()),
        metrics=["SegmentOperatingMargin", "SegmentRevenueGrowthYoY"],
        **SEGMENT,
    )
    margin, growth = d.rows
    by = {c.ticker: c for c in margin.cells}
    assert by["AMZN"].value == Decimal("45606") / Decimal("128725")
    assert by["AMZN"].derived
    assert by["MSFT"].comparability == "proxy"
    assert {c.ticker: c.value for c in growth.cells}["GOOGL"] == Decimal("58705") / Decimal(
        "43229"
    ) - 1


async def test_an_unconfigured_segment_group_is_a_schema_error_listing_the_configured_ones() -> (
    None
):
    with pytest.raises(
        SchemaValidationError, match="not configured; available: cloud_infrastructure"
    ):
        await run(tool(), mode="segment", segment_group="widgets", ticker="")


async def test_a_metric_segment_mode_does_not_know_is_refused() -> None:
    with pytest.raises(SchemaValidationError, match="segment mode supports SegmentRevenue"):
        await run(tool(filings=Filings(notes())), metrics=["Revenue"], **SEGMENT)


# ================================================================================== arguments
@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"mode": "company", "ticker": ""}, "ticker is required in company mode"),
        ({"mode": "segment"}, "segment_group is required in segment mode"),
        ({"ticker": "MSFT", "peers": ["msft"]}, "must not include the subject"),
        ({"ticker": "MSFT", "peers": [" ", ""]}, "peers is empty"),
        ({"ticker": "MSFT", "num_peers": 0}, "greater than or equal to 1"),
        ({"ticker": "MSFT", "num_peers": 11}, "less than or equal to 10"),
        ({"ticker": "MSFT", "fiscal_year": 1800}, "greater than or equal to 1990"),
    ],
)
def test_argument_validation(args: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        PeerComparisonArgs.model_validate(args)


def test_tickers_and_peers_are_normalised_and_deduplicated() -> None:
    a = PeerComparisonArgs.model_validate({"ticker": " msft ", "peers": ["aapl", "AAPL", " googl"]})
    assert a.ticker == "MSFT"
    assert a.peers == ["AAPL", "GOOGL"]


async def test_the_wrong_argument_type_is_refused() -> None:
    with pytest.raises(TypeError, match="PeerComparisonArgs"):
        await tool().run(object())  # type: ignore[arg-type]


def test_the_tool_declares_no_executor_charge_and_the_challenge_4_unlock() -> None:
    spec = PeerComparisonTool.default_spec()
    assert spec.provider is None
    assert spec.cost_requests == 0
    assert spec.cost_credits == 0
    assert spec.cache_class == "peer_comparison"
    assert spec.unlock_after_challenge == 4
    assert spec.timeout_s == 60.0
    assert spec.fallbacks == ("company_profile", "financial_data_api", "vector_db_search")


async def test_create_wires_the_production_tools_and_aclose_closes_what_it_built() -> None:
    import httpx

    from tests.component.profile_support import profile_settings

    built = PeerComparisonTool.create(profile_settings(), router=object())
    assert built._proposer is not None
    assert built._fmp is not None
    assert len(built._closers) == 2
    http = built._closers[0]
    await built.aclose()
    assert isinstance(http, httpx.AsyncClient)
    assert http.is_closed
    async with httpx.AsyncClient() as shared:
        borrowed = PeerComparisonTool.create(profile_settings(), http=shared)
        assert borrowed._proposer is None
        assert len(borrowed._closers) == 1
        await borrowed.aclose()
        assert not shared.is_closed
