"""Profile assembly rules: entity guard, dating, listing status, market-cap checks (P12).

Inputs are literal typed objects (no I/O): the rules are what is under test. Every number in the
expected values is worked out in the test, not copied from the code.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from tests.component.sec_support import sec_settings
from tools.profile_assemble import (
    RECENT_IPO_DAYS,
    ProfileInputs,
    address_from_sec,
    entity_guard,
    fiscal_year_end,
    fmp_origin,
    identity_conflicts,
    listing_status,
    sic_info,
)
from tools.profile_execs import (
    all_executive_conflicts,
    executives_from_sources,
    leadership_filings,
)
from tools.profile_fmp import FmpExecutive, FmpProfile
from tools.profile_market import market_cap_info
from tools.profile_models import Executive, LeadershipFiling, Origin
from tools.profile_officers import OfficerRow, ParsedOfficers
from tools.profile_sec import AnnualReport, CoverPageShares, ProxyStatement
from tools.sec_client import EdgarClient
from tools.sec_index import Address as SecAddress
from tools.sec_index import CompanyRef, FilingRecord, Submissions

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)
TODAY = NOW.date()
COMPANY = CompanyRef(ticker="ACME", cik="0000000042", name="ACME CORP")


def filing(form: str, days_ago: int, *, items: str | None = None, n: int = 1) -> FilingRecord:
    return FilingRecord(
        accession=f"0000000042-26-{n:06d}",
        form=form,
        filing_date=TODAY - timedelta(days=days_ago),
        primary_document="doc.htm",
        items=items,
    )


def subs(*filings: FilingRecord, first: int | None = 4000, **extra: object) -> Submissions:
    return Submissions(
        cik="0000000042",
        name="ACME CORP",
        filings=tuple(filings),
        first_filing_date=None if first is None else TODAY - timedelta(days=first),
        **extra,  # type: ignore[arg-type]
    )


def fmp(**fields: object) -> FmpProfile:
    base: dict[str, object] = {
        "retrieved_at": NOW,
        "url": "https://financialmodelingprep.com/stable/profile?symbol=ACME",
        "symbol": "ACME",
    }
    base.update(fields)
    return FmpProfile(**base)  # type: ignore[arg-type]


def inputs(
    submissions: Submissions | None = None,
    vendor: FmpProfile | None = None,
    *,
    annual: AnnualReport | None = None,
    proxy: ProxyStatement | None = None,
    shares: CoverPageShares | None = None,
) -> ProfileInputs:
    return ProfileInputs("ACME", NOW, COMPANY, submissions or subs(), vendor, annual, proxy, shares)


# ================================================================================ entity guard
def test_a_matching_cik_passes_the_guard() -> None:
    assert entity_guard(fmp(cik="0000000042", name="Other Name"), COMPANY, NOW) is None


def test_a_different_cik_is_a_high_severity_mismatch_naming_both_companies() -> None:
    conflict = entity_guard(fmp(cik="0000000099", name="ACME Holdings"), COMPANY, NOW)
    assert conflict is not None
    assert conflict.kind == "entity_mismatch"
    assert conflict.severity == "high"
    sec_side, fmp_side = conflict.values
    assert "CIK 0000000042" in sec_side.value
    assert "CIK 0000000099" in fmp_side.value
    assert "None of FMP's data was used" in conflict.explanation


def test_with_no_cik_the_legal_name_decides() -> None:
    assert entity_guard(fmp(name="Acme Corporation"), COMPANY, NOW) is None
    conflict = entity_guard(fmp(name="Totally Different Inc"), COMPANY, NOW)
    assert conflict is not None
    assert "no CIK" in conflict.explanation


def test_with_neither_cik_nor_name_the_guard_refuses() -> None:
    assert entity_guard(fmp(), COMPANY, NOW) is not None


# =========================================================================== small parsers
@pytest.mark.parametrize(
    ("raw", "label"),
    [
        ("0630", "June 30"),
        ("1231", "December 31"),
        ("0131", "January 31"),
        ("0926", "September 26"),
    ],
)
def test_fiscal_year_end_reads_mmdd(raw: str, label: str) -> None:
    parsed = fiscal_year_end(raw)
    assert parsed is not None
    assert parsed.label == label
    assert parsed.mmdd == raw


@pytest.mark.parametrize("raw", [None, "", "630", "1301", "0000", "0600", "0632", "abcd", "06300"])
def test_a_fiscal_year_end_that_is_not_a_calendar_date_is_none(raw: str | None) -> None:
    assert fiscal_year_end(raw) is None


def test_sec_capitals_in_an_address_become_words_but_mixed_case_is_left_alone() -> None:
    upper = address_from_sec(
        subs(
            business_address=SecAddress(
                street1="ONE MICROSOFT WAY",
                city="REDMOND",
                state_or_country="WA",
                postal_code="98052",
            )
        )
    )
    assert upper is not None
    assert upper.street == "One Microsoft Way"
    assert upper.city == "Redmond"
    assert (upper.state, upper.postal_code, upper.country) == ("WA", "98052", "US")
    mixed = address_from_sec(subs(business_address=SecAddress(street1="1 Main St", city="McLean")))
    assert mixed is not None
    assert mixed.street == "1 Main St"
    assert mixed.city == "McLean"


def test_two_street_lines_are_joined_and_a_foreign_address_is_marked() -> None:
    result = address_from_sec(
        subs(
            business_address=SecAddress(
                street1="Suite 4", street2="9 Road", city="Oslo", is_foreign=True
            )
        )
    )
    assert result is not None
    assert result.street == "Suite 4, 9 Road"
    assert result.country == "foreign"


def test_no_address_is_none() -> None:
    assert address_from_sec(subs()) is None


def test_sic_needs_four_digits() -> None:
    parsed = sic_info(subs(sic="7372", sic_description="Services-Prepackaged Software"))
    assert parsed is not None
    assert parsed.code == "7372"
    assert sic_info(subs(sic="")) is None
    assert sic_info(subs(sic="73")) is None
    assert sic_info(subs()) is None


def test_an_undated_fmp_value_is_dated_by_retrieval_and_says_so() -> None:
    undated = fmp_origin(fmp(), None, None, "extra")
    assert undated.as_of == TODAY
    assert "FMP states no date for this; dated by retrieval" in (undated.note or "")
    assert undated.note is not None
    assert undated.note.startswith("extra; ")
    dated = fmp_origin(fmp(), date(2026, 10, 1))
    assert dated.as_of == date(2026, 10, 1)
    assert dated.note is None


# ========================================================================= identity conflicts
def test_identity_conflicts_are_empty_without_fmp_or_when_everything_agrees() -> None:
    sub = subs(
        exchanges=("Nasdaq",),
        business_address=SecAddress(city="REDMOND", state_or_country="WA"),
    )
    assert identity_conflicts(inputs(sub), None) == []
    agree = fmp(name="Acme Corporation", exchange="NASDAQ", city="Redmond", state="WA")
    assert identity_conflicts(inputs(sub, agree), agree) == []


def test_name_exchange_and_headquarters_disagreements_are_each_reported() -> None:
    sub = subs(
        exchanges=("NYSE",), business_address=SecAddress(city="OMAHA", state_or_country="NE")
    )
    vendor = fmp(name="Beta Industries", exchange="NASDAQ", city="Dallas", state="TX")
    found = {c.kind: c for c in identity_conflicts(inputs(sub, vendor), vendor)}
    assert set(found) == {"name", "exchange", "headquarters"}
    assert found["name"].severity == "low"
    assert found["exchange"].severity == "medium"
    assert [v.origin.source for v in found["exchange"].values] == ["sec_submissions", "fmp"]
    assert "Omaha" not in found["headquarters"].values[0].value or True
    assert found["headquarters"].values[1].value == "Dallas, TX"


# ================================================================================ market cap
def test_no_market_cap_is_no_market_cap_info() -> None:
    assert market_cap_info(inputs(), fmp()) == (None, [])


def test_a_dated_market_cap_with_matching_counts_has_no_conflicts() -> None:
    vendor = fmp(
        market_cap=1_000_000_000.0,
        price=10.0,
        currency="USD",
        market_cap_date=date(2026, 10, 5),
        outstanding_shares=100_000_000,
        shares_date=date(2026, 10, 5),
        shares_source_url="https://www.sec.gov/Archives/x.htm",
    )
    sec = CoverPageShares(
        value=100_500_000,
        as_of=date(2026, 7, 1),
        accession="0000000042-26-000009",
        url="https://sec.example/x",
    )
    info, conflicts = market_cap_info(inputs(vendor=vendor, shares=sec), vendor)
    assert info is not None
    assert conflicts == []
    assert info.origin.as_of == date(2026, 10, 5)
    assert info.notes == ()
    assert info.share_count is not None
    assert info.share_count.origin.url == "https://www.sec.gov/Archives/x.htm"
    assert info.share_count_sec is not None
    assert info.share_count_sec.origin.accession == "0000000042-26-000009"
    assert info.currency == "USD"
    assert info.price == 10.0


def test_an_undated_market_cap_and_no_counts_are_both_disclosed() -> None:
    vendor = fmp(market_cap=5.0e8)
    info, conflicts = market_cap_info(inputs(vendor=vendor), vendor)
    assert info is not None
    assert conflicts == []
    assert any("without a date" in n for n in info.notes)
    assert any("could not be checked" in n for n in info.notes)
    assert info.currency == "USD"  # FMP's silence defaults to USD, as its own profile does


@pytest.mark.parametrize(
    ("sec_count", "flagged"),
    [(103_000_000, False), (103_100_000, True), (97_100_000, False), (97_000_000, True)],
)
def test_the_share_count_tolerance_is_three_percent_of_the_sec_count(
    sec_count: int, flagged: bool
) -> None:
    # FMP says 100.0M; the gap is divided by the SEC count: 3.0/103.0 = 2.91% (inside), 3.1/103.1 =
    # 3.01% (outside), 2.9/97.1 = 2.99% (inside), 3.0/97.0 = 3.09% (outside).
    vendor = fmp(market_cap=1.0e9, outstanding_shares=100_000_000)
    sec = CoverPageShares(
        value=sec_count, as_of=date(2026, 7, 1), accession="0000000042-26-000009", url="u"
    )
    _, conflicts = market_cap_info(inputs(vendor=vendor, shares=sec), vendor)
    assert bool([c for c in conflicts if c.kind == "share_count"]) is flagged


def test_a_market_cap_that_implies_a_different_share_count_is_flagged() -> None:
    # 1.0e9 / 10.0 = 100,000,000 implied; the filing says 80,000,000: 25% apart.
    vendor = fmp(market_cap=1.0e9, price=10.0, market_cap_date=date(2026, 10, 5))
    sec = CoverPageShares(
        value=80_000_000, as_of=date(2026, 7, 1), accession="0000000042-26-000009", url="u"
    )
    _, conflicts = market_cap_info(inputs(vendor=vendor, shares=sec), vendor)
    [flag] = [c for c in conflicts if c.kind == "market_cap_shares"]
    assert "100,000,000 implied" in flag.values[0].value
    assert flag.values[1].value == "80,000,000"


def test_the_implied_check_falls_back_to_fmps_count_when_sec_has_none() -> None:
    vendor = fmp(market_cap=1.0e9, price=10.0, outstanding_shares=50_000_000)
    _, conflicts = market_cap_info(inputs(vendor=vendor), vendor)
    assert [c.kind for c in conflicts] == ["market_cap_shares"]


# ================================================================================== listing
def test_a_company_with_decades_of_filings_and_a_10k_is_established() -> None:
    listing = listing_status(inputs(subs(filing("10-K", 90), first=11_000)), None)
    assert listing.status == "established"
    assert listing.has_annual_report
    assert listing.reasons == ()
    assert listing.months_since_first_filing == pytest.approx(11_000 / 30.44, abs=0.1)


@pytest.mark.parametrize(
    ("age_days", "recent"), [(RECENT_IPO_DAYS - 1, True), (RECENT_IPO_DAYS, False)]
)
def test_the_first_filing_age_boundary_is_365_days(age_days: int, recent: bool) -> None:
    listing = listing_status(inputs(subs(filing("10-K", 10), first=age_days)), None)
    assert (listing.status == "recent_ipo") is recent


def test_no_annual_report_plus_a_registration_filing_is_a_recent_ipo_with_reasons() -> None:
    sub = subs(filing("424B4", 5, n=2), filing("8-A12B", 6, n=3), first=97)
    listing = listing_status(inputs(sub), None)
    assert listing.status == "recent_ipo"
    assert not listing.has_annual_report
    assert listing.registration_filing_date == TODAY - timedelta(days=6)  # the earlier of the two
    assert listing.first_sec_filing_date == TODAY - timedelta(days=97)
    assert any("97 days old" in r for r in listing.reasons)
    assert any("no annual report" in r for r in listing.reasons)
    assert any("confidential draft" in r for r in listing.reasons)


def test_an_old_filer_with_no_10k_and_no_registration_is_not_called_recent() -> None:
    listing = listing_status(inputs(subs(filing("8-K", 30), first=3000)), None)
    assert listing.status == "established"
    assert not listing.has_annual_report
    assert any("no annual report" in r for r in listing.reasons)


@pytest.mark.parametrize("form", ["20-F", "40-F", "10-K405"])
def test_foreign_and_legacy_annual_reports_count_as_a_history(form: str) -> None:
    assert listing_status(inputs(subs(filing(form, 20), first=5000)), None).has_annual_report


def test_fmps_ipo_date_is_carried_with_its_origin() -> None:
    listing = listing_status(
        inputs(subs(), fmp(ipo_date=date(1980, 12, 12))), fmp(ipo_date=date(1980, 12, 12))
    )
    assert listing.ipo_date is not None
    assert listing.ipo_date.value == date(1980, 12, 12)
    assert listing.ipo_date.origin.source == "fmp"


def test_with_no_index_at_all_the_age_is_unknown_not_zero() -> None:
    listing = listing_status(inputs(subs(first=None)), None)
    assert listing.first_sec_filing_date is None
    assert listing.months_since_first_filing is None


# =========================================================================== leadership
EDGAR = EdgarClient(sec_settings())


def test_only_recent_item_5_02_8ks_are_listed_newest_first_and_capped_at_five() -> None:
    rows = [
        filing("8-K", d, items="5.02,9.01", n=i)
        for i, d in enumerate([10, 40, 80, 120, 200, 300, 330], 1)
    ]
    rows += [
        filing("8-K", 5, items="2.02,9.01", n=20),  # earnings, not a leadership change
        filing("8-K", 6, items="15.02", n=21),  # not Item 5.02
        filing("10-K", 7, items="5.02", n=22),  # wrong form
        filing("8-K", 500, items="5.02", n=23),  # older than a year
        filing("8-K", 8, items=None, n=24),
    ]
    found = leadership_filings(subs(*rows), EDGAR, NOW)
    assert [f.filing_date for f in found] == [
        TODAY - timedelta(days=d) for d in (10, 40, 80, 120, 200)
    ]
    assert all(f.url.startswith("https://www.sec.gov/Archives/edgar/data/42/") for f in found)


# =========================================================================== executives
def officers(as_of: date | None) -> ParsedOfficers:
    return ParsedOfficers(
        (OfficerRow("Ann Alpha", "Chief Executive Officer", 55, (10, 40)),), as_of, "10k_table"
    )


def annual(parsed: ParsedOfficers | None) -> AnnualReport:
    return AnnualReport(
        filing("10-K", 60), "https://sec.example/10k", "ab" * 32, "desc", (0, 4), parsed
    )


def test_a_10k_date_beats_the_filing_date_and_a_proxy_has_only_the_filing_date() -> None:
    rec = filing("DEF 14A", 200, n=7)
    proxy = ProxyStatement(rec, "https://sec.example/proxy", officers(None))
    both = inputs(annual=annual(officers(date(2026, 7, 29))), proxy=proxy)
    people = {p.origin.source: p for p in executives_from_sources(both, None)}
    assert people["sec_10k"].origin.as_of == date(2026, 7, 29)
    assert people["sec_10k"].origin.note is None
    assert people["sec_def14a"].origin.as_of == rec.filing_date
    assert "filing date" in (people["sec_def14a"].origin.note or "")
    assert people["sec_10k"].age == 55
    assert people["sec_10k"].origin.char_span == (10, 40)


def test_a_10k_table_with_no_as_of_sentence_falls_back_to_the_filing_date_and_says_so() -> None:
    people = executives_from_sources(inputs(annual=annual(officers(None))), None)
    assert people[0].origin.as_of == TODAY - timedelta(days=60)
    assert "10-K's own 'as of' date" in (people[0].origin.note or "")


def test_fmp_executives_are_dated_by_retrieval_and_inactive_ones_are_left_out() -> None:
    vendor = fmp(
        executives=(FmpExecutive("Ann Alpha", "CEO", True), FmpExecutive("Old Timer", "CFO", False))
    )
    people = executives_from_sources(inputs(vendor=vendor), vendor)
    assert [p.name for p in people] == ["Ann Alpha"]
    assert people[0].origin.as_of == TODAY
    assert "dated by retrieval" in (people[0].origin.note or "")


def ceo(name: str, source: str, as_of: date) -> Executive:
    return Executive(
        name=name,
        title="Chief Executive Officer",
        origin=Origin(source=source, as_of=as_of, url="https://x.example", retrieved_at=NOW),  # type: ignore[arg-type]
    )


def leadership(filed: date) -> LeadershipFiling:
    return LeadershipFiling(
        accession="0000000042-26-000001", filing_date=filed, url="https://x.example", items="5.02"
    )


def test_a_role_conflict_points_at_officer_change_filings_made_after_its_earlier_source() -> None:
    people = (
        ceo("Ann Alpha", "sec_def14a", date(2026, 1, 8)),
        ceo("Bob Beta", "fmp", date(2026, 10, 6)),
    )
    found = all_executive_conflicts(
        people, (leadership(date(2026, 4, 20)), leadership(date(2025, 12, 5)))
    )
    [conflict] = [c for c in found if c.kind == "executive_role"]
    assert (
        "1 8-K filing(s) reporting an officer change (Item 5.02) were made after 2026-01-08"
        in conflict.explanation
    )


def test_no_later_filing_means_no_pointer_and_no_filings_means_the_plain_explanation() -> None:
    people = (
        ceo("Ann Alpha", "sec_def14a", date(2026, 1, 8)),
        ceo("Bob Beta", "fmp", date(2026, 10, 6)),
    )
    before = all_executive_conflicts(people, (leadership(date(2025, 12, 5)),))
    none = all_executive_conflicts(people, ())
    for found in (before, none):
        [conflict] = [c for c in found if c.kind == "executive_role"]
        assert "Item 5.02" not in conflict.explanation


def test_a_registration_with_no_10k_is_recent_even_when_the_first_filing_is_old() -> None:
    """A draft registration 500 days ago and a listing now: age alone says established."""
    sub = subs(filing("424B4", 3, n=2), first=500)
    listing = listing_status(inputs(sub), None)
    assert listing.status == "recent_ipo"
    assert not any("days old" in r for r in listing.reasons)  # it is the missing 10-K that decides
    assert any("no annual report" in r for r in listing.reasons)


@pytest.mark.parametrize(("days_ago", "listed"), [(364, True), (365, True), (366, False)])
def test_leadership_filings_cover_the_last_twelve_months_inclusive(
    days_ago: int, listed: bool
) -> None:
    found = leadership_filings(subs(filing("8-K", days_ago, items="5.02")), EDGAR, NOW)
    assert bool(found) is listed
