"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from ara.errors import (
    ConfigError,
    EntityNotFoundError,
    QuotaExhaustedError,
    ToolAuthError,
)
from ara.models.enums import FiscalConvention, ToolStatus
from tests.component.fin_support import make_rig, replay, run, typed
from tests.component.test_fin_tool_support import (
    ALL_THREE,
    MSFT_INCOME,
    PARITY_CASES,
    fetch,
    points,
)
from tests.fixtures.tools import FakeClock, FakeSleeper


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
