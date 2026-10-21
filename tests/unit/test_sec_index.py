"""Tests for SEC's registry and filing-index parsers (:mod:`tools.sec_index`)."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from ara.errors import SchemaValidationError
from tools.sec_index import (
    older_files,
    parse_filing_block,
    parse_tickers,
    tickers_from_cache,
    tickers_to_cache,
)


# --------------------------------------------------------------------------- tickers
def tickers_payload() -> dict[str, Any]:
    return {
        "0": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"},
        "1": {"cik_str": 320193, "ticker": "aapl", "title": "Apple Inc."},
        "2": {"cik_str": 1067983, "ticker": "BRK-B", "title": "BERKSHIRE HATHAWAY INC"},
    }


def test_a_ticker_maps_to_a_zero_padded_ten_digit_cik() -> None:
    mapping = parse_tickers(tickers_payload())
    assert mapping["AAPL"].cik == "0000320193"
    assert mapping["NVDA"].name == "NVIDIA CORP"


def test_tickers_are_upper_cased() -> None:
    assert "AAPL" in parse_tickers(tickers_payload())


def test_a_ticker_listed_twice_keeps_the_first_row() -> None:
    """Several share classes can list one ticker string across rows; the first is stable."""
    payload = {
        "0": {"cik_str": 1, "ticker": "DUP", "title": "First"},
        "1": {"cik_str": 2, "ticker": "DUP", "title": "Second"},
    }
    assert parse_tickers(payload)["DUP"].name == "First"


def test_an_unusable_row_is_skipped() -> None:
    payload = {
        "0": {"ticker": "X"},
        "1": {"cik_str": "nan", "ticker": "Y", "title": "t"},
        **tickers_payload(),
    }
    assert set(parse_tickers(payload)) == {"NVDA", "AAPL", "BRK-B"}


def test_a_file_with_no_usable_rows_is_a_schema_error() -> None:
    with pytest.raises(SchemaValidationError, match="no usable rows"):
        parse_tickers({"0": {"nope": 1}})


def test_a_non_object_file_is_a_schema_error() -> None:
    with pytest.raises(SchemaValidationError, match="not an object"):
        parse_tickers([1, 2, 3])


def test_the_ticker_map_survives_a_cache_round_trip() -> None:
    mapping = parse_tickers(tickers_payload())
    assert tickers_from_cache(tickers_to_cache(mapping)) == mapping


def test_the_file_order_survives_a_cache_that_sorts_object_keys() -> None:
    mapping = parse_tickers(
        {
            "0": {"cik_str": 19617, "ticker": "JPM", "title": "JPMORGAN CHASE & CO"},
            "1": {"cik_str": 19617, "ticker": "AMJB", "title": "JPMORGAN CHASE & CO"},
        }
    )
    stored = json.loads(json.dumps(tickers_to_cache(mapping), sort_keys=True))
    rebuilt = tickers_from_cache(stored)
    assert rebuilt is not None
    assert list(rebuilt) == ["JPM", "AMJB"]


def test_an_older_cache_entry_that_lost_the_order_is_not_used() -> None:
    assert (
        tickers_from_cache({"by_ticker": {"AMJB": ["0000019617", "JPMORGAN CHASE & CO"]}}) is None
    )


# --------------------------------------------------------------------------- filing index
def block(**columns: list[Any]) -> dict[str, list[Any]]:
    base: dict[str, list[Any]] = {
        "accessionNumber": ["0000320193-25-000079", "0000320193-25-000050"],
        "form": ["10-K", "10-Q"],
        "filingDate": ["2025-10-31", "2025-08-01"],
        "reportDate": ["2025-09-27", "2025-06-28"],
        "primaryDocument": ["aapl-20250927.htm", "aapl-20250628.htm"],
        "items": ["", ""],
        "isInlineXBRL": [1, 1],
        "size": [1520316, 800000],
    }
    base.update(columns)
    return base


def test_parallel_columns_become_rows() -> None:
    first, second = parse_filing_block(block())
    assert (first.accession, first.form, first.filing_date) == (
        "0000320193-25-000079",
        "10-K",
        date(2025, 10, 31),
    )
    assert first.report_date == date(2025, 9, 27)
    assert first.primary_document == "aapl-20250927.htm"
    assert first.is_inline_xbrl is True
    assert first.size == 1520316
    assert second.form == "10-Q"


def test_blank_optional_columns_become_none() -> None:
    (row,) = parse_filing_block(
        block(
            accessionNumber=["0000320193-25-000079"],
            reportDate=[""],
            items=[""],
            size=[""],
            form=["10-K"],
            filingDate=["2025-10-31"],
            primaryDocument=["a.htm"],
            isInlineXBRL=[0],
        )
    )
    assert row.report_date is None
    assert row.items is None
    assert row.size is None
    assert row.is_inline_xbrl is False


def test_a_short_or_missing_column_degrades_to_none_instead_of_failing() -> None:
    (row, other) = parse_filing_block(block(primaryDocument=["only-one.htm"]))
    assert row.primary_document == "only-one.htm"
    assert other.primary_document is None


def test_a_row_too_malformed_to_cite_is_skipped_not_fatal() -> None:
    rows = parse_filing_block(block(filingDate=["not-a-date", "2025-08-01"]))
    assert [r.form for r in rows] == ["10-Q"]


def test_a_malformed_accession_number_is_skipped() -> None:
    rows = parse_filing_block(block(accessionNumber=["bad", "0000320193-25-000050"]))
    assert [r.accession for r in rows] == ["0000320193-25-000050"]


def test_an_empty_block_yields_no_rows() -> None:
    assert parse_filing_block({}) == []


# --------------------------------------------------------------------------- archived pages
def test_archived_index_pages_are_listed_with_their_date_ranges() -> None:
    document = {
        "filings": {
            "files": [
                {
                    "name": "CIK0000320193-submissions-001.json",
                    "filingFrom": "1994-01-26",
                    "filingTo": "2015-09-08",
                }
            ]
        }
    }
    (page,) = older_files(document)
    assert page.name == "CIK0000320193-submissions-001.json"
    assert (page.filing_from, page.filing_to) == (date(1994, 1, 26), date(2015, 9, 8))


def test_a_malformed_archive_entry_is_skipped() -> None:
    assert (
        older_files(
            {
                "filings": {
                    "files": [{"name": "x"}, {"name": "y", "filingFrom": "bad", "filingTo": "bad"}]
                }
            }
        )
        == []
    )


def test_a_document_with_no_archive_list_has_no_older_pages() -> None:
    assert older_files({}) == []
