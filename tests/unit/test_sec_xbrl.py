"""Tests for the XBRL fact helper (:mod:`tools.sec_xbrl`).

The two data traps documented in the module are each pinned by a test built from the shape the live
API returned, so a "tidy-up" that groups by fiscal year or collapses repeated filings fails here
rather than in a restatement check three prompts later.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from ara.errors import SchemaValidationError
from tools.sec_xbrl import (
    XbrlSeries,
    parse_company_concept,
    parse_company_facts,
    select_series,
)

CONCEPT = "RevenueFromContractWithCustomerExcludingAssessedTax"


def fact(
    val: Any,
    end: str,
    *,
    start: str | None = None,
    accn: str = "0001321655-26-000011",
    form: str = "10-K",
    filed: str = "2026-02-17",
    fy: int | None = 2025,
    fp: str | None = "FY",
    frame: str | None = None,
) -> dict[str, Any]:
    """One fact row in SEC's shape."""
    row: dict[str, Any] = {"end": end, "val": val, "accn": accn, "fy": fy, "fp": fp, "form": form}
    row["filed"] = filed
    if start:
        row["start"] = start
    if frame:
        row["frame"] = frame
    return row


def facts_payload(
    rows: list[dict[str, Any]], *, tag: str = CONCEPT, unit: str = "USD"
) -> dict[str, Any]:
    """Wrap rows as a ``companyfacts`` response."""
    return {
        "cik": 1321655,
        "entityName": "Example Corp",
        "facts": {"us-gaap": {tag: {"label": "Revenue", "units": {unit: rows}}}},
    }


# ------------------------------------------------------------------- repetition vs restatement
def test_a_period_reported_by_several_filings_is_one_series_with_every_observation() -> None:
    """FY2019 revenue appears in three 10-Ks; collapsing them would discard the filing history."""
    rows = [
        fact(
            742555000,
            "2019-12-31",
            start="2019-01-01",
            accn="0001193125-21-060650",
            filed="2021-02-26",
            fy=2020,
        ),
        fact(
            742555000,
            "2019-12-31",
            start="2019-01-01",
            accn="0001193125-22-050913",
            filed="2022-02-24",
            fy=2021,
        ),
        fact(
            742555000,
            "2019-12-31",
            start="2019-01-01",
            accn="0001193125-23-049000",
            filed="2023-02-21",
            fy=2022,
        ),
    ]
    (series,) = parse_company_facts(facts_payload(rows))
    assert series.filing_count == 3
    assert [obs.filed for obs in series.observations] == sorted(
        obs.filed for obs in series.observations
    )


def test_repetition_is_not_a_restatement() -> None:
    rows = [
        fact(
            100, "2024-12-31", start="2024-01-01", accn="0000000001-25-000001", filed="2025-02-01"
        ),
        fact(
            100, "2024-12-31", start="2024-01-01", accn="0000000001-26-000001", filed="2026-02-01"
        ),
    ]
    (series,) = parse_company_facts(facts_payload(rows))
    assert series.restated is False


def test_two_filings_disagreeing_about_a_period_is_a_restatement_signal() -> None:
    """Real shape: PLTR AccruedLiabilitiesCurrent at 2025-12-31, 355.6M then 409.5M."""
    rows = [
        fact(355624000, "2025-12-31", accn="0001321655-26-000011", form="10-K", filed="2026-02-17"),
        fact(409552000, "2025-12-31", accn="0001321655-26-000041", form="10-Q", filed="2026-08-04"),
    ]
    (series,) = parse_company_facts(facts_payload(rows, tag="AccruedLiabilitiesCurrent"))
    assert series.restated is True
    assert series.latest == Decimal("409552000"), "latest means most recently filed, not largest"
    assert series.observations[0].value == Decimal("355624000")


def test_observations_are_ordered_by_filing_date_regardless_of_input_order() -> None:
    rows = [
        fact(2, "2024-12-31", start="2024-01-01", accn="0000000001-26-000001", filed="2026-02-01"),
        fact(1, "2024-12-31", start="2024-01-01", accn="0000000001-25-000001", filed="2025-02-01"),
    ]
    (series,) = parse_company_facts(facts_payload(rows))
    assert [obs.value for obs in series.observations] == [Decimal(1), Decimal(2)]


def test_an_exact_repeat_within_one_filing_is_deduplicated() -> None:
    rows = [fact(5, "2024-12-31", start="2024-01-01"), fact(5, "2024-12-31", start="2024-01-01")]
    (series,) = parse_company_facts(facts_payload(rows))
    assert len(series.observations) == 1


# --------------------------------------------------------------------------- period identity
def test_series_are_keyed_on_the_period_not_on_the_filings_fiscal_year() -> None:
    """``fy`` is the *filing's* year: a FY2019 comparative in the FY2021 10-K says 2021."""
    rows = [
        fact(10, "2019-12-31", start="2019-01-01", fy=2021, accn="0000000001-22-000001"),
        fact(20, "2020-12-31", start="2020-01-01", fy=2021, accn="0000000001-22-000001"),
        fact(30, "2021-12-31", start="2021-01-01", fy=2021, accn="0000000001-22-000001"),
    ]
    series = parse_company_facts(facts_payload(rows))
    assert [s.period_end for s in series] == [
        date(2019, 12, 31),
        date(2020, 12, 31),
        date(2021, 12, 31),
    ]
    assert {obs.filing_fiscal_year for s in series for obs in s.observations} == {2021}


def test_series_are_ordered_by_period_end() -> None:
    rows = [fact(3, "2023-12-31", start="2023-01-01"), fact(1, "2021-12-31", start="2021-01-01")]
    series = parse_company_facts(facts_payload(rows))
    assert [s.period_end.year for s in series] == [2021, 2023]


def test_the_same_dates_in_different_units_are_separate_series() -> None:
    payload = {
        "facts": {
            "us-gaap": {
                "EPS": {
                    "units": {
                        "USD/shares": [fact("1.5", "2024-12-31", start="2024-01-01")],
                        "USD": [fact(9, "2024-12-31", start="2024-01-01")],
                    }
                }
            }
        }
    }
    assert {s.unit for s in parse_company_facts(payload)} == {"USD", "USD/shares"}


# --------------------------------------------------------------------------- classification
@pytest.mark.parametrize(
    ("start", "end", "kind"),
    [
        ("2024-01-01", "2024-12-31", "annual"),
        ("2023-09-25", "2024-09-28", "annual"),
        ("2024-01-01", "2024-03-31", "quarterly"),
        ("2024-01-01", "2024-09-30", "other"),
        (None, "2024-12-31", "instant"),
    ],
)
def test_periods_are_classified(start: str | None, end: str, kind: str) -> None:
    """A nine-month year-to-date figure is neither annual nor quarterly and must not pose as one."""
    (series,) = parse_company_facts(facts_payload([fact(1, end, start=start)]))
    assert series.kind == kind


def test_values_are_decimals_exactly_as_filed() -> None:
    """A float would turn 0.1 + 0.2 into noise; a Decimal keeps what the filer wrote."""
    (series,) = parse_company_facts(facts_payload([fact("0.1", "2024-12-31", start="2024-01-01")]))
    assert series.latest == Decimal("0.1")
    (floaty,) = parse_company_facts(facts_payload([fact(0.1, "2024-12-31", start="2024-01-01")]))
    assert floaty.latest == Decimal("0.1")


# --------------------------------------------------------------------------- extraction
def test_requested_concepts_filter_the_namespace() -> None:
    payload = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [fact(1, "2024-12-31", start="2024-01-01")]}},
                "Assets": {"units": {"USD": [fact(2, "2024-12-31")]}},
            }
        }
    }
    assert [s.concept for s in parse_company_facts(payload, concepts=["Assets"])] == ["Assets"]


def test_a_concept_the_company_never_reported_is_simply_absent() -> None:
    assert parse_company_facts(facts_payload([fact(1, "2024-12-31")]), concepts=["Nope"]) == ()


def test_an_unknown_taxonomy_yields_nothing() -> None:
    assert parse_company_facts(facts_payload([fact(1, "2024-12-31")]), taxonomy="ifrs-full") == ()


def test_a_malformed_row_is_skipped_without_losing_the_rest() -> None:
    """One unreadable row in tens of thousands must not discard the file."""
    rows: list[Any] = [
        {"end": "not-a-date", "val": 1, "accn": "x", "form": "10-K", "filed": "2025-01-01"},
        {"val": 1},
        "garbage",
        fact(7, "2024-12-31", start="2024-01-01"),
    ]
    (series,) = parse_company_facts(facts_payload(rows))
    assert series.latest == Decimal(7)


def test_a_payload_without_a_facts_object_is_a_schema_error() -> None:
    with pytest.raises(SchemaValidationError, match="facts"):
        parse_company_facts({"cik": 1})


def test_company_concept_parses_the_single_concept_shape() -> None:
    payload = {
        "cik": 320193,
        "taxonomy": "us-gaap",
        "tag": CONCEPT,
        "label": "Revenue",
        "units": {"USD": [fact(1, "2024-09-28", start="2023-10-01", accn="0000320193-24-000123")]},
    }
    (series,) = parse_company_concept(payload)
    assert (series.taxonomy, series.concept, series.label) == ("us-gaap", CONCEPT, "Revenue")


@pytest.mark.parametrize("payload", [{}, {"taxonomy": "us-gaap", "tag": "X"}, {"units": {}}])
def test_a_company_concept_payload_missing_its_identity_is_a_schema_error(
    payload: dict[str, Any],
) -> None:
    with pytest.raises(SchemaValidationError):
        parse_company_concept(payload)


def test_a_series_must_hold_at_least_one_observation() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        XbrlSeries(
            taxonomy="us-gaap",
            concept="X",
            unit="USD",
            period_end=date(2024, 1, 1),
            observations=(),
        )


# --------------------------------------------------------------------------- selection
def sample_series() -> tuple[XbrlSeries, ...]:
    rows = [
        fact(1, "2022-12-31", start="2022-01-01", accn="0000000001-23-000001", filed="2023-02-01"),
        fact(2, "2023-12-31", start="2023-01-01", accn="0000000001-24-000001", filed="2024-02-01"),
        fact(3, "2023-12-31", start="2023-01-01", accn="0000000001-25-000001", filed="2025-02-01"),
        fact(
            4,
            "2024-03-31",
            start="2024-01-01",
            accn="0000000001-24-000002",
            form="10-Q",
            filed="2024-05-01",
        ),
    ]
    return parse_company_facts(facts_payload(rows))


def test_select_by_kind() -> None:
    assert {s.period_end.year for s in select_series(sample_series(), kind="annual")} == {
        2022,
        2023,
    }
    assert len(select_series(sample_series(), kind="quarterly")) == 1


def test_select_by_unit_and_since() -> None:
    assert select_series(sample_series(), unit="EUR") == ()
    assert [s.period_end for s in select_series(sample_series(), since=date(2024, 1, 1))] == [
        date(2024, 3, 31)
    ]


def test_selecting_by_accession_keeps_every_filings_observations() -> None:
    """The restatement signal must survive the filter: FY2023 was reported by two filings."""
    kept = select_series(sample_series(), accession="0000000001-24-000001")
    (fy2023,) = (s for s in kept if s.period_end == date(2023, 12, 31))
    assert fy2023.filing_count == 2
    assert fy2023.restated is True


def test_selecting_by_an_unreported_accession_yields_nothing() -> None:
    assert select_series(sample_series(), accession="0000000009-99-999999") == ()


# --------------------------------------------------------------------------- serialisation
def test_a_dumped_series_validates_again_with_its_derived_fields_present() -> None:
    """The tool pipeline validates every result against the output model, so the dump must load."""
    rows = [
        fact(1, "2024-12-31", start="2024-01-01", accn="0000000001-25-000001", filed="2025-02-01"),
        fact(2, "2024-12-31", start="2024-01-01", accn="0000000001-26-000001", filed="2026-02-01"),
    ]
    (series,) = parse_company_facts(facts_payload(rows))
    dumped = series.model_dump(mode="json")
    assert dumped["restated"] is True
    assert dumped["kind"] == "annual"
    assert dumped["filing_count"] == 2
    assert XbrlSeries.model_validate(dumped) == series


def test_the_derived_fields_are_recomputed_not_trusted_from_input() -> None:
    """A payload claiming ``restated=False`` for disagreeing observations must not be believed."""
    rows = [
        fact(1, "2024-12-31", start="2024-01-01", accn="0000000001-25-000001", filed="2025-02-01"),
        fact(2, "2024-12-31", start="2024-01-01", accn="0000000001-26-000001", filed="2026-02-01"),
    ]
    (series,) = parse_company_facts(facts_payload(rows))
    forged = {**series.model_dump(mode="json"), "restated": False, "kind": "quarterly"}
    rebuilt = XbrlSeries.model_validate(forged)
    assert rebuilt.restated is True
    assert rebuilt.kind == "annual"


def test_validating_an_existing_series_instance_returns_it_unchanged() -> None:
    (series,) = parse_company_facts(facts_payload([fact(1, "2024-12-31", start="2024-01-01")]))
    assert XbrlSeries.model_validate(series) == series


@pytest.mark.parametrize(
    "node",
    ["not a mapping", {"label": "x"}, {"units": "not a mapping"}, {"units": {"USD": "no rows"}}],
)
def test_a_concept_node_that_is_not_shaped_like_one_yields_no_series(node: object) -> None:
    payload = {"facts": {"us-gaap": {"Weird": node}}}
    assert parse_company_facts(payload) == ()


def test_a_non_mapping_input_is_rejected_by_the_model_not_swallowed() -> None:
    with pytest.raises(ValueError, match="XbrlSeries"):
        XbrlSeries.model_validate("not a series")
