"""Component tests for ``financial_data_api`` against real recorded provider traffic (P08).

Every response replayed here is what FMP, SEC EDGAR, Yahoo Finance or Alpha Vantage actually sent
(``scripts/record_fin_cassettes.py``, recorded 2026-10-05). The expected values - MSFT's FY2026
revenue, which providers disagree about which metric - are therefore *observations of real data*.

The parity tests follow the P08 prompt to the letter: **differences are reported, not asserted
equal.** They assert that the report is well-formed and that the *known* divergences (depreciation
definitions, EBITDA, one restated NVIDIA year, EPS rounding) are exactly what shows up - so a
reconciliation that silently stopped finding them, or started inventing new ones, fails here.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal

import pytest

from ara.errors import (
    ConfigError,
    EntityNotFoundError,
    QuotaExhaustedError,
    ToolAuthError,
)
from ara.models.enums import DocType, FiscalConvention, Scale, ToolStatus, Unit
from tests.component.fin_support import REGISTRY, make_rig, replay, run, typed
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.fin_models import DataPoint, FinancialData

ALL_THREE = ["fmp", "sec_xbrl", "yahoo"]
MSFT_INCOME = ["fmp__MSFT__income__A", "yahoo__MSFT__income__A", "sec_xbrl__MSFT"]


async def fetch(
    cassettes: list[str],
    clock: FakeClock,
    sleeper: FakeSleeper,
    **args: object,
) -> tuple[FinancialData, object]:
    """Run the tool over ``cassettes``; return its typed data and the raw ToolResult."""
    with replay(*cassettes):
        async with make_rig(clock, sleeper) as rig:
            result = await run(rig.tool, **args)
    return typed(result), result


def points(data: FinancialData, metric: str, provider: str) -> dict[date, DataPoint]:
    return {
        p.period_end: p for p in data.datapoints if p.metric == metric and p.provider == provider
    }


# =========================================================================== acceptance (P08)
async def test_msft_annual_income_five_years_in_canonical_form_from_three_providers(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """The prompt's acceptance criterion: 5y of MSFT income, canonical, with >=2 providers."""
    data, result = await fetch(
        MSFT_INCOME,
        fake_clock,
        fake_sleeper,
        ticker="MSFT",
        statement_type="income",
        period="annual",
        years=5,
        providers=ALL_THREE,
    )
    assert data.company.ticker == "MSFT"
    assert data.company.cik == "0000789019"
    assert [p.period.fiscal_label for p in data.periods] == [
        "FY2026",
        "FY2025",
        "FY2024",
        "FY2023",
        "FY2022",
    ]
    assert all(p.period.convention is FiscalConvention.FISCAL_JUL_JUN for p in data.periods)
    assert data.periods[0].period.end == date(2026, 6, 30)

    # Canonical form: every point has a canonical name, base units, a currency where one applies,
    # the provider, and the provider's own field - and nothing is left scaled.
    names = {p.metric for p in data.datapoints}
    assert {"Revenue", "NetIncome", "OperatingIncome", "EPSDiluted", "GrossProfit"} <= names
    for point in data.datapoints:
        assert point.quantity.scale is Scale.UNITS
        assert point.source_field
        assert point.provider in ALL_THREE
        if point.quantity.unit in {Unit.CURRENCY, Unit.PER_SHARE}:
            assert point.quantity.currency == "USD"
    revenue = points(data, "Revenue", "fmp")
    assert revenue[date(2026, 6, 30)].quantity.value == Decimal("331839000000")

    # Provenance from at least two providers, per provider and per SEC filing.
    reports = {r.provider: r for r in data.providers}
    assert {r.provider for r in data.providers if r.status in {"ok", "partial"}} == set(ALL_THREE)
    provenance = result.provenance  # type: ignore[attr-defined]
    assert {p.doc_type for p in provenance} == {DocType.XBRL_FACTS, DocType.FINANCIAL_STATEMENT}
    assert {p.tier for p in provenance} == {1, 2}
    assert all(p.url or p.accession for p in provenance)
    assert any(p.accession == "0001193125-26-323660" for p in provenance)
    assert reports["sec_xbrl"].tier == 1
    assert reports["yahoo"].official is False

    # Every datapoint is traceable: SEC points name their filing.
    sec = [p for p in data.datapoints if p.provider == "sec_xbrl"]
    assert sec
    assert all(p.accession and p.filed for p in sec)


async def test_the_discrepancy_report_works_and_finds_the_real_divergences(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _ = await fetch(
        MSFT_INCOME,
        fake_clock,
        fake_sleeper,
        ticker="MSFT",
        statement_type="income",
        period="annual",
        years=5,
        providers=ALL_THREE,
    )
    report = {(d.metric, d.fiscal_label): d for d in data.reconciliation}
    assert len(report) > 60
    # The core lines agree to the dollar across all three providers, for all five years.
    for metric in ("Revenue", "NetIncome", "OperatingIncome", "GrossProfit", "IncomeTaxExpense"):
        for label in ("FY2026", "FY2025", "FY2024", "FY2023", "FY2022"):
            row = report[(metric, label)]
            assert row.status == "match", (metric, label, row.max_diff_pct)
            assert row.max_diff_pct is not None
            assert row.max_diff_pct < Decimal("0.5")
            assert row.reference_provider == "sec_xbrl", "the filing is the reference"
    # The real divergence: FMP's depreciation and amortisation differs from Yahoo's.
    da = report[("DepreciationAndAmortization", "FY2025")]
    assert da.status == "flagged"
    assert da.max_diff_pct is not None
    assert da.max_diff_pct > Decimal(5)
    assert {v.provider for v in da.values} >= {"fmp", "yahoo"}
    # EBITDA is provider-defined, so its difference is a definition, not a dispute.
    assert report[("EBITDA", "FY2025")].status == "not_comparable"


async def test_the_result_survives_the_pipelines_own_revalidation(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """The executor validates ``data`` against the output model and re-reads cached copies."""
    data, result = await fetch(
        ["fmp__MSFT__income__A"],
        fake_clock,
        fake_sleeper,
        ticker="MSFT",
        statement_type="income",
        period="annual",
        years=5,
    )
    assert FinancialData.model_validate(result.data) == data  # type: ignore[attr-defined]
    assert result.status is ToolStatus.OK  # type: ignore[attr-defined]


# =========================================================================== parity, per company
KNOWN_DIVERGENCES: dict[str, set[str]] = {
    # metrics whose cross-provider differences are real and understood (see docs/tools)
    "MSFT": {"DepreciationAndAmortization", "EBITDA"},
    "AAPL": {"EBITDA"},
    "NVDA": {"EPSBasic", "EPSDiluted", "OperatingExpenses", "OperatingIncome"},
    "PLTR": {"EBITDA", "EPSBasic", "EPSDiluted"},
}
PARITY_CASES = {
    "MSFT": (MSFT_INCOME, ALL_THREE),
    "AAPL": (["fmp__AAPL__income__A", "yahoo__AAPL__income__A"], ["fmp", "yahoo"]),
    "NVDA": (["fmp__NVDA__income__A", "yahoo__NVDA__income__A"], ["fmp", "yahoo"]),
    "PLTR": (
        [
            "fmp__PLTR__income__A",
            "yahoo__PLTR__income__A",
            "sec_filing_search/PLTR_facts",
            REGISTRY,
        ],
        ALL_THREE,
    ),
}


@pytest.mark.parametrize("ticker", list(PARITY_CASES))
async def test_providers_agree_on_nearly_everything_and_the_differences_are_the_known_ones(
    ticker: str, fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Differences are reported, not asserted equal; the report must contain the real ones only."""
    cassettes, providers = PARITY_CASES[ticker]
    data, _ = await fetch(
        cassettes,
        fake_clock,
        fake_sleeper,
        ticker=ticker,
        statement_type="income",
        period="annual",
        years=5,
        providers=providers,
    )
    counts = Counter(row.status for row in data.reconciliation)
    comparable = sum(counts.values())
    assert comparable >= 60
    assert counts["match"] / comparable >= 0.9, dict(counts)
    assert counts["scale_mismatch"] == 0, "no provider is off by a factor of 1,000"
    assert counts["sign_mismatch"] == 0, "income-statement signs agree"
    differing = {row.metric for row in data.reconciliation if row.status != "match"}
    assert differing <= KNOWN_DIVERGENCES[ticker], differing - KNOWN_DIVERGENCES[ticker]
    assert differing, "the real divergences must still be reported, not smoothed away"


async def test_nvidias_restated_fiscal_2023_operating_income_is_flagged_not_averaged(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real: FMP says 4.224B, Yahoo 5.577B (32% apart). Both values are shown; neither is chosen."""
    cassettes, providers = PARITY_CASES["NVDA"]
    data, _ = await fetch(
        cassettes,
        fake_clock,
        fake_sleeper,
        ticker="NVDA",
        statement_type="income",
        period="annual",
        years=5,
        providers=providers,
    )
    (row,) = [
        r
        for r in data.reconciliation
        if r.metric == "OperatingIncome" and r.fiscal_label == "FY2023"
    ]
    assert row.status == "flagged"
    assert row.max_diff_pct is not None
    assert Decimal(30) < row.max_diff_pct < Decimal(35)
    assert {v.provider: v.value for v in row.values} == {
        "fmp": Decimal("4224000000"),
        "yahoo": Decimal("5577000000.0"),
    }


async def test_a_real_eps_difference_is_rounding_in_the_source_not_a_unit_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """PLTR FY2023 basic EPS: XBRL 0.10 (rounded), FMP 0.0977, Yahoo 0.100146 - all within 5%."""
    cassettes, providers = PARITY_CASES["PLTR"]
    data, _ = await fetch(
        cassettes,
        fake_clock,
        fake_sleeper,
        ticker="PLTR",
        statement_type="income",
        period="annual",
        years=5,
        providers=providers,
    )
    (row,) = [
        r for r in data.reconciliation if r.metric == "EPSBasic" and r.fiscal_label == "FY2023"
    ]
    assert row.status == "minor"
    assert row.max_diff_pct is not None
    assert row.max_diff_pct < Decimal(5)


# =========================================================================== units and scale (real)
async def test_yahoos_display_scales_differ_by_company_but_the_base_values_all_agree_with_fmp(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real variants: Palantir's smaller lines display in *millions*, Microsoft's in *billions*.

    Whatever the display scale, the normalised value must be the same base-unit number FMP reports.
    """
    seen: set[Scale | None] = set()
    for ticker in ("MSFT", "NVDA", "PLTR"):
        cassettes, providers = PARITY_CASES[ticker]
        data, _ = await fetch(
            cassettes,
            fake_clock,
            fake_sleeper,
            ticker=ticker,
            statement_type="income",
            period="annual",
            years=5,
            providers=providers,
        )
        fmp = {(p.metric, p.period_end): p for p in data.datapoints if p.provider == "fmp"}
        for point in (p for p in data.datapoints if p.provider == "yahoo" and p.gaap):
            seen.add(point.reported_scale)
            twin = fmp.get((point.metric, point.period_end))
            if twin is None or twin.quantity.value == 0:
                continue
            relative = abs(point.quantity.value - twin.quantity.value) / abs(twin.quantity.value)
            if point.metric not in KNOWN_DIVERGENCES[ticker]:
                assert relative < Decimal("0.05"), (ticker, point.metric, relative)
    assert {Scale.BILLIONS, Scale.MILLIONS, None} <= seen


async def test_palantirs_figures_are_base_units_even_though_its_10k_prints_thousands(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Palantir's filing says '(in thousands) 4,475,446'; all three providers say 4,475,446,000."""
    cassettes, providers = PARITY_CASES["PLTR"]
    data, _ = await fetch(
        cassettes,
        fake_clock,
        fake_sleeper,
        ticker="PLTR",
        statement_type="income",
        period="annual",
        years=5,
        providers=providers,
    )
    values = {
        provider: points(data, "Revenue", provider)[date(2025, 12, 31)].quantity.value
        for provider in ALL_THREE
    }
    assert values["fmp"] == values["sec_xbrl"] == Decimal("4475446000")
    assert values["yahoo"] == Decimal("4475446000.0")


async def test_ratios_are_fractions_whichever_provider_supplied_them_and_agree(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """FMP's published margins and ARA-1's derived ones (XBRL, Yahoo) share a unit and value."""
    data, _ = await fetch(
        ["fmp__MSFT__ratios__A", "yahoo__MSFT__ratios__A", "sec_xbrl__MSFT"],
        fake_clock,
        fake_sleeper,
        ticker="MSFT",
        statement_type="ratios",
        period="annual",
        years=5,
        providers=ALL_THREE,
    )
    assert all(p.quantity.unit is Unit.RATIO for p in data.datapoints)
    assert all(p.quantity.currency is None for p in data.datapoints)
    derived = {p.provider for p in data.datapoints if p.derived}
    assert derived == {"sec_xbrl", "yahoo"}, "FMP publishes its own; the others are computed"
    margin = {r.fiscal_label: r for r in data.reconciliation if r.metric == "GrossMargin"}
    assert set(margin) == {"FY2026", "FY2025", "FY2024", "FY2023", "FY2022"}
    assert all(r.status == "match" for r in margin.values())
    assert all(p.quantity.value < 1 for p in data.datapoints if p.metric == "GrossMargin")
    assert all(p.source_field.startswith("derived:") for p in data.datapoints if p.derived), (
        "a computed ratio always names its formula"
    )


async def test_cash_outflow_signs_are_canonical_across_providers(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """FMP and Yahoo say capex is negative; the canonical value is positive for both."""
    data, _ = await fetch(
        ["fmp__MSFT__cashflow__A", "yahoo__MSFT__cashflow__A"],
        fake_clock,
        fake_sleeper,
        ticker="MSFT",
        statement_type="cashflow",
        period="annual",
        years=5,
        providers=["fmp", "yahoo"],
    )
    for metric in ("CapitalExpenditure", "DividendsPaid", "StockRepurchased"):
        assert all(p.quantity.value > 0 for p in data.datapoints if p.metric == metric)
    assert Counter(r.status for r in data.reconciliation) == {"match": len(data.reconciliation)}
    assert not any(r.status == "sign_mismatch" for r in data.reconciliation)


# =========================================================================== periods
async def test_apples_52_53_week_year_is_aligned_across_providers_with_the_snapped_date_kept(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    cassettes, providers = PARITY_CASES["AAPL"]
    data, _ = await fetch(
        cassettes,
        fake_clock,
        fake_sleeper,
        ticker="AAPL",
        statement_type="income",
        period="annual",
        years=5,
        providers=providers,
    )
    latest = data.periods[0]
    assert latest.period.end == date(2025, 9, 27), "FMP's exact fiscal date, not Yahoo's 30 Sep"
    assert latest.period.fiscal_label == "FY2025"
    assert latest.period.convention is FiscalConvention.FISCAL_52_53_WEEK
    assert latest.period.convention_note is not None
    assert "September" in latest.period.convention_note
    yahoo = points(data, "Revenue", "yahoo")[date(2025, 9, 27)]
    assert yahoo.reported_period_end == date(2025, 9, 30)
    assert len(data.periods) == 5, "no period was duplicated by the date difference"


async def test_nvidias_january_year_is_labelled_by_the_year_it_ends_in(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    cassettes, providers = PARITY_CASES["NVDA"]
    data, _ = await fetch(
        cassettes,
        fake_clock,
        fake_sleeper,
        ticker="NVDA",
        statement_type="income",
        period="annual",
        years=5,
        providers=providers,
    )
    assert data.periods[0].period.end == date(2026, 1, 25)
    assert data.periods[0].period.fiscal_label == "FY2026"
    assert "January" in (data.periods[0].period.convention_note or "")


async def test_a_calendar_year_filer_is_recognised(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    cassettes, providers = PARITY_CASES["PLTR"]
    data, _ = await fetch(
        cassettes,
        fake_clock,
        fake_sleeper,
        ticker="PLTR",
        statement_type="income",
        period="annual",
        years=5,
        providers=providers,
    )
    assert all(p.period.convention is FiscalConvention.CALENDAR_JAN_DEC for p in data.periods)
    assert all(p.period.convention_note is None for p in data.periods)


async def test_quarterly_data_is_aligned_and_the_missing_sec_q4_flow_is_disclosed(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result = await fetch(
        [
            "fmp__MSFT__income__Q",
            "yahoo__MSFT__income__Q",
            "sec_xbrl__MSFT",
            "sec_filing_search/MSFT",
        ],
        fake_clock,
        fake_sleeper,
        ticker="MSFT",
        statement_type="income",
        period="quarterly",
        years=2,
        providers=ALL_THREE,
    )
    labels = [p.period.fiscal_label for p in data.periods]
    assert labels[:4] == ["FY2026Q4", "FY2026Q3", "FY2026Q2", "FY2026Q1"]
    assert "sec_xbrl: FY2026Q4" in data.missing_periods, "XBRL has no fiscal Q4 flow"
    assert any("no fiscal Q4 flow figures" in note for note in data.notes)
    reports = {r.provider: r for r in data.providers}
    assert reports["fmp"].limited_by is not None
    assert "at most 5" in reports["fmp"].limited_by
    assert result.status is ToolStatus.PARTIAL  # type: ignore[attr-defined]
    q3 = [r for r in data.reconciliation if r.metric == "Revenue" and r.fiscal_label == "FY2026Q3"]
    assert q3
    assert q3[0].status == "match"


# =========================================================================== partial and failing
async def test_a_limited_provider_makes_the_result_partial_and_says_why(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result = await fetch(
        MSFT_INCOME,
        fake_clock,
        fake_sleeper,
        ticker="MSFT",
        statement_type="income",
        period="annual",
        years=5,
        providers=ALL_THREE,
    )
    yahoo = {r.provider: r for r in data.providers}["yahoo"]
    assert yahoo.status == "partial"
    assert yahoo.periods_returned == 4
    assert yahoo.limited_by is not None
    assert data.missing_periods == ("yahoo: FY2022",)
    assert result.status is ToolStatus.PARTIAL  # type: ignore[attr-defined]


async def test_a_metric_filter_returns_only_those_metrics(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _ = await fetch(
        ["fmp__MSFT__income__A"],
        fake_clock,
        fake_sleeper,
        ticker="MSFT",
        statement_type="income",
        period="annual",
        years=5,
        metrics=["Revenue", "NetIncome"],
    )
    assert {p.metric for p in data.datapoints} == {"Revenue", "NetIncome"}
    assert len(data.datapoints) == 10


async def test_an_empty_metrics_list_means_every_metric_not_none(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _ = await fetch(
        ["fmp__MSFT__income__A"],
        fake_clock,
        fake_sleeper,
        ticker="MSFT",
        statement_type="income",
        period="annual",
        years=5,
        metrics=[],
    )
    assert len(data.datapoints) > 10


async def test_an_unknown_ticker_raises_entity_not_found_when_every_provider_says_so(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """FMP: 402. Yahoo: an empty 200. SEC: not in the registry. Three dialects, one typed error."""
    with replay("fmp__ZZZZ__income__A", "yahoo__ZZZZ__income__A", "sec_xbrl__MSFT"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            with pytest.raises(EntityNotFoundError) as caught:
                await run(
                    rig.tool,
                    ticker="ZZZZ",
                    statement_type="income",
                    period="annual",
                    years=5,
                    providers=["fmp", "yahoo", "sec_xbrl"],
                )
    assert "FMP" in str(caught.value), "the first provider's own error is the one raised"


async def test_one_providers_failure_does_not_lose_the_others_answers(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """FMP rejects the key (real recorded 401); SEC's filing data is still delivered."""
    with replay("fmp__badkey__MSFT__income__A", "sec_xbrl__MSFT"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            result = await run(
                rig.tool,
                ticker="MSFT",
                statement_type="income",
                period="annual",
                years=5,
                providers=["fmp", "sec_xbrl"],
            )
    data = typed(result)
    by_provider = {r.provider: r for r in data.providers}
    assert result.status is ToolStatus.PARTIAL
    assert by_provider["fmp"].status == "error"
    assert by_provider["fmp"].error_class == "permanent"
    assert "rejected the credentials" in (by_provider["fmp"].error or "")
    assert "test-fmp-key" not in (by_provider["fmp"].error or "")
    assert by_provider["sec_xbrl"].status == "ok"
    assert {p.provider for p in data.datapoints} == {"sec_xbrl"}
    assert data.reconciliation == (), "nothing to compare once one provider is gone"


async def test_a_spent_fmp_allowance_is_skipped_and_the_sec_data_still_arrives(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Quota exhausted -> the chain skips FMP (typed QUOTA) and carries on with the next member."""
    with replay("sec_xbrl__MSFT") as played:
        async with make_rig(fake_clock, fake_sleeper) as rig:
            rig.governor.consume("fmp", requests=250)
            result = await run(
                rig.tool,
                ticker="MSFT",
                statement_type="income",
                period="annual",
                years=5,
                providers=["fmp", "sec_xbrl"],
            )
    data = typed(result)
    by_provider = {r.provider: r for r in data.providers}
    assert by_provider["fmp"].status == "error"
    assert by_provider["fmp"].error_class == "quota"
    assert by_provider["sec_xbrl"].status == "ok"
    assert not any("financialmodelingprep" in str(r.url) for r in played.requests), "no FMP request"
    assert result.status is ToolStatus.PARTIAL


async def test_fmp_alone_with_a_spent_allowance_raises_the_quota_error_for_the_chain(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__income__A") as played:
        async with make_rig(fake_clock, fake_sleeper) as rig:
            rig.governor.consume("fmp", requests=250)
            with pytest.raises(QuotaExhaustedError):
                await run(
                    rig.tool,
                    ticker="MSFT",
                    statement_type="income",
                    period="annual",
                    years=5,
                )
    assert played.requests == []


async def test_an_xbrl_only_call_does_not_spend_the_fmp_allowance(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Why metering is per adapter: billing FMP at the executor would charge for an SEC call."""
    with replay("sec_xbrl__MSFT"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            await run(
                rig.tool,
                ticker="MSFT",
                statement_type="income",
                period="annual",
                years=5,
                providers=["sec_xbrl"],
            )
            assert rig.governor.store.used("fmp", "requests", "day") == 0


async def test_an_invalid_fmp_key_is_a_permanent_auth_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__badkey__MSFT__income__A"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            with pytest.raises(ToolAuthError):
                await run(
                    rig.tool, ticker="MSFT", statement_type="income", period="annual", years=5
                )


# =========================================================================== the fallback adapters
async def test_alpha_vantage_runs_through_the_tool_with_the_demo_key_for_ibm(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _ = await fetch(
        ["alphavantage__IBM__income__A"],
        fake_clock,
        fake_sleeper,
        ticker="IBM",
        statement_type="income",
        period="annual",
        years=5,
        providers=["alphavantage"],
    )
    assert data.providers[0].provider == "alphavantage"
    assert data.providers[0].tier == 2
    assert data.periods[0].period.fiscal_label == "FY2025"
    assert points(data, "Revenue", "alphavantage")[date(2025, 12, 31)].quantity.value == Decimal(
        "67536000000"
    )


async def test_alpha_vantage_ratios_cost_two_requests_from_the_daily_allowance(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("alphavantage__IBM__income__A", "alphavantage__IBM__balance__A"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            result = await run(
                rig.tool,
                ticker="IBM",
                statement_type="ratios",
                period="annual",
                years=5,
                providers=["alphavantage"],
            )
            used = rig.governor.store.used("alphavantage", "requests", "day")
    assert used == 2
    assert {p.metric for p in typed(result).datapoints} <= {
        "GrossMargin",
        "OperatingMargin",
        "NetMargin",
        "CurrentRatio",
    }


async def test_alpha_vantage_is_skipped_with_a_config_error_while_it_ships_disabled(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("alphavantage__IBM__income__A"):
        async with make_rig(fake_clock, fake_sleeper, enable_alphavantage=False) as rig:
            with pytest.raises(ConfigError, match="disabled"):
                await run(
                    rig.tool,
                    ticker="IBM",
                    statement_type="income",
                    period="annual",
                    years=5,
                    providers=["alphavantage"],
                )


async def test_every_request_the_tool_makes_identifies_itself(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """FMP, Yahoo and SEC all see the descriptive ARA-1 User-Agent with a contact address."""
    with replay(*MSFT_INCOME) as played:
        async with make_rig(fake_clock, fake_sleeper) as rig:
            await run(
                rig.tool,
                ticker="MSFT",
                statement_type="income",
                period="annual",
                years=5,
                providers=ALL_THREE,
            )
    assert len(played.requests) == 4, "FMP, Yahoo, SEC's ticker file, SEC's companyfacts"
    for request in played.requests:
        agent = request.headers["user-agent"]
        assert agent.startswith("ARA-1"), (request.url, agent)
        assert "ara1-tests@example.com" in agent, "SEC requires a contact address"
