"""``company_profile`` end to end over recorded SEC and FMP traffic (P12).

Real recordings: the SEC ticker registry, submissions files, 10-K and DEF 14A documents recorded in
P07 (2026-10-04), and the FMP and XBRL-concept responses recorded on 2026-10-06. What the profiles
*say* is whatever those sources said on those days; what is asserted is what the tool does with it:
cross-check, flag, date, cite. The fake clock starts at 2026-10-06 12:00 UTC.

Four companies, chosen for what they exercise:

* **MSFT** - the 10-K carries an executive-officer table; FMP agrees except for one omission.
* **AAPL** - the 10-K defers to the proxy; the proxy (Jan 2026) names Tim Cook as CEO while FMP
  (Oct 2026) names John Ternus: a real executive conflict.
* **NVDA** - clean: two sources agree on the officers and the share count.
* **ACCV** - Accelevation Holdings, a real IPO that priced on 2026-10-01: no 10-K, a confidential
  draft registration on 2026-06-30, FMP answering its profile and HTTP 402 on the rest.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from ara.errors import EntityNotFoundError
from ara.models.enums import ToolStatus
from tests.component.profile_support import CASSETTES, RECORDED_AT, make_rig, replay
from tests.fixtures.tools import FakeSleeper
from tools.profile_models import CompanyProfileData

_RESULTS: dict[str, tuple[Any, CompanyProfileData]] = {}


async def profile(sleeper: FakeSleeper, ticker: str) -> tuple[Any, CompanyProfileData]:
    """Run the tool once per ticker over its cassettes (deterministic, so the result is reused)."""
    if ticker not in _RESULTS:
        async with make_rig(sleeper) as rig:
            with replay(*CASSETTES[ticker]):
                result = await rig.executor.execute("company_profile", {"ticker": ticker})
        assert result.status in {ToolStatus.OK, ToolStatus.PARTIAL}, result.error
        _RESULTS[ticker] = (result, CompanyProfileData.model_validate(result.data))
    return _RESULTS[ticker]


def origins(node: Any) -> list[dict[str, Any]]:
    """Every ``origin`` object anywhere in a dumped result."""
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if "origin" in node and isinstance(node["origin"], dict):
            found.append(node["origin"])
        for value in node.values():
            found.extend(origins(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(origins(value))
    return found


# ============================================================================== provenance
@pytest.mark.parametrize("ticker", ["MSFT", "AAPL", "NVDA", "ACCV"])
async def test_every_value_in_every_profile_carries_an_origin_with_a_date(
    fake_sleeper: FakeSleeper, ticker: str
) -> None:
    """Acceptance: profile fields all carry provenance/as_of."""
    result, _ = await profile(fake_sleeper, ticker)
    found = origins(result.data)
    assert len(found) >= 10
    for origin in found:
        assert origin["source"] in {"fmp", "sec_submissions", "sec_10k", "sec_def14a", "sec_xbrl"}
        assert origin["as_of"] is not None, origin
        assert origin["retrieved_at"] is not None
        assert origin["url"] or origin["accession"]


@pytest.mark.parametrize("ticker", ["MSFT", "AAPL", "NVDA", "ACCV"])
async def test_the_provenance_list_names_each_source_consulted(
    fake_sleeper: FakeSleeper, ticker: str
) -> None:
    result, data = await profile(fake_sleeper, ticker)
    assert len(result.provenance) == len(data.sources_used)
    assert all(
        (p.tool == "company_profile" and p.retrieved_at == RECORDED_AT) or p.tier == 2
        for p in result.provenance
    )
    assert {p.tier for p in result.provenance} <= {1, 2}


# ===================================================================================== MSFT
async def test_microsoft_identity_comes_from_sec_and_market_facts_from_fmp(
    fake_sleeper: FakeSleeper,
) -> None:
    result, d = await profile(fake_sleeper, "MSFT")
    assert result.status is ToolStatus.OK
    assert result.confidence_penalty == 0.0
    assert d.name.value == "MICROSOFT CORP"
    assert d.name.origin.source == "sec_submissions"
    assert d.cik.value == "0000789019"
    assert d.exchange is not None
    assert d.exchange.value == "Nasdaq"
    assert d.sic is not None
    assert d.sic.value.code == "7372"
    assert d.sic.value.description == "Services-Prepackaged Software"
    assert d.fiscal_year_end is not None
    assert d.fiscal_year_end.value.label == "June 30"
    assert d.headquarters is not None
    assert d.headquarters.value.city == "Redmond"
    assert d.headquarters.value.state == "WA"
    assert d.sector is not None
    assert d.sector.value == "Technology"
    assert d.sector.origin.source == "fmp"
    assert d.industry is not None
    assert d.industry.value == "Software - Infrastructure"
    assert d.employees is not None
    assert d.employees.value > 100_000


async def test_the_description_is_item_1_verbatim_with_a_span_into_the_filing(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await profile(fake_sleeper, "MSFT")
    assert d.description is not None
    o = d.description.origin
    assert o.source == "sec_10k"
    assert o.accession == "0001193125-26-323660"
    assert o.as_of == date(2026, 7, 29)
    assert o.char_span is not None
    assert d.description.value.startswith("Microsoft is a technology company")
    assert 400 <= len(d.description.value) <= 1500
    assert d.description_alt is not None
    assert d.description_alt.origin.source == "fmp"
    assert "provider-written" in (d.description_alt.origin.note or "")


async def test_the_market_cap_is_dated_and_its_share_counts_agree_with_the_filing(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await profile(fake_sleeper, "MSFT")
    cap = d.market_cap
    assert cap is not None
    assert cap.value == pytest.approx(3.899750349e12)
    assert cap.currency == "USD"
    assert cap.origin.as_of == date(2026, 10, 5)
    assert cap.share_count is not None
    assert cap.share_count.value == 7_425_550_000
    assert cap.share_count.origin.url is not None
    assert cap.share_count.origin.url.endswith("msft-20260630.htm")  # FMP names its source filing
    assert cap.share_count_sec is not None
    assert cap.share_count_sec.value == 7_425_545_491
    assert cap.share_count_sec.origin.as_of == date(2026, 7, 23)
    assert cap.share_count_sec.origin.source == "sec_xbrl"
    assert not [c for c in d.conflicts if c.kind in {"share_count", "market_cap_shares"}]


async def test_microsoft_executives_come_from_the_10k_and_from_fmp_each_with_its_own_date(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await profile(fake_sleeper, "MSFT")
    by = {s.source: s for s in d.executive_sources}
    assert by["sec_10k"].status == "ok"
    assert by["sec_10k"].count == 6
    assert by["sec_10k"].as_of == date(2026, 7, 29)  # the 10-K's own "as of" sentence
    assert by["fmp"].status == "ok"
    assert by["sec_def14a"].status == "none_listed"
    sec = [e for e in d.executives if e.origin.source == "sec_10k"]
    fmp = [e for e in d.executives if e.origin.source == "fmp"]
    assert {e.name for e in sec} >= {"Satya Nadella", "Amy E. Hood", "Bradford L. Smith"}
    nadella = next(e for e in sec if e.name == "Satya Nadella")
    assert nadella.title == "Chairman and Chief Executive Officer"
    assert nadella.age == 58
    assert nadella.origin.accession == "0001193125-26-323660"
    assert nadella.origin.char_span
    assert {e.origin.as_of for e in fmp} == {
        date(2026, 10, 6)
    }  # FMP is undated; dated by retrieval
    assert any(e.name == "Satya Nadella" for e in fmp)


async def test_titles_that_differ_only_in_wording_are_not_conflicts(
    fake_sleeper: FakeSleeper,
) -> None:
    """'Chairman and CEO' vs 'Chairman & Chief Executive Officer' must not be flagged."""
    _, d = await profile(fake_sleeper, "MSFT")
    assert not [c for c in d.conflicts if c.kind == "executive_role"]
    assert not [c for c in d.conflicts if c.kind in {"name", "exchange", "headquarters"}]


async def test_an_officer_the_company_lists_and_the_vendor_omits_is_a_low_severity_flag(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await profile(fake_sleeper, "MSFT")
    [flag] = [c for c in d.conflicts if c.kind == "executive_membership"]
    assert flag.severity == "low"
    assert flag.field == "executive:Amy L. Coleman"
    assert {v.origin.source for v in flag.values} == {"sec_10k", "fmp"}


async def test_recent_officer_change_filings_are_linked_for_the_reader(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await profile(fake_sleeper, "MSFT")
    assert d.leadership_filings
    assert all("5.02" in f.items.split(",") for f in d.leadership_filings)
    assert all(
        f.url.startswith("https://www.sec.gov/Archives/edgar/data/789019/")
        for f in d.leadership_filings
    )
    dates = [f.filing_date for f in d.leadership_filings]
    assert dates == sorted(dates, reverse=True)
    assert len(dates) <= 5


# ===================================================================================== AAPL
async def test_apples_ceo_conflict_is_surfaced_with_both_sides_and_their_dates(
    fake_sleeper: FakeSleeper,
) -> None:
    """Acceptance: conflicts surfaced. The proxy (Jan 2026) says Cook; FMP (Oct) says Ternus."""
    _, d = await profile(fake_sleeper, "AAPL")
    [conflict] = [c for c in d.conflicts if c.kind == "executive_role"]
    assert conflict.field == "executive:CEO"
    assert conflict.severity == "high"
    sides = {v.origin.source: v for v in conflict.values}
    assert set(sides) == {"fmp", "sec_def14a"}
    assert "John Ternus" in sides["fmp"].value
    assert "Tim Cook" in sides["sec_def14a"].value
    assert sides["sec_def14a"].origin.as_of == date(2026, 1, 8)
    assert sides["sec_def14a"].origin.accession == "0001308179-26-000008"
    assert sides["fmp"].origin.as_of == date(2026, 10, 6)
    assert "neither is preferred" in conflict.explanation
    assert "Item 5.02" in conflict.explanation  # an 8-K after the proxy may explain it


async def test_both_executive_records_are_returned_not_one_chosen(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await profile(fake_sleeper, "AAPL")
    ceos = {(e.name, e.origin.source) for e in d.executives if "Chief Executive" in e.title}
    assert ("John Ternus", "fmp") in ceos
    assert ("Tim Cook", "sec_def14a") in ceos


async def test_apples_10k_defers_to_the_proxy_so_the_proxy_is_read(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await profile(fake_sleeper, "AAPL")
    by = {s.source: s for s in d.executive_sources}
    assert by["sec_10k"].status == "none_listed"
    assert "defer" in (by["sec_10k"].detail or "")
    assert by["sec_def14a"].status == "ok"
    assert by["sec_def14a"].count == 5
    assert by["sec_def14a"].as_of == date(2026, 1, 8)
    kate = next(e for e in d.executives if e.origin.source == "sec_def14a" and "Adams" in e.name)
    assert kate.title.startswith("Senior Vice President, General Counsel")
    assert kate.age == 61
    assert kate.origin.note
    assert "filing date" in kate.origin.note


async def test_nicknames_do_not_create_conflicts_or_missing_officers(
    fake_sleeper: FakeSleeper,
) -> None:
    """Kate Adams (proxy) is Katherine L. Adams (FMP); Sabih Khan, Kevan Parekh agree."""
    _, d = await profile(fake_sleeper, "AAPL")
    assert [c.kind for c in d.conflicts] == ["executive_role"]


# ===================================================================================== NVDA
async def test_nvidia_is_clean_two_sources_agree_on_officers_and_share_count(
    fake_sleeper: FakeSleeper,
) -> None:
    result, d = await profile(fake_sleeper, "NVDA")
    assert result.status is ToolStatus.OK
    assert d.conflicts == ()
    assert d.fiscal_year_end is not None
    assert d.fiscal_year_end.value.label == "January 31"
    assert d.market_cap is not None
    assert d.market_cap.share_count_sec is not None
    assert d.market_cap.share_count_sec.value == 24_100_000_000
    sec = {e.name for e in d.executives if e.origin.source == "sec_10k"}
    assert sec == {
        "Jen-Hsun Huang",
        "Colette M. Kress",
        "Ajay K. Puri",
        "Debora Shoquist",
        "Timothy S. Teter",
    }
    assert next(
        e for e in d.executives if e.name == "Jen-Hsun Huang" and e.origin.source == "sec_10k"
    ).origin.as_of == date(2026, 2, 20)


# ===================================================================================== ACCV
async def test_a_recent_ipo_is_detected_from_the_filing_index(fake_sleeper: FakeSleeper) -> None:
    """Acceptance: new-IPO detection from the first filing date, on a real IPO (2026-10-01)."""
    _, d = await profile(fake_sleeper, "ACCV")
    listing = d.listing
    assert listing.status == "recent_ipo"
    assert not listing.has_annual_report
    assert listing.first_sec_filing_date == date(2026, 6, 30)  # a confidential draft (DRS)
    assert listing.registration_filing_date == date(2026, 9, 30)  # the 8-A12B
    assert listing.months_since_first_filing == pytest.approx(3.2, abs=0.1)
    assert any("DRS" in r for r in listing.reasons)
    assert any("no annual report" in r for r in listing.reasons)
    assert any("recently listed" in n for n in d.disclosures)


async def test_a_recent_ipo_is_a_partial_profile_with_every_gap_named(
    fake_sleeper: FakeSleeper,
) -> None:
    result, d = await profile(fake_sleeper, "ACCV")
    assert result.status is ToolStatus.PARTIAL
    assert {s.source: s.status for s in d.executive_sources} == {
        "sec_10k": "unavailable",
        "sec_def14a": "unavailable",
        "fmp": "unavailable",
    }
    assert d.executives == ()
    assert d.sources_used == ("sec_submissions", "fmp")
    assert d.market_cap is not None
    assert d.market_cap.share_count is None
    assert any("could not be checked" in n for n in d.market_cap.notes)
    assert any("FMP gave this market cap without a date" in n for n in d.market_cap.notes)
    assert "FMP states no date" in (d.market_cap.origin.note or "")
    assert any("key-executives" in n for n in d.disclosures)


async def test_a_recent_ipo_still_gets_its_sec_identity_and_a_labelled_fmp_description(
    fake_sleeper: FakeSleeper,
) -> None:
    _, d = await profile(fake_sleeper, "ACCV")
    assert d.name.value == "Accelevation Holdings Corp."
    assert d.cik.value == "0002141406"
    assert d.fiscal_year_end is not None
    assert d.fiscal_year_end.value.label == "December 31"
    assert d.sic is not None
    assert d.sic.value.code == "3620"
    assert d.description is not None
    assert d.description.origin.source == "fmp"
    assert "no 10-K Item 1" in (d.description.origin.note or "")
    assert d.description_alt is None
    assert [f.items.split(",")[3] for f in d.leadership_filings] == ["5.02"]  # the listing-day 8-K


async def test_fmp_giving_no_cik_is_tolerated_when_the_names_agree(
    fake_sleeper: FakeSleeper,
) -> None:
    """FMP's ACCV profile has cik null; the entity guard falls back to the legal name."""
    _, d = await profile(fake_sleeper, "ACCV")
    assert not [c for c in d.conflicts if c.kind == "entity_mismatch"]
    assert d.sector is not None
    assert d.sector.value == "Industrials"


# ===================================================================================== private
async def test_a_private_company_is_entity_not_found_with_an_honest_message(
    fake_sleeper: FakeSleeper,
) -> None:
    """Acceptance: the private-company path. No profile is guessed."""
    async with make_rig(fake_sleeper) as rig:
        with replay(*CASSETTES["PRIVATE"]) as played:
            result = await rig.executor.execute("company_profile", {"ticker": "OPENAI"})
    assert result.status is ToolStatus.ERROR
    assert "no company with ticker 'OPENAI'" in (result.error or "")
    assert "private company" in (result.error or "")
    assert "Nothing is guessed" in (result.error or "")
    assert not [h for h in played.hosts() if "financialmodelingprep" in h]  # FMP never asked


async def test_the_tool_raises_entity_not_found_directly(fake_sleeper: FakeSleeper) -> None:
    from tools.profile_models import CompanyProfileArgs

    async with make_rig(fake_sleeper) as rig:
        with replay(*CASSETTES["PRIVATE"]), pytest.raises(EntityNotFoundError) as excinfo:
            await rig.tool.run(CompanyProfileArgs(ticker="OPENAI"))
    assert excinfo.value.tool == "company_profile"


# ============================================================================== metering, cache
async def test_one_profile_costs_four_fmp_requests_and_the_executor_charges_nothing(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay(*CASSETTES["NVDA"]) as played:
            await rig.executor.execute("company_profile", {"ticker": "NVDA"})
        fmp = [u for u in played.urls() if "financialmodelingprep" in u]
        assert len(fmp) == 4
        assert rig.governor.remaining("fmp").used["requests"] == 4
        assert rig.governor.remaining("sec").used.get("requests", 0) == 0  # SEC pacing, not a quota


async def test_a_repeat_within_seven_days_is_served_from_cache_for_free(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay(*CASSETTES["NVDA"]) as played:
            first = await rig.executor.execute("company_profile", {"ticker": "NVDA"})
            second = await rig.executor.execute("company_profile", {"ticker": "nvda"})
        assert (first.cache_hit, second.cache_hit) == (False, True)
        assert second.data == first.data
        assert rig.governor.remaining("fmp").used["requests"] == 4
        total = len(played.requests)
        rig.clock.advance(7 * 86_400 + 1)
        with replay(*CASSETTES["NVDA"]) as again:
            third = await rig.executor.execute("company_profile", {"ticker": "NVDA"})
        assert not third.cache_hit
        assert len(again.requests) == total


async def test_the_result_is_identical_on_a_second_run_over_the_same_recordings(
    fake_sleeper: FakeSleeper,
) -> None:
    first, _ = await profile(fake_sleeper, "AAPL")
    async with make_rig(fake_sleeper) as rig:
        with replay(*CASSETTES["AAPL"]):
            second = await rig.executor.execute("company_profile", {"ticker": "AAPL"})
    assert first.data == second.data


async def test_sec_requests_carry_a_descriptive_user_agent(fake_sleeper: FakeSleeper) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay(*CASSETTES["NVDA"]) as played:
            await rig.executor.execute("company_profile", {"ticker": "NVDA"})
    sec = [r for r in played.requests if r.url.host.endswith("sec.gov")]
    assert sec
    assert all("ara1-tests@example.com" in r.headers["user-agent"] for r in sec)
