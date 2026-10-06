"""``peer_comparison`` end to end over recorded SEC and FMP traffic (P13).

Real recordings: the SEC registry, submissions, 10-Ks and DEF-14A-free paths of P07, the FMP
profile and XBRL share counts of P12, and what P13 added (FMP's peer list, batch market caps and
statements, the SEC submissions of each candidate, and the 10-Ks of Amazon and Alphabet), all
recorded 2026-10-06. What the numbers *are* is whatever those sources said that day; what is
asserted is what the tool does with them: choose, align, rank, flag, cite.

* **selection_MSFT** - FMP's peer list for Microsoft, scored on SEC-reported SIC and market cap.
* **matrix_MSFT** - Microsoft (June year end), Alphabet (December) and Apple (September): the
  fiscal-misalignment case, through the executor.
* **segment_cloud** - AWS, Microsoft's Intelligent Cloud (a proxy for Azure) and Google Cloud, read
  from the real 10-K segment notes.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from ara.models.enums import ToolStatus, Unit
from tests.component.peer_support import MATRIX, SEGMENT, SELECTION, make_rig, replay
from tests.fixtures.tools import FakeSleeper
from tools.peer_choose import choose_peers
from tools.peer_models import PeerComparisonData, SubjectInfo
from tools.profile_models import Origin, SicInfo, Sourced

METRICS = ["Revenue", "NetIncome", "OperatingMargin", "NetMargin"]
ARGS = {"ticker": "MSFT", "peers": ["GOOGL", "AAPL"], "metrics": METRICS}
NOW = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)


def data_of(result: Any) -> PeerComparisonData:
    return PeerComparisonData.model_validate(result.data)


async def matrix(sleeper: FakeSleeper) -> tuple[Any, PeerComparisonData]:
    async with make_rig(sleeper) as rig:
        with replay(*MATRIX):
            result = await rig.executor.execute("peer_comparison", ARGS)
    assert result.status is ToolStatus.OK, result.error
    return result, data_of(result)


# ===================================================================================== matrix
async def test_the_matrix_ranks_the_three_companies_on_real_figures(
    fake_sleeper: FakeSleeper,
) -> None:
    result, d = await matrix(fake_sleeper)
    rows = {r.metric: r for r in d.rows}
    assert [r.metric for r in d.rows] == METRICS
    revenue = {c.ticker: (str(c.value), c.fiscal_label) for c in rows["Revenue"].cells}
    assert revenue == {
        "MSFT": ("331839000000", "FY2026"),
        "GOOGL": ("402836000000", "FY2025"),
        "AAPL": ("416161000000", "FY2025"),
    }
    assert {r.ticker: r.rank for r in rows["Revenue"].ranks} == {"AAPL": 1, "GOOGL": 2, "MSFT": 3}
    assert {r.ticker: r.rank for r in rows["NetIncome"].ranks} == {"MSFT": 1, "GOOGL": 2, "AAPL": 3}
    assert {r.ticker: r.rank for r in rows["OperatingMargin"].ranks} == {
        "MSFT": 1,
        "GOOGL": 2,
        "AAPL": 3,
    }
    assert rows["Revenue"].stats.n_ranked == 3
    assert str(rows["Revenue"].stats.median) == "402836000000"
    assert rows["Revenue"].rank_basis == "descending"
    assert result.confidence_penalty == 0.0


async def test_every_cell_carries_its_provider_source_field_period_tier_and_url(
    fake_sleeper: FakeSleeper,
) -> None:
    """Acceptance: the matrix has provenance per cell."""
    _, d = await matrix(fake_sleeper)
    cells = [c for row in d.rows for c in row.cells]
    assert len(cells) == 12
    for cell in cells:
        assert cell.value is not None
        assert cell.reason is None
        assert cell.provider == "fmp"
        assert cell.tier == 2
        assert cell.source_field
        assert cell.period_end is not None
        assert cell.fiscal_label
        assert cell.retrieved_at is not None
        assert cell.url is not None
        assert cell.url.startswith("https://financialmodelingprep.com/")
    margin = next(
        c for c in cells if c.ticker == "MSFT" and "margin" in (c.source_field or "").lower()
    )
    assert margin.unit is not None
    assert margin.currency is None


async def test_the_misaligned_fiscal_periods_are_flagged_with_their_real_gaps(
    fake_sleeper: FakeSleeper,
) -> None:
    """Acceptance: misaligned periods flagged: June 2026 vs December 2025 vs September 2025."""
    _, d = await matrix(fake_sleeper)
    a = d.alignment
    assert a.status == "misaligned"
    by = {c.ticker: c for c in a.companies}
    assert by["MSFT"].period_end == date(2026, 6, 30)
    assert by["MSFT"].gap_days_vs_subject == 0
    assert by["GOOGL"].period_end == date(2025, 12, 31)
    assert by["GOOGL"].gap_days_vs_subject == 181
    assert by["AAPL"].period_end == date(2025, 9, 27)
    assert by["AAPL"].gap_days_vs_subject == 276
    assert (
        by["MSFT"].fiscal_year_end,
        by["GOOGL"].fiscal_year_end,
        by["AAPL"].fiscal_year_end,
    ) == ("0630", "1231", "0926")
    assert not by["GOOGL"].aligned
    assert not by["AAPL"].aligned
    assert "different twelve-month spans" in a.note
    assert "No calendarisation is applied" in a.note


async def test_the_selection_record_says_the_peers_were_named_by_the_caller(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await matrix(fake_sleeper)
    assert d.selection is not None
    assert d.selection.method == "user_supplied"
    assert d.selection.subject.sic is not None
    assert d.selection.subject.sic.code == "7372"
    by = {c.ticker: c for c in d.selection.candidates}
    assert by["GOOGL"].sic_level == "industry_group"
    assert by["AAPL"].sic_level == "different"
    assert "NOTE: its industry differs from the subject's" in d.selection.rationale[1]
    assert by["GOOGL"].market_cap is not None
    assert by["GOOGL"].market_cap.origin.source == "fmp"


async def test_the_cost_is_four_profile_requests_one_batch_and_six_statements(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay(*MATRIX):
            await rig.executor.execute("peer_comparison", ARGS)
        assert (
            rig.governor.remaining("fmp").used["requests"] == 11
        )  # 4 (T08) + 1 (caps) + 3 x 2 (T04)
        assert rig.governor.remaining("fmp").used.get("credits", 0) == 0


async def test_a_repeat_within_24_hours_is_served_from_cache_for_free(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay(*MATRIX):
            first = await rig.executor.execute("peer_comparison", ARGS)
            second = await rig.executor.execute("peer_comparison", {**ARGS, "ticker": "msft"})
        assert (first.cache_hit, second.cache_hit) == (False, True)
        assert second.data == first.data
        assert rig.governor.remaining("fmp").used["requests"] == 11
        rig.clock.advance(86_400 + 1)
        with replay(*MATRIX) as again:
            third = await rig.executor.execute("peer_comparison", ARGS)
        assert not third.cache_hit
        assert again.requests
        # a new day: the counter rolled over, and this fresh run spent 11 of the new allowance
        assert rig.governor.remaining("fmp").used["requests"] == 11


async def test_the_result_is_identical_on_a_second_run_over_the_same_recordings(
    fake_sleeper: FakeSleeper,
) -> None:
    first, _ = await matrix(fake_sleeper)
    second, _ = await matrix(fake_sleeper)
    assert first.data == second.data


async def test_growth_is_computed_by_the_calculation_engine_from_the_cells_values(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay(*MATRIX):
            result = await rig.executor.execute(
                "peer_comparison", {**ARGS, "metrics": ["Revenue", "RevenueGrowthYoY"]}
            )
    d = data_of(result)
    assert d.calculation_engine_available is True
    assert not d.skipped_metrics
    assert [r.metric for r in d.rows] == ["Revenue", "RevenueGrowthYoY"]
    growth = next(r for r in d.rows if r.metric == "RevenueGrowthYoY")
    computed = [c for c in growth.cells if c.value is not None]
    assert computed
    for cell in computed:
        assert cell.provider == "calculation_engine"
        assert cell.derived is True
        assert cell.unit is Unit.RATIO
        assert (cell.source_field or "").startswith("derived: growth(")


# =================================================================================== selection
async def test_fmps_real_peer_list_is_scored_on_sec_sic_codes_and_market_cap(
    fake_sleeper: FakeSleeper,
) -> None:
    subject = SubjectInfo(
        ticker="MSFT",
        name="MICROSOFT CORP",
        cik="0000789019",
        sic=SicInfo(code="7372"),
        market_cap=Sourced[float](
            value=3.9e12,
            origin=Origin(source="fmp", as_of=date(2026, 10, 6), url="u", retrieved_at=NOW),
        ),
        industry="Software - Infrastructure",
    )
    async with make_rig(fake_sleeper) as rig:
        with replay(*SELECTION) as played:
            chosen = await choose_peers(
                subject,
                num_peers=3,
                user_peers=None,
                fmp=rig.tool._fmp,
                sec=rig.tool._edgar,
                proposer=None,
                policy=rig.tool._policy,
                now=NOW,
            )
    s = chosen.selection
    by = {c.ticker: c for c in s.candidates}
    assert set(by) == {
        "AAPL",
        "DOCN",
        "FTNT",
        "GDDY",
        "GOOGL",
        "NVDA",
        "ORCL",
        "RPD",
        "SPSC",
    }  # FMP's real list
    assert s.method == "sic_market_cap"
    assert len(s.selected) == 3
    assert set(s.selected) <= {"GOOGL", "ORCL", "SPSC", "RPD"}
    # SEC's own SIC decides industry: Apple, NVIDIA and Fortinet are other major groups.
    for ticker, sic in (("AAPL", "3571"), ("NVDA", "3674"), ("FTNT", "3577")):
        assert by[ticker].status == "rejected"
        assert by[ticker].sic_level == "different"
        assert (
            by[ticker].reason
            == f"different industry: SIC {sic} is outside the subject's major group (7372)"
        )
    assert by["ORCL"].sic_level == "exact"
    assert by["GOOGL"].sic_level == "industry_group"
    assert by["GOOGL"].sic is not None
    assert by["GOOGL"].sic.value.code == "7370"
    assert any("market cap" in r for r in s.rationale)
    assert (
        len([u for u in played.urls() if "submissions" in u]) == 9
    )  # one SEC record per candidate


async def test_fmps_free_batch_omits_symbols_so_the_peer_lists_own_caps_fill_in(
    fake_sleeper: FakeSleeper,
) -> None:
    """Found live: the batch answered for 3 of 9 symbols; the peer list gave a cap for every one."""
    subject = SubjectInfo(
        ticker="MSFT",
        name="MICROSOFT CORP",
        cik="0000789019",
        sic=SicInfo(code="7372"),
        market_cap=Sourced[float](
            value=3.9e12,
            origin=Origin(source="fmp", as_of=date(2026, 10, 6), url="u", retrieved_at=NOW),
        ),
    )
    async with make_rig(fake_sleeper) as rig:
        with replay(*SELECTION):
            chosen = await choose_peers(
                subject,
                num_peers=3,
                user_peers=None,
                fmp=rig.tool._fmp,
                sec=rig.tool._edgar,
                proposer=None,
                policy=rig.tool._policy,
                now=NOW,
            )
    by = {c.ticker: c for c in chosen.selection.candidates}
    assert all(c.market_cap is not None for c in by.values())
    assert by["ORCL"].market_cap is not None
    assert "dated by retrieval" in (by["ORCL"].market_cap.origin.note or "")
    assert by["GOOGL"].market_cap is not None
    assert by["GOOGL"].market_cap.origin.note is None


# =================================================================================== segments
async def segment(sleeper: FakeSleeper) -> tuple[Any, PeerComparisonData]:
    async with make_rig(sleeper) as rig:
        with replay(*SEGMENT):
            result = await rig.executor.execute(
                "peer_comparison", {"mode": "segment", "segment_group": "cloud_infrastructure"}
            )
    assert result.status is not ToolStatus.ERROR, result.error
    return result, data_of(result)


async def test_the_real_segment_notes_yield_aws_intelligent_cloud_and_google_cloud(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await segment(fake_sleeper)
    rows = {r.metric: r for r in d.rows}
    revenue = {
        c.ticker: (str(c.value), c.fiscal_label, c.currency) for c in rows["SegmentRevenue"].cells
    }
    assert revenue == {
        "AMZN": ("128725000000", "FY2025", "USD"),
        "MSFT": ("137791000000", "FY2026", "USD"),
        "GOOGL": ("58705000000", "FY2025", "USD"),
    }
    income = {c.ticker: str(c.value) for c in rows["SegmentOperatingIncome"].cells}
    assert income == {"AMZN": "45606000000", "MSFT": "56972000000", "GOOGL": "13910000000"}
    assert {r.ticker: r.rank for r in rows["SegmentRevenue"].ranks} == {
        "MSFT": 1,
        "AMZN": 2,
        "GOOGL": 3,
    }


async def test_segment_cells_cite_the_filing_they_were_read_from(fake_sleeper: FakeSleeper) -> None:
    result, d = await segment(fake_sleeper)
    by = {c.ticker: c for c in d.rows[0].cells}
    assert by["AMZN"].accession == "0001018724-26-000004"
    assert by["GOOGL"].accession == "0001652044-26-000018"
    assert by["MSFT"].accession == "0001193125-26-323660"
    assert by["AMZN"].url is not None
    assert by["AMZN"].url.endswith("amzn-20251231.htm")
    assert all(c.tier == 1 and c.provider == "sec_filing_search" for c in by.values())
    assert len(result.provenance) == 3
    assert {p.accession for p in result.provenance} == {
        "0001018724-26-000004",
        "0001193125-26-323660",
        "0001652044-26-000018",
    }


async def test_azure_is_shown_as_a_proxy_with_the_caveat_on_the_cell_and_in_the_rendered_notes(
    fake_sleeper: FakeSleeper,
) -> None:
    """Acceptance (segment mode): comparability caveats rendered; not like-for-like."""
    result, d = await segment(fake_sleeper)
    assert result.status is ToolStatus.PARTIAL
    assert d.segment is not None
    assert d.segment.like_for_like is False
    msft = next(c for c in d.rows[0].cells if c.ticker == "MSFT")
    assert msft.comparability == "proxy"
    assert "Azure is NOT separately disclosed" in (msft.reason or "")
    text = "\n".join(d.segment.caveats)
    assert "MSFT (Intelligent Cloud; PROXY - not the business itself):" in text
    assert "Server products and cloud services" in text
    assert "growth percentage in MD&A" in text
    assert "AMZN (AWS; reported segment):" in text
    assert "Google Cloud is a reported segment" in text
    assert "Market share is not computed here" in text
    assert d.segment.market_share.startswith("not computed")


async def test_the_segment_periods_are_flagged_misaligned(fake_sleeper: FakeSleeper) -> None:
    _, d = await segment(fake_sleeper)
    assert d.alignment.status == "misaligned"
    by = {c.ticker: c for c in d.alignment.companies}
    assert by["MSFT"].period_end == date(2026, 6, 30)
    assert by["AMZN"].period_end == date(2025, 12, 31)
    assert by["MSFT"].gap_days_vs_subject == 181 or by["AMZN"].gap_days_vs_subject == 181


async def test_the_prior_year_figures_are_kept_for_the_engines_growth_rates(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await segment(fake_sleeper)
    assert d.segment is not None
    by = {m.ticker: m for m in d.segment.members}
    assert str(by["AMZN"].revenue_prior) == "107556000000"
    assert str(by["MSFT"].revenue_prior) == "106265000000"
    assert str(by["GOOGL"].operating_income_prior) == "6112000000"
    assert by["MSFT"].fiscal_year == 2026
    assert by["AMZN"].fiscal_year == 2025


async def test_segment_margin_is_operating_income_over_revenue_through_the_engine(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay(*SEGMENT):
            result = await rig.executor.execute(
                "peer_comparison",
                {
                    "mode": "segment",
                    "segment_group": "cloud_infrastructure",
                    "metrics": [
                        "SegmentRevenue",
                        "SegmentOperatingIncome",
                        "SegmentOperatingMargin",
                    ],
                },
            )
    d = data_of(result)
    assert not d.skipped_metrics
    rows = {r.metric: {c.ticker: c for c in r.cells} for r in d.rows}
    margins = [c for c in rows["SegmentOperatingMargin"].values() if c.value is not None]
    assert margins
    for cell in margins:
        income = rows["SegmentOperatingIncome"][cell.ticker].value
        revenue = rows["SegmentRevenue"][cell.ticker].value
        assert income is not None
        assert revenue is not None
        assert cell.value is not None
        # the same arithmetic checked independently; the engine keeps 12 decimal places
        assert abs(cell.value - income / revenue) < Decimal("1e-12")
        assert cell.provider == "calculation_engine"


@pytest.mark.parametrize("group", ["not_a_group", "Cloud_Infrastructure"])
async def test_an_unconfigured_group_is_an_error_naming_the_configured_ones(
    fake_sleeper: FakeSleeper, group: str
) -> None:
    async with make_rig(fake_sleeper) as rig:
        result = await rig.executor.execute(
            "peer_comparison", {"mode": "segment", "segment_group": group}
        )
    assert result.status is ToolStatus.ERROR
    assert "available: cloud_infrastructure" in (result.error or "")
