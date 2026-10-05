"""``company_profile`` orchestration: what each failure does to the result (P12).

SEC and FMP are scripted doubles returning the *real* result types (``Submissions``,
``AnnualReport``, ``FmpProfile`` ...), so what is tested is the tool's decisions - the entity guard,
which source is read when, what is disclosed, what the status and penalty are. What the real
sources return is covered by the cassette tests in
``tests/component/test_company_profile_component.py``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any, cast

import pytest

from ara.errors import (
    AraError,
    EntityNotFoundError,
    QuotaExhaustedError,
    ToolUnavailableError,
)
from ara.models.enums import ToolStatus
from tests.component.profile_support import profile_settings
from tests.fixtures.tools import FakeClock
from tools import company_profile as module
from tools.company_profile import CompanyProfileTool
from tools.profile_fmp import FmpExecutive, FmpProfile
from tools.profile_models import CompanyProfileArgs, CompanyProfileData
from tools.profile_officers import OfficerRow, ParsedOfficers
from tools.profile_sec import AnnualReport, ProxyStatement
from tools.sec_client import EdgarClient
from tools.sec_index import Address as SecAddress
from tools.sec_index import CompanyRef, FilingRecord, Submissions

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)
TODAY = NOW.date()
COMPANY = CompanyRef(ticker="ACME", cik="0000000042", name="ACME CORP")


def filing(form: str, days_ago: int, n: int = 1, items: str | None = None) -> FilingRecord:
    return FilingRecord(
        accession=f"0000000042-26-{n:06d}",
        form=form,
        filing_date=TODAY - timedelta(days=days_ago),
        primary_document="d.htm",
        items=items,
    )


SUBS = Submissions(
    cik="0000000042",
    name="ACME CORP",
    sic="3571",
    sic_description="Computers",
    fiscal_year_end="1231",
    exchanges=("Nasdaq",),
    first_filing_date=date(1999, 1, 1),
    business_address=SecAddress(street1="1 ROAD", city="SPRINGFIELD", state_or_country="IL"),
    filings=(filing("10-K", 90), filing("DEF 14A", 150, 2)),
)


class FakeEdgar:
    """The slice of ``EdgarClient`` the tool calls directly."""

    def __init__(self, subs: Submissions = SUBS, *, missing: bool = False) -> None:
        self.subs, self.missing = subs, missing

    async def resolve_ticker(self, ticker: str) -> CompanyRef:
        if self.missing:
            raise EntityNotFoundError("SEC lists none", tool="sec_filing_search")
        return COMPANY

    async def submissions(self, cik: str) -> Submissions:
        return self.subs

    def document_url(self, cik: str, accession: str, doc: str) -> str:
        return f"https://www.sec.gov/Archives/edgar/data/42/{accession}/{doc}"


class FakeFmp:
    def __init__(self, outcome: FmpProfile | AraError) -> None:
        self.outcome = outcome
        self.calls = 0

    async def fetch(self, symbol: str) -> FmpProfile:
        self.calls += 1
        if isinstance(self.outcome, AraError):
            raise self.outcome
        return self.outcome


def vendor(**fields: Any) -> FmpProfile:
    base: dict[str, Any] = {
        "retrieved_at": NOW,
        "url": "https://fmp.example/profile?symbol=ACME",
        "symbol": "ACME",
        "name": "Acme Corporation",
        "cik": "0000000042",
        "exchange": "NASDAQ",
        "sector": "Industrials",
        "industry": "Widgets",
        "description": "Acme makes widgets.",
        "market_cap": 1.0e9,
        "city": "Springfield",
        "state": "IL",
    }
    base.update(fields)
    return FmpProfile(**base)


def annual(
    officers: ParsedOfficers | None = None, description: str | None = "Item one text."
) -> AnnualReport:
    return AnnualReport(
        filing("10-K", 90),
        "https://sec.example/10k",
        "cd" * 32,
        description,
        (0, 15) if description else None,
        officers,
    )


def table() -> ParsedOfficers:
    return ParsedOfficers(
        (OfficerRow("Ann Alpha", "Chief Executive Officer", 55, (1, 9)),),
        date(2026, 7, 1),
        "10k_table",
    )


@pytest.fixture
def readers(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Replace the three SEC readers; the dict records calls and holds each one's outcome."""
    state: dict[str, Any] = {"annual": annual(table()), "proxy": None, "shares": None, "calls": []}

    async def read_annual(*_a: Any) -> Any:
        state["calls"].append("annual")
        if isinstance(state["annual"], AraError):
            raise state["annual"]
        return state["annual"]

    async def read_proxy(*_a: Any) -> Any:
        state["calls"].append("proxy")
        if isinstance(state["proxy"], AraError):
            raise state["proxy"]
        return state["proxy"]

    async def read_shares(*_a: Any) -> Any:
        state["calls"].append("shares")
        return state["shares"]

    monkeypatch.setattr(module, "read_annual_report", read_annual)
    monkeypatch.setattr(module, "read_proxy", read_proxy)
    monkeypatch.setattr(module, "read_cover_page_shares", read_shares)
    return state


def make(fmp: FakeFmp | None = None, edgar: FakeEdgar | None = None) -> CompanyProfileTool:
    return CompanyProfileTool(
        cast(EdgarClient, edgar or FakeEdgar()),
        fmp or FakeFmp(vendor()),  # type: ignore[arg-type]
        clock=FakeClock(NOW),
    )


async def run(tool: CompanyProfileTool) -> tuple[Any, CompanyProfileData]:
    result = await tool.run(CompanyProfileArgs(ticker="acme"))
    return result, CompanyProfileData.model_validate(result.data)


# ======================================================================================= happy
async def test_with_every_source_present_the_call_is_ok_with_no_penalty(
    readers: dict[str, Any],
) -> None:
    result, d = await run(make())
    assert result.status is ToolStatus.OK
    assert result.confidence_penalty == 0.0
    assert d.ticker == "ACME"
    assert d.disclosures == ()
    assert d.sources_used == ("sec_submissions", "fmp", "sec_10k")


async def test_the_proxy_is_not_read_when_the_10k_gave_officers(readers: dict[str, Any]) -> None:
    await run(make())
    assert "proxy" not in readers["calls"]
    assert sorted(set(readers["calls"])) == ["annual", "shares"]


async def test_the_proxy_is_read_when_the_10k_has_no_officer_table(readers: dict[str, Any]) -> None:
    readers["annual"] = annual(None)
    readers["proxy"] = ProxyStatement(
        filing("DEF 14A", 150, 2), "https://sec.example/proxy", table()
    )
    _, d = await run(make())
    assert "proxy" in readers["calls"]
    assert "sec_def14a" in d.sources_used
    assert {s.source: s.status for s in d.executive_sources}["sec_def14a"] == "ok"


async def test_the_proxy_is_read_when_the_10k_could_not_be_read_at_all(
    readers: dict[str, Any],
) -> None:
    readers["annual"] = ToolUnavailableError("SEC 503", tool="sec_filing_search")
    readers["proxy"] = ProxyStatement(
        filing("DEF 14A", 150, 2), "https://sec.example/proxy", table()
    )
    _, d = await run(make())
    assert "proxy" in readers["calls"]
    sec10k = next(s for s in d.executive_sources if s.source == "sec_10k")
    assert sec10k.status == "unavailable"
    assert "ToolUnavailableError" in (sec10k.detail or "")
    assert any("sec_10k could not be read (ToolUnavailableError" in n for n in d.disclosures)


async def test_a_proxy_that_cannot_be_read_is_reported_unavailable_with_its_error(
    readers: dict[str, Any],
) -> None:
    readers["annual"] = annual(None)
    readers["proxy"] = ToolUnavailableError("SEC 503", tool="sec_filing_search")
    _, d = await run(make())
    proxy = next(s for s in d.executive_sources if s.source == "sec_def14a")
    assert proxy.status == "unavailable"
    assert "ToolUnavailableError: SEC 503" in (proxy.detail or "")
    assert any("sec_def14a could not be read" in n for n in d.disclosures)


async def test_a_proxy_whose_layout_is_not_recognised_is_reported_unparsed(
    readers: dict[str, Any],
) -> None:
    readers["annual"] = annual(None)
    readers["proxy"] = ProxyStatement(filing("DEF 14A", 150, 2), "https://sec.example/proxy", None)
    _, d = await run(make())
    proxy = next(s for s in d.executive_sources if s.source == "sec_def14a")
    assert proxy.status == "unparsed"
    assert "not recognised" in (proxy.detail or "")


# ================================================================================ FMP unusable
@pytest.mark.parametrize(
    "error",
    [
        QuotaExhaustedError("spent", tool="company_profile"),
        EntityNotFoundError("none", tool="company_profile"),
        ToolUnavailableError("down", tool="company_profile"),
    ],
)
async def test_when_fmp_cannot_be_used_the_profile_is_sec_only_partial_and_penalised(
    readers: dict[str, Any], error: AraError
) -> None:
    result, d = await run(make(FakeFmp(error)))
    assert result.status is ToolStatus.PARTIAL
    assert result.confidence_penalty == pytest.approx(0.20)
    assert d.sector is None
    assert d.industry is None
    assert d.market_cap is None
    assert d.employees is None
    assert "fmp" not in d.sources_used
    assert d.name.origin.source == "sec_submissions"
    assert any(
        n.startswith("FMP was not used (") and type(error).__name__ in n for n in d.disclosures
    )
    fmp = next(s for s in d.executive_sources if s.source == "fmp")
    assert fmp.status == "unavailable"
    assert type(error).__name__ in (fmp.detail or "")


async def test_a_sec_only_profile_still_has_identity_description_and_officers(
    readers: dict[str, Any],
) -> None:
    _, d = await run(make(FakeFmp(QuotaExhaustedError("spent", tool="company_profile"))))
    assert d.description is not None
    assert d.description.origin.source == "sec_10k"
    assert [e.name for e in d.executives] == ["Ann Alpha"]
    assert d.fiscal_year_end is not None
    assert d.headquarters is not None


# ================================================================================ entity guard
async def test_fmp_describing_another_company_is_excluded_entirely_and_flagged(
    readers: dict[str, Any],
) -> None:
    other = vendor(cik="0000000099", name="Acme Holdings", sector="Energy", market_cap=9.0e9)
    result, d = await run(make(FakeFmp(other)))
    [mismatch] = [c for c in d.conflicts if c.kind == "entity_mismatch"]
    assert mismatch.severity == "high"
    assert "None of FMP's data was used" in mismatch.explanation
    assert d.sector is None
    assert d.market_cap is None
    assert "fmp" not in d.sources_used
    assert result.status is ToolStatus.PARTIAL
    assert result.confidence_penalty == pytest.approx(0.20)
    assert any("FMP was not used (_MismatchError" in n for n in d.disclosures)


# ================================================================================== degradation
async def test_no_description_anywhere_is_disclosed_and_partial(readers: dict[str, Any]) -> None:
    readers["annual"] = annual(table(), description=None)
    _, d = await run(make(FakeFmp(vendor(description=None))))
    assert d.description is None
    assert any("no business description" in n for n in d.disclosures)


async def test_the_description_falls_back_to_fmp_labelled_when_there_is_no_10k(
    readers: dict[str, Any],
) -> None:
    readers["annual"] = None
    _, d = await run(make())
    assert d.description is not None
    assert d.description.origin.source == "fmp"
    assert "no 10-K Item 1" in (d.description.origin.note or "")
    assert d.description_alt is None
    assert next(s for s in d.executive_sources if s.source == "sec_10k").status == "unavailable"


async def test_no_officers_from_any_source_makes_the_call_partial(readers: dict[str, Any]) -> None:
    readers["annual"] = annual(None)
    result, d = await run(make(FakeFmp(vendor())))
    assert d.executives == ()
    assert result.status is ToolStatus.PARTIAL
    assert result.confidence_penalty == 0.0  # FMP was usable; only data is missing


async def test_a_company_with_a_young_filing_history_is_marked_recent_and_disclosed(
    readers: dict[str, Any],
) -> None:
    young = SUBS.model_copy(update={"first_filing_date": TODAY - timedelta(days=60)})
    _, d = await run(make(edgar=FakeEdgar(young)))
    assert d.listing.status == "recent_ipo"
    assert any("recently listed" in n for n in d.disclosures)


# ================================================================================== errors
async def test_an_unknown_ticker_is_re_raised_under_this_tools_name_without_asking_fmp(
    readers: dict[str, Any],
) -> None:
    fmp = FakeFmp(vendor())
    with pytest.raises(EntityNotFoundError) as excinfo:
        await run(make(fmp, FakeEdgar(missing=True)))
    assert excinfo.value.tool == "company_profile"
    assert fmp.calls == 0
    assert readers["calls"] == []
    assert "ticker 'ACME'" in excinfo.value.message
    assert "Nothing is guessed" in excinfo.value.message


async def test_the_wrong_argument_type_is_refused() -> None:
    with pytest.raises(TypeError, match="CompanyProfileArgs"):
        await make().run(object())  # type: ignore[arg-type]


async def test_fmp_executives_marked_inactive_are_not_listed(readers: dict[str, Any]) -> None:
    both = vendor(
        executives=(FmpExecutive("Ann Alpha", "CEO", True), FmpExecutive("Old Timer", "CFO", False))
    )
    _, d = await run(make(FakeFmp(both)))
    fmp_names = [e.name for e in d.executives if e.origin.source == "fmp"]
    assert fmp_names == ["Ann Alpha"]
    assert next(s for s in d.executive_sources if s.source == "fmp").count == 1


# ================================================================================== contract
def test_the_tool_declares_no_executor_charge_because_its_sources_meter_themselves() -> None:
    spec = CompanyProfileTool.default_spec()
    assert spec.provider is None
    assert spec.cost_requests == 0
    assert spec.cost_credits == 0
    assert spec.cache_class == "company_profile"
    assert spec.timeout_s == 45.0
    assert spec.fallbacks == ("sec_filing_search", "financial_data_api", "web_search")


def test_the_arguments_normalise_the_ticker_and_refuse_nonsense() -> None:
    assert CompanyProfileArgs(ticker=" brk.b ").ticker == "BRK.B"
    for bad in ("", "  ", "AA PL", "A$B", "x" * 17):
        with pytest.raises(ValueError, match=r"ticker|at most|at least"):
            CompanyProfileArgs(ticker=bad)


async def test_create_wires_the_production_sources_and_aclose_closes_what_it_built() -> None:
    import httpx

    tool = CompanyProfileTool.create(profile_settings())
    assert isinstance(tool, CompanyProfileTool)
    assert len(tool._closers) == 2
    http, edgar = tool._closers
    await tool.aclose()
    assert isinstance(http, httpx.AsyncClient)
    assert http.is_closed
    async with httpx.AsyncClient() as shared:
        borrowed = CompanyProfileTool.create(profile_settings(), http=shared)
        assert len(borrowed._closers) == 1  # only the EdgarClient it built
        await borrowed.aclose()
        assert not shared.is_closed
    del edgar
