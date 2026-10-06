"""Ranking maths for ``peer_comparison``: competition ranking, ties, direction, exclusions (P13).

Every expected rank and statistic is worked out by hand in the test.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from ara.models.enums import Unit
from tools.peer_models import MatrixCell
from tools.peer_rank import rank_cells, reference_currency


def cell(
    ticker: str,
    value: str | None,
    *,
    unit: Unit = Unit.CURRENCY,
    currency: str | None = "USD",
) -> MatrixCell:
    if value is None:
        return MatrixCell(ticker=ticker, reason="not available")
    return MatrixCell(
        ticker=ticker,
        value=Decimal(value),
        unit=unit,
        currency=currency if unit is Unit.CURRENCY else None,
        period_end=date(2025, 12, 31),
        provider="fmp",
    )


def ranks(
    cells: list[MatrixCell], *, ascending: bool = False, subject: str = "A"
) -> dict[str, int | None]:
    entries, _ = rank_cells(cells, ascending=ascending, subject=subject)
    return {e.ticker: e.rank for e in entries}


def test_descending_ranks_put_the_highest_value_first() -> None:
    assert ranks([cell("A", "10"), cell("B", "30"), cell("C", "20")]) == {"A": 3, "B": 1, "C": 2}


def test_ascending_ranks_put_the_lowest_value_first() -> None:
    assert ranks([cell("A", "10"), cell("B", "30"), cell("C", "20")], ascending=True) == {
        "A": 1,
        "B": 3,
        "C": 2,
    }


def test_a_tie_shares_a_rank_and_the_next_rank_is_skipped() -> None:
    """Values 30, 20, 20, 10 rank 1, 2, 2, 4 - standard competition ranking."""
    found = ranks([cell("A", "30"), cell("B", "20"), cell("C", "20"), cell("D", "10")])
    assert found == {"A": 1, "B": 2, "C": 2, "D": 4}


def test_tied_companies_name_each_other_and_only_each_other() -> None:
    entries, _ = rank_cells(
        [cell("A", "30"), cell("B", "20"), cell("C", "20"), cell("D", "20")],
        ascending=False,
        subject="A",
    )
    by = {e.ticker: e for e in entries}
    assert by["A"].tied_with == ()
    assert set(by["B"].tied_with) == {"C", "D"}
    assert set(by["D"].tied_with) == {"B", "C"}


def test_a_three_way_tie_at_the_top_leaves_the_next_company_fourth() -> None:
    assert ranks([cell(t, "5") for t in "ABC"] + [cell("D", "1")]) == {
        "A": 1,
        "B": 1,
        "C": 1,
        "D": 4,
    }


def test_ties_are_exact_equality_so_values_a_hair_apart_do_not_tie() -> None:
    found = ranks([cell("A", "0.5000001", unit=Unit.RATIO), cell("B", "0.5", unit=Unit.RATIO)])
    assert found == {"A": 1, "B": 2}


def test_trailing_zeros_do_not_break_a_tie() -> None:
    assert ranks([cell("A", "1.50", unit=Unit.RATIO), cell("B", "1.5", unit=Unit.RATIO)]) == {
        "A": 1,
        "B": 1,
    }


def test_a_company_with_no_value_is_not_ranked_and_says_why() -> None:
    entries, stats = rank_cells([cell("A", "10"), cell("B", None)], ascending=False, subject="A")
    missing = next(e for e in entries if e.ticker == "B")
    assert missing.rank is None
    assert missing.reason == "not available"
    assert stats.n_ranked == 1


def test_a_missing_value_does_not_change_the_others_ranks() -> None:
    assert ranks([cell("A", "10"), cell("B", None), cell("C", "20")]) == {"A": 2, "B": None, "C": 1}


def test_a_currency_amount_in_another_currency_is_excluded_not_converted() -> None:
    entries, stats = rank_cells(
        [cell("A", "100"), cell("B", "999", currency="EUR"), cell("C", "50")],
        ascending=False,
        subject="A",
    )
    by = {e.ticker: e for e in entries}
    assert by["B"].rank is None
    assert "EUR" in (by["B"].reason or "")
    assert "USD" in (by["B"].reason or "")
    assert "no exchange-rate conversion" in (by["B"].reason or "")
    assert (by["A"].rank, by["C"].rank) == (1, 2)
    assert stats.n_ranked == 2


def test_a_ratio_is_ranked_across_currencies_because_it_has_none() -> None:
    cells = [cell("A", "0.4", unit=Unit.RATIO), cell("B", "0.6", unit=Unit.RATIO)]
    assert ranks(cells) == {"A": 2, "B": 1}


def test_the_reference_currency_is_the_subjects_else_the_most_common() -> None:
    cells = [cell("A", "1", currency="EUR"), cell("B", "1"), cell("C", "1")]
    assert reference_currency(cells, "A") == "EUR"
    assert reference_currency(cells, "Z") == "USD"
    assert reference_currency([cell("A", None)], "A") is None


def test_stats_are_the_minimum_median_and_maximum_of_the_ranked_values() -> None:
    _, stats = rank_cells(
        [cell("A", "10"), cell("B", "40"), cell("C", "20")], ascending=False, subject="A"
    )
    assert (stats.minimum, stats.median, stats.maximum, stats.n_ranked) == (
        Decimal(10),
        Decimal(20),
        Decimal(40),
        3,
    )


def test_the_median_of_an_even_count_is_the_mean_of_the_middle_pair() -> None:
    _, stats = rank_cells(
        [cell("A", "10"), cell("B", "20"), cell("C", "40"), cell("D", "50")],
        ascending=False,
        subject="A",
    )
    assert stats.median == Decimal(30)


def test_with_nothing_to_rank_the_statistics_are_empty_not_zero() -> None:
    entries, stats = rank_cells([cell("A", None), cell("B", None)], ascending=False, subject="A")
    assert stats.n_ranked == 0
    assert stats.minimum is None
    assert stats.median is None
    assert all(e.rank is None for e in entries)


def test_a_single_company_is_ranked_first_of_one() -> None:
    entries, stats = rank_cells([cell("A", "7")], ascending=False, subject="A")
    assert entries[0].rank == 1
    assert stats.n_ranked == 1
    assert stats.median == Decimal(7)


@pytest.mark.parametrize("ascending", [False, True])
def test_negative_values_rank_as_numbers_not_as_magnitudes(ascending: bool) -> None:
    found = ranks([cell("A", "-5"), cell("B", "3"), cell("C", "-1")], ascending=ascending)
    assert found == ({"A": 1, "B": 3, "C": 2} if ascending else {"A": 3, "B": 1, "C": 2})


def test_entries_come_back_in_the_cells_order() -> None:
    entries, _ = rank_cells(
        [cell("Z", "1"), cell("A", "2"), cell("M", None)], ascending=False, subject="Z"
    )
    assert [e.ticker for e in entries] == ["Z", "A", "M"]
