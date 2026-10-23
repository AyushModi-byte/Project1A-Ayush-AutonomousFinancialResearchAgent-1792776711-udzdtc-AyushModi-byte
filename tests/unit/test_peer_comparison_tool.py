"""``peer_comparison`` orchestration: both modes, every degradation, and what each costs (P13).

T08, T04 and T01 are scripted doubles returning the *real* result models (``peer_support``); FMP
and SEC peer discovery are the doubles of ``test_peer_candidates``. What the real services return is
replayed in ``tests/component/test_peer_comparison_component.py``.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from ara.errors import (
    DataQualityError,
    EntityNotFoundError,
    LLMUnavailableError,
    QuotaExhaustedError,
    ToolUnavailableError,
)
from ara.models.enums import ToolStatus
from tests.unit.peer_support import fin
from tests.unit.test_peer_candidates import FakeFmp, Proposer, proposals
from tests.unit.test_peer_comparison_tool_support import (
    DEC24,
    DEC25,
    FY25,
    FY26,
    USER,
    Engine,
    Financial,
    Profile,
    run,
    statements,
    tool,
)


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
