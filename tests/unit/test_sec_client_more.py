"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

import gzip
from datetime import date

import httpx
import pytest
import respx

from ara.cache import SqliteCache
from ara.errors import (
    DataQualityError,
    EntityNotFoundError,
    FilingNotFoundError,
    SchemaValidationError,
)
from ara.models.enums import ErrorClass
from ara.ratelimit import ProviderRateLimiter
from tests.component.sec_support import sec_settings
from tests.fixtures.tools import FakeClock
from tests.unit.test_sec_client_support import (
    DOC_URL,
    OLDER,
    OLDER_URL,
    SUBS_URL,
    TICKERS,
    TICKERS_URL,
    BrokenCache,
    Endless,
    broken_cache,  # noqa: F401
    cache,  # noqa: F401
    clock,  # noqa: F401
    limiter,  # noqa: F401
    make,
    router,  # noqa: F401
    sleeper,  # noqa: F401
    submissions_doc,
)
from tools.sec_client import (
    MAX_DOCUMENT_BYTES,
    EdgarClient,
)
from tools.sec_index import FilingRecord


# =========================================================================== documents
async def test_a_document_declared_larger_than_the_cap_is_refused_without_downloading_it(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(
        return_value=httpx.Response(
            200, headers={"content-length": str(MAX_DOCUMENT_BYTES + 1)}, content=b"x"
        )
    )
    async with make(clock, limiter) as client:
        with pytest.raises(DataQualityError, match="cap"):
            await client.get_document(DOC_URL)


async def test_a_stream_with_no_declared_length_is_abandoned_at_the_cap(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    """Enforced *while* streaming, so a hostile or broken response cannot fill memory."""
    body = Endless()
    router.route().mock(return_value=httpx.Response(200, stream=body))
    async with make(clock, limiter, max_document_bytes=10 * 1024) as client:
        with pytest.raises(DataQualityError):
            await client.get_document(DOC_URL)
    assert body.pulled < 20, "the download must stop near the cap, not run to completion"


async def test_a_gzip_document_is_decoded_and_the_cap_applies_to_decoded_size(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    """A compression bomb is a small download that expands; the cap must see the expanded bytes."""
    html = b"<html>" + b"A" * 50_000 + b"</html>"
    router.route().mock(
        return_value=httpx.Response(
            200, content=gzip.compress(html), headers={"content-encoding": "gzip"}
        )
    )
    async with make(clock, limiter) as client:
        text, raw = await client.get_document(DOC_URL)
        assert raw == html
        assert text.startswith("<html>")
    async with make(clock, limiter, max_document_bytes=10_000) as client:
        with pytest.raises(DataQualityError):
            await client.get_document(DOC_URL)


async def test_a_document_is_decoded_with_its_declared_charset(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(
        return_value=httpx.Response(
            200,
            content="café".encode("latin-1"),
            headers={"content-type": "text/html; charset=latin-1"},
        )
    )
    async with make(clock, limiter) as client:
        text, _ = await client.get_document(DOC_URL)
    assert text == "café"


async def test_a_filing_with_no_primary_document_is_filing_not_found(
    clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    async with make(clock, limiter) as client:
        with pytest.raises(FilingNotFoundError, match="no primary document"):
            await client.fetch_filing(
                "320193",
                FilingRecord(
                    accession="0000320193-25-000079", form="10-K", filing_date=date(2025, 10, 31)
                ),
            )


def test_the_document_url_follows_the_archives_layout(clock: FakeClock) -> None:
    client = EdgarClient(sec_settings(), clock=clock)
    assert client.document_url("0000320193", "0000320193-25-000079", "aapl.htm") == DOC_URL.replace(
        "aapl-20250927.htm", "aapl.htm"
    )


# =========================================================================== ticker resolution
async def test_a_ticker_resolves_to_its_registrant(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter) as client:
        ref = await client.resolve_ticker(" aapl ")
    assert (ref.ticker, ref.cik, ref.name) == ("AAPL", "0000320193", "Apple Inc.")


async def test_a_class_share_written_with_a_dot_resolves_to_its_dashed_ticker(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    """EDGAR lists Berkshire's B shares as ``BRK-B``; users write ``BRK.B``."""
    router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter) as client:
        assert (await client.resolve_ticker("BRK.B")).cik == "0001067983"


async def test_an_unknown_ticker_is_entity_not_found_and_says_why_it_might_be(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter) as client:
        with pytest.raises(EntityNotFoundError) as caught:
            await client.resolve_ticker("ZZZZ")
    message = str(caught.value)
    assert "ZZZZ" in message
    assert "private" in message
    assert "newly listed" in message
    assert caught.value.error_class is ErrorClass.QUALITY
    assert caught.value.context["ticker"] == "ZZZZ"


async def test_the_ticker_file_is_fetched_once_and_then_served_from_memory(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    route = router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter) as client:
        await client.resolve_ticker("AAPL")
        await client.resolve_ticker("BRK-B")
    assert route.call_count == 1


async def test_the_memoised_ticker_map_expires_after_seven_days(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    route = router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter) as client:
        await client.resolve_ticker("AAPL")
        clock.advance(7 * 86400 - 1)
        await client.resolve_ticker("AAPL")
        assert route.call_count == 1
        clock.advance(2)
        await client.resolve_ticker("AAPL")
    assert route.call_count == 2


async def test_the_ticker_map_is_shared_through_the_cache_across_clients(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    cache: SqliteCache,
) -> None:
    """The 7-day cache from the prompt: a second process pays no request for the 800 KB file."""
    route = router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter, cache=cache) as first:
        await first.resolve_ticker("AAPL")
    async with make(clock, limiter, cache=cache) as second:
        assert (await second.resolve_ticker("AAPL")).name == "Apple Inc."
    assert route.call_count == 1


async def test_the_cached_ticker_map_expires_with_its_seven_day_ttl(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    cache: SqliteCache,
) -> None:
    route = router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    assert cache.ttl_for("sec_company_tickers") == 7 * 86400
    async with make(clock, limiter, cache=cache) as first:
        await first.resolve_ticker("AAPL")
    clock.advance(7 * 86400 + 1)
    async with make(clock, limiter, cache=cache) as second:
        await second.resolve_ticker("AAPL")
    assert route.call_count == 2


async def test_a_broken_cache_degrades_to_a_live_fetch(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    broken_cache: BrokenCache,
) -> None:
    router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter, cache=broken_cache) as client:
        assert (await client.resolve_ticker("AAPL")).cik == "0000320193"


async def test_submissions_carry_identity_facts_and_filings(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(SUBS_URL).mock(return_value=httpx.Response(200, json=submissions_doc()))
    async with make(clock, limiter) as client:
        subs = await client.submissions("320193")
    assert (subs.cik, subs.name, subs.sic, subs.fiscal_year_end) == (
        "0000320193",
        "Apple Inc.",
        "3571",
        "0926",
    )
    assert subs.exchanges == ("Nasdaq",)
    assert subs.filings[0].accession == "0000320193-25-000079"


async def test_a_company_with_no_submissions_record_is_entity_not_found(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(SUBS_URL).mock(return_value=httpx.Response(404))
    async with make(clock, limiter) as client:
        with pytest.raises(EntityNotFoundError, match="0000320193"):
            await client.submissions("320193")


async def test_archived_index_pages_are_not_fetched_for_a_plain_latest_lookup(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(SUBS_URL).mock(return_value=httpx.Response(200, json=submissions_doc(older=[OLDER])))
    older = router.get(OLDER_URL).mock(return_value=httpx.Response(200, json={}))
    async with make(clock, limiter) as client:
        await client.submissions("320193")
    assert older.call_count == 0


@pytest.mark.parametrize(
    ("year", "accession", "fetched"),
    [
        (2014, None, True),
        (2015, None, True),
        (2016, None, False),
        (2025, None, False),
        (None, "0001193125-14-383437", True),
        (None, "0000320193-25-000079", False),
        (None, "0000320193-95-000016", True),  # two-digit 95 means 1995, not 2095
    ],
)
async def test_an_archived_page_is_fetched_only_when_the_lookup_could_need_it(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    year: int | None,
    accession: str | None,
    fetched: bool,
) -> None:
    router.get(SUBS_URL).mock(return_value=httpx.Response(200, json=submissions_doc(older=[OLDER])))
    page = router.get(OLDER_URL).mock(
        return_value=httpx.Response(200, json={"accessionNumber": []})
    )
    async with make(clock, limiter) as client:
        await client.submissions("320193", year=year, accession=accession)
    assert (page.call_count == 1) is fetched


async def test_filings_from_an_archived_page_are_merged_into_the_index(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(SUBS_URL).mock(return_value=httpx.Response(200, json=submissions_doc(older=[OLDER])))
    router.get(OLDER_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "accessionNumber": ["0001193125-14-383437"],
                "form": ["10-K"],
                "filingDate": ["2014-10-27"],
                "reportDate": ["2014-09-27"],
                "primaryDocument": ["d783162d10k.htm"],
            },
        )
    )
    async with make(clock, limiter) as client:
        subs = await client.submissions("320193", year=2014)
    assert {f.accession for f in subs.filings} == {"0000320193-25-000079", "0001193125-14-383437"}


async def test_the_submissions_index_is_cached_across_calls(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    cache: SqliteCache,
) -> None:
    route = router.get(SUBS_URL).mock(return_value=httpx.Response(200, json=submissions_doc()))
    async with make(clock, limiter, cache=cache) as client:
        await client.submissions("320193")
        await client.submissions("320193")
    assert route.call_count == 1


# =========================================================================== XBRL endpoints
async def test_xbrl_endpoints_use_the_zero_padded_cik(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    facts = router.get("https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json").mock(
        return_value=httpx.Response(200, json={"facts": {}})
    )
    concept = router.get(
        "https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/Revenues.json"
    ).mock(return_value=httpx.Response(200, json={"tag": "Revenues"}))
    async with make(clock, limiter) as client:
        await client.company_facts("320193")
        await client.company_concept("0000320193", "Revenues")
    assert facts.call_count == 1
    assert concept.call_count == 1


async def test_a_non_object_xbrl_payload_is_a_schema_error(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(return_value=httpx.Response(200, json=[1, 2]))
    async with make(clock, limiter) as client:
        with pytest.raises(SchemaValidationError):
            await client.company_facts("320193")
        with pytest.raises(SchemaValidationError):
            await client.company_concept("320193", "Revenues")
