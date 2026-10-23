"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

from datetime import date

import pytest

from ara.errors import (
    EntityNotFoundError,
    FilingNotFoundError,
)
from ara.models.enums import DocType, ToolStatus
from tests.component.sec_support import (
    make_tool,
    replay,
    run_tool,
)
from tests.component.test_sec_tool_support import (
    FILINGS,
    fetch,
)
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.sec_edgar import SecFilingSearchTool


# =========================================================================== other forms
async def test_the_older_filing_is_found_through_the_archived_index_page(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """FY2014 predates the ``recent`` window; it is only reachable via ``filings.files``."""
    data, _, urls = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL_2014",),
        ticker="AAPL",
        filing_type="10-K",
        year=2014,
        section="risk_factors",
        max_chars=200_000,
    )
    assert data.filing.accession == "0001193125-14-383437"
    assert data.filing.period_of_report == date(2014, 9, 27)
    assert any("submissions-001" in url for url in urls), "the archived page must have been read"
    assert data.section is not None
    assert 20 <= len(data.section.chunks) <= 35, "a pre-inline-XBRL filing must still split"
    assert data.filing.is_inline_xbrl is False


async def test_a_10q_numbers_its_items_per_part(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, _ = await fetch(
        fake_clock, fake_sleeper, ("AAPL_10q",), ticker="AAPL", filing_type="10-Q"
    )
    items = {item.key: item.item for item in data.outline}
    assert items["financial_statements"] == "I.1"
    assert items["mdna"] == "I.2"
    assert items["legal_proceedings"] == "II.1"
    assert items["risk_factors"] == "II.1A"
    assert data.filing.form == "10-Q"


async def test_a_10q_risk_factors_are_split_like_a_10ks(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL_10q",),
        ticker="AAPL",
        filing_type="10-Q",
        section="risk_factors",
    )
    assert data.section is not None
    assert data.section.split_method == "risk_factor_headings"
    assert len(data.section.chunks) >= 2


async def test_an_8k_reports_its_items_and_returns_the_text_whole(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL_8k",),
        ticker="AAPL",
        filing_type="8-K",
        section="full",
    )
    assert data.filing.items == "2.02,9.01"
    assert data.outline == ()
    assert data.section is not None
    assert data.section.key == "full"


async def test_a_proxy_statements_as_of_date_is_its_filing_date_not_the_future_meeting(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock, fake_sleeper, ("AAPL_def14a",), ticker="AAPL", filing_type="DEF 14A"
    )
    assert data.filing.form == "DEF 14A"
    assert result.provenance[0].doc_type is DocType.FILING_DEF14A  # type: ignore[attr-defined]
    assert result.provenance[0].as_of == data.filing.filing_date  # type: ignore[attr-defined]
    assert data.filing.period_of_report is not None
    assert data.filing.period_of_report > data.filing.filing_date, (
        "EDGAR's reportDate is the meeting"
    )


async def test_a_section_the_filing_does_not_have_is_a_partial_result_that_says_so(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Risk factors of an 8-K: not an error, not an invented section."""
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL_8k",),
        ticker="AAPL",
        filing_type="8-K",
        section="risk_factors",
    )
    assert result.status is ToolStatus.PARTIAL  # type: ignore[attr-defined]
    assert data.section is None
    assert any("risk_factors" in note and "not found" in note for note in data.notes)
    assert result.provenance  # type: ignore[attr-defined]


async def test_the_default_is_an_outline_without_text(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock, fake_sleeper, ("TSLA",), ticker="TSLA", filing_type="10-K"
    )
    assert data.section is None
    assert data.outline
    assert len(result.provenance) == 1  # type: ignore[attr-defined]
    assert result.provenance[0].snippet is None  # type: ignore[attr-defined]
    assert data.parser_version


async def test_a_specific_filing_can_be_requested_by_accession(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    accession = FILINGS["AAPL"][0]
    data, _, _ = await fetch(
        fake_clock, fake_sleeper, ("AAPL",), ticker="AAPL", filing_type="10-K", accession=accession
    )
    assert data.filing.accession == accession
    assert all(other.accession != accession for other in data.other_filings)
    assert data.other_filings, "earlier 10-Ks are listed so one can be fetched by accession"


# =========================================================================== errors
async def test_an_unknown_ticker_is_entity_not_found_after_a_single_request(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Against SEC's real ticker file: ``ZZZZ`` is not a registrant."""
    with replay("registry") as played:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            with pytest.raises(EntityNotFoundError, match="ZZZZ"):
                await run_tool(tool, ticker="ZZZZ", filing_type="10-K")
    assert len(played.requests) == 1, "nothing but the ticker file should have been fetched"


async def test_a_year_with_no_filing_lists_the_years_that_do_exist(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("registry", "AAPL") as played:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            with pytest.raises(FilingNotFoundError) as caught:
                await run_tool(tool, ticker="AAPL", filing_type="10-K", year=2030)
    assert "2030" in str(caught.value)
    assert "2025" in str(caught.value), "the message must offer the years that do have a 10-K"
    assert not any(url.endswith(".htm") for url in played.urls()), "no document was downloaded"


async def test_a_filing_from_before_2001_is_found_but_cannot_be_read_and_says_why(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real data: AAPL's 1999 10-K is in the index with no primary document (plain-text era)."""
    with replay("registry", "AAPL_2014") as played:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            with pytest.raises(FilingNotFoundError) as caught:
                await run_tool(tool, ticker="AAPL", filing_type="10-K", year=1999)
    assert "0000912057-99-010244" in str(caught.value)
    assert "plain-text" in str(caught.value)
    assert not any(url.endswith(".htm") for url in played.urls())


async def test_a_filing_type_the_company_never_filed_is_filing_not_found(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Palantir has no 10-K405, but more usefully: a wrong accession for the form is refused."""
    with replay("registry", "AAPL") as _:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            with pytest.raises(FilingNotFoundError):
                await run_tool(
                    tool, ticker="AAPL", filing_type="10-K", accession="0000320193-19-000001"
                )


# =========================================================================== XBRL
async def test_xbrl_returns_every_filing_that_reported_a_period(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real PLTR data: FY2024 revenue reported by three 10-Ks, FY2025 by one."""
    data, result, urls = await fetch(
        fake_clock,
        fake_sleeper,
        ("PLTR_facts",),
        ticker="PLTR",
        filing_type="10-K",
        concepts=[
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "AccruedLiabilitiesCurrent",
        ],
    )
    assert result.status is ToolStatus.OK  # type: ignore[attr-defined]
    assert not any(url.endswith(".htm") for url in urls), (
        "concepts alone must not download the filing"
    )
    revenue = {
        series.period_end: series
        for series in data.xbrl
        if series.concept == "RevenueFromContractWithCustomerExcludingAssessedTax"
    }
    assert set(revenue) == {date(2023, 12, 31), date(2024, 12, 31), date(2025, 12, 31)}
    assert revenue[date(2023, 12, 31)].filing_count >= 2
    assert all(series.kind == "annual" for series in revenue.values())
    assert all(series.restated is False for series in revenue.values())
    filed = [obs.filed for obs in revenue[date(2023, 12, 31)].observations]
    assert filed == sorted(filed)
    assert len(set(filed)) == len(filed), "distinct filed dates are the multi-filing signal"


async def test_a_value_that_changed_between_filings_is_flagged_as_restated(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """PLTR's accrued liabilities at 2025-12-31: 355.6M in the 10-K, 409.5M in a later 10-Q."""
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("PLTR_facts",),
        ticker="PLTR",
        filing_type="10-K",
        concepts=[
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "AccruedLiabilitiesCurrent",
        ],
    )
    (changed,) = (
        s
        for s in data.xbrl
        if s.concept == "AccruedLiabilitiesCurrent" and s.period_end == date(2025, 12, 31)
    )
    assert changed.restated is True
    assert [obs.form for obs in changed.observations] == ["10-K", "10-Q"]
    assert changed.observations[0].value != changed.observations[1].value
    assert changed.observations[0].filed < changed.observations[1].filed
    assert changed.latest == changed.observations[1].value


async def test_xbrl_provenance_names_the_filing_and_the_endpoint(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("PLTR_facts",),
        ticker="PLTR",
        filing_type="10-K",
        concepts=[
            "AccruedLiabilitiesCurrent",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
        ],
    )
    (entry,) = result.provenance  # type: ignore[attr-defined]
    assert entry.doc_type is DocType.XBRL_FACTS
    assert entry.accession == data.filing.accession
    assert entry.url is not None
    assert "companyfacts/CIK" in entry.url
    assert entry.as_of == date(2025, 12, 31)


async def test_concepts_requested_one_at_a_time_use_the_single_concept_endpoint(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, urls = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL_concept",),
        ticker="AAPL",
        filing_type="10-K",
        concepts=["RevenueFromContractWithCustomerExcludingAssessedTax"],
    )
    assert any("companyconcept" in url for url in urls)
    assert not any("companyfacts" in url for url in urls)
    assert {series.period_end.year for series in data.xbrl} == {2023, 2024, 2025}
    # Only the periods the selected 10-K reported are returned, comparatives included.
    assert all(series.reported_in(data.filing.accession) for series in data.xbrl)


async def test_requesting_only_unknown_concepts_is_partial_and_names_them(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("PLTR_facts",),
        ticker="PLTR",
        filing_type="10-K",
        concepts=["NoSuchConceptOne", "NoSuchConceptTwo"],
    )
    assert result.status is ToolStatus.PARTIAL  # type: ignore[attr-defined]
    assert set(data.xbrl_missing_concepts) == {"NoSuchConceptOne", "NoSuchConceptTwo"}
    assert data.xbrl == ()
    assert any("NoSuchConceptOne" in note for note in data.notes)


async def test_one_unknown_concept_among_known_ones_is_noted_but_not_partial(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("PLTR_facts",),
        ticker="PLTR",
        filing_type="10-K",
        concepts=["AccruedLiabilitiesCurrent", "NoSuchConcept"],
    )
    assert result.status is ToolStatus.OK  # type: ignore[attr-defined]
    assert data.xbrl_missing_concepts == ("NoSuchConcept",)
    assert data.xbrl


async def test_text_and_numbers_can_be_requested_together(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL", "AAPL_concept"),
        ticker="AAPL",
        filing_type="10-K",
        section="outline",
        concepts=["RevenueFromContractWithCustomerExcludingAssessedTax"],
    )
    assert data.outline
    assert data.xbrl
    doc_types = {entry.doc_type for entry in result.provenance}  # type: ignore[attr-defined]
    assert doc_types == {DocType.FILING_10K, DocType.XBRL_FACTS}


def test_the_tool_type_is_exported() -> None:
    assert SecFilingSearchTool.name == "sec_filing_search"
