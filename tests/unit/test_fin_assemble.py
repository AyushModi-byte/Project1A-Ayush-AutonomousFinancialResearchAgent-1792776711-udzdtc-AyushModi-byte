"""Tests for the assembly step (:mod:`tools.fin_assemble`): alignment, derivation, validation.

Raw rows are built by hand here so each rule - derived free cash flow, derived margins, the
no-default-currency rule, period alignment across providers - is isolated. The same rules are then
exercised end to end on real recordings in ``tests/component/test_fin_tool.py``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from ara.models.enums import FiscalConvention, Scale, Unit
from tools.fin_assemble import assemble
from tools.fin_metrics import METRICS, metrics_for
from tools.fin_providers import FetchRequest, ProviderFetch, RawPeriod, RawValue

END = date(2026, 6, 30)


def val(
    metric: str,
    value: str,
    *,
    unit: Unit = Unit.CURRENCY,
    field: str = "f",
    gaap: bool | None = True,
    **extra: object,
) -> RawValue:
    return RawValue(
        metric=metric,
        value=Decimal(value),
        unit=unit,
        source_field=field,
        gaap=gaap,
        **extra,  # type: ignore[arg-type]
    )


def fetch(
    provider: str,
    *periods: RawPeriod,
    requested: int = 5,
) -> ProviderFetch:
    return ProviderFetch(
        provider=provider,  # type: ignore[arg-type]
        periods=list(periods),
        requested=requested,
    )


def period(
    end: date = END, *values: RawValue, currency: str | None = "USD", **kw: object
) -> RawPeriod:
    return RawPeriod(end=end, currency=currency, values=list(values), **kw)  # type: ignore[arg-type]


def request(statement: str = "income", *, ratios: bool = False, count: int = 5) -> FetchRequest:
    metrics = (
        tuple(m for m in METRICS if m.statement in {"income", "balance"})
        if ratios
        else metrics_for(statement)  # type: ignore[arg-type]
    )
    return FetchRequest(
        ticker="X",
        statement_type="ratios" if ratios else statement,  # type: ignore[arg-type]
        kind="annual",
        count=count,
        metrics=metrics,
        want_ratios=ratios,
    )


# =========================================================================== datapoints
def test_a_value_becomes_a_validated_quantity_in_base_units() -> None:
    result = assemble([fetch("fmp", period(END, val("Revenue", "331839000000")))], request(), None)
    (point,) = result.datapoints
    assert point.quantity.value == Decimal("331839000000")
    assert point.quantity.unit is Unit.CURRENCY
    assert point.quantity.scale is Scale.UNITS
    assert point.quantity.currency == "USD"
    assert point.metric == "Revenue"
    assert point.provider == "fmp"
    assert point.derived is False


def test_the_period_fields_come_from_the_aligned_period() -> None:
    result = assemble(
        [fetch("fmp", period(END, val("Revenue", "1"), label="FY2026"))], request(), None
    )
    (record,) = result.periods
    (point,) = result.datapoints
    assert (point.period_end, point.fiscal_label) == (END, "FY2026")
    assert record.period.convention is FiscalConvention.FISCAL_JUL_JUN


def test_share_counts_and_ratios_carry_no_currency() -> None:
    row = period(END, val("SharesDiluted", "7453000000", unit=Unit.SHARES, gaap=None))
    (point,) = assemble([fetch("fmp", row)], request(), None).datapoints
    assert point.quantity.currency is None


def test_a_currency_figure_with_no_known_currency_is_dropped_and_noted_not_defaulted_to_usd() -> (
    None
):
    row = period(
        END,
        val("Revenue", "100"),
        val("SharesDiluted", "5", unit=Unit.SHARES, gaap=None),
        currency=None,
    )
    result = assemble([fetch("yahoo", row)], request(), None)
    assert [p.metric for p in result.datapoints] == ["SharesDiluted"]
    assert any("Revenue" in n and "did not state a currency" in n for n in result.notes)


def test_the_source_text_scale_and_dates_are_kept_on_the_point() -> None:
    row = period(
        date(2025, 9, 30),
        val("Revenue", "416161000000", reported_scale=Scale.BILLIONS, as_reported="416.16B"),
    )
    exact = period(date(2025, 9, 27), val("Revenue", "416161000000"))
    result = assemble([fetch("fmp", exact), fetch("yahoo", row)], request(), None)
    yahoo = next(p for p in result.datapoints if p.provider == "yahoo")
    fmp = next(p for p in result.datapoints if p.provider == "fmp")
    assert yahoo.period_end == date(2025, 9, 27), "joined to FMP's exact fiscal date"
    assert yahoo.reported_period_end == date(2025, 9, 30), "Yahoo's own, snapped date is kept"
    assert fmp.reported_period_end is None
    assert yahoo.reported_scale is Scale.BILLIONS
    assert yahoo.as_reported == "416.16B"


def test_sec_provenance_travels_with_the_point() -> None:
    row = period(
        END,
        val(
            "Revenue", "1", accession="0001193125-26-323660", filed=date(2026, 7, 29), restated=True
        ),
    )
    (point,) = assemble([fetch("sec_xbrl", row)], request(), None).datapoints
    assert (point.accession, point.filed, point.restated) == (
        "0001193125-26-323660",
        date(2026, 7, 29),
        True,
    )


def test_the_metric_filter_keeps_only_the_named_metrics() -> None:
    row = period(END, val("Revenue", "1"), val("NetIncome", "2"))
    result = assemble([fetch("fmp", row)], request(), frozenset({"NetIncome"}))
    assert [p.metric for p in result.datapoints] == ["NetIncome"]


def test_points_are_ordered_newest_period_then_registry_order_then_provider_trust() -> None:
    a = period(date(2026, 6, 30), val("NetIncome", "1"), val("Revenue", "2"))
    b = period(date(2025, 6, 30), val("Revenue", "3"))
    result = assemble([fetch("yahoo", a), fetch("fmp", a, b)], request(), None)
    assert [(p.fiscal_label, p.metric, p.provider) for p in result.datapoints] == [
        ("FY2026", "Revenue", "fmp"),
        ("FY2026", "Revenue", "yahoo"),
        ("FY2026", "NetIncome", "fmp"),
        ("FY2026", "NetIncome", "yahoo"),
        ("FY2025", "Revenue", "fmp"),
    ]


# =========================================================================== alignment
def test_only_the_requested_number_of_most_recent_periods_are_kept() -> None:
    periods = [period(date(2020 + i, 6, 30), val("Revenue", str(i))) for i in range(6)]
    result = assemble([fetch("fmp", *periods)], request(count=3), None)
    assert [p.period.end.year for p in result.periods] == [2025, 2024, 2023]
    assert len(result.datapoints) == 3


def test_coverage_and_missing_periods_are_reported_per_provider() -> None:
    full = [period(date(2024 + i, 6, 30), val("Revenue", "1")) for i in range(3)]
    short = full[1:]
    result = assemble([fetch("fmp", *full), fetch("yahoo", *short)], request(count=3), None)
    assert result.covered["fmp"] == (date(2026, 6, 30), date(2025, 6, 30), date(2024, 6, 30))
    assert result.covered["yahoo"] == (date(2026, 6, 30), date(2025, 6, 30))
    assert result.missing == ("yahoo: FY2024",)


def test_a_provider_with_no_periods_is_not_reported_as_missing_everything() -> None:
    result = assemble(
        [fetch("fmp", period(END, val("Revenue", "1"))), fetch("yahoo")], request(), None
    )
    assert result.missing == ()


# =========================================================================== derivation
def test_free_cash_flow_is_derived_when_a_provider_omits_it() -> None:
    row = period(
        END,
        val("OperatingCashFlow", "182935000000"),
        val("CapitalExpenditure", "115948000000"),
    )
    result = assemble([fetch("sec_xbrl", row)], request("cashflow"), None)
    free = next(p for p in result.datapoints if p.metric == "FreeCashFlow")
    assert free.quantity.value == Decimal("66987000000")
    assert free.derived is True
    assert free.gaap is False
    assert free.source_field == "derived: OperatingCashFlow - CapitalExpenditure"


def test_a_free_cash_flow_the_provider_sent_is_never_overwritten_by_a_derivation() -> None:
    row = period(
        END,
        val("OperatingCashFlow", "100"),
        val("CapitalExpenditure", "30"),
        val("FreeCashFlow", "75", field="freeCashFlow", gaap=False),
    )
    free = [
        p
        for p in assemble([fetch("fmp", row)], request("cashflow"), None).datapoints
        if p.metric == "FreeCashFlow"
    ]
    assert [(p.quantity.value, p.derived) for p in free] == [(Decimal(75), False)]


def test_free_cash_flow_is_not_derived_without_both_inputs() -> None:
    result = assemble(
        [fetch("fmp", period(END, val("OperatingCashFlow", "100")))], request("cashflow"), None
    )
    assert "FreeCashFlow" not in {p.metric for p in result.datapoints}


def test_ratios_are_derived_from_two_reported_lines_and_inputs_are_not_returned() -> None:
    row = period(
        END,
        val("Revenue", "1000"),
        val("GrossProfit", "690"),
        val("OperatingIncome", "470"),
        val("NetIncome", "400"),
        val("TotalCurrentAssets", "300"),
        val("TotalCurrentLiabilities", "150"),
    )
    result = assemble([fetch("sec_xbrl", row)], request(ratios=True), None)
    ratios = {p.metric: p for p in result.datapoints}
    assert set(ratios) == {"GrossMargin", "OperatingMargin", "NetMargin", "CurrentRatio"}
    assert ratios["GrossMargin"].quantity.value == Decimal("0.690000")
    assert ratios["CurrentRatio"].quantity.value == Decimal("2.000000")
    assert all(p.derived and p.quantity.unit is Unit.RATIO for p in ratios.values())
    assert ratios["GrossMargin"].source_field == "derived: GrossProfit / Revenue"
    assert ratios["GrossMargin"].quantity.currency is None


def test_a_ratio_the_provider_published_is_kept_and_not_recomputed() -> None:
    row = period(
        END,
        val("GrossMargin", "0.69", unit=Unit.RATIO, field="grossProfitMargin", gaap=None),
    )
    (point,) = assemble([fetch("fmp", row)], request(ratios=True), None).datapoints
    assert (point.derived, point.source_field) == (False, "grossProfitMargin")


def test_a_ratio_with_a_zero_denominator_is_not_derived() -> None:
    row = period(END, val("Revenue", "0"), val("GrossProfit", "5"))
    assert assemble([fetch("sec_xbrl", row)], request(ratios=True), None).datapoints == ()


def test_derived_ratios_are_rounded_to_six_places_with_decimal_arithmetic() -> None:
    row = period(END, val("Revenue", "3"), val("GrossProfit", "1"))
    (point,) = assemble(
        [fetch("yahoo", row)], request(ratios=True), frozenset({"GrossMargin"})
    ).datapoints
    assert point.quantity.value == Decimal("0.333333")
