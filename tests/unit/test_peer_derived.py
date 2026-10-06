"""The calculation-engine hook for derived metrics (P13; P14 dependency).

The engine here is a **scripted double** implementing the two operations the contract names
(``growth`` and ``ratio``) with plain Decimal arithmetic - it stands in for P14 only to prove the
hook: what is passed, what a missing input or an undefined result becomes, what the cell records.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from ara.models.enums import Unit
from tools.peer_config import DerivedMetric
from tools.peer_derived import derive_cell
from tools.peer_models import Comparability, MatrixCell

GROWTH = DerivedMetric(operation="growth", inputs=("Revenue",), periods=2)
RATIO = DerivedMetric(
    operation="ratio", inputs=("SegmentOperatingIncome", "SegmentRevenue"), periods=1
)


class Engine:
    def __init__(self, *, undefined: bool = False) -> None:
        self.calls: list[tuple[str, dict[str, Decimal]]] = []
        self.undefined = undefined

    async def compute(self, operation: str, inputs: Mapping[str, Decimal]) -> Decimal | None:
        self.calls.append((operation, dict(inputs)))
        if self.undefined:
            return None
        if operation == "growth":
            return inputs["current"] / inputs["prior"] - 1
        return inputs["numerator"] / inputs["denominator"]


def cell(
    value: str | None,
    *,
    tier: int = 2,
    label: str = "FY2026",
    comparability: Comparability = "company",
    reason: str | None = None,
) -> MatrixCell:
    if value is None:
        return MatrixCell(ticker="A", reason="absent")
    return MatrixCell(
        ticker="A",
        value=Decimal(value),
        unit=Unit.CURRENCY,
        currency="USD",
        period_end=date(2026, 6, 30),
        fiscal_label=label,
        provider="fmp",
        source_field="x",
        tier=tier,
        accession="0000000001-26-000001",
        url="https://x.example",
        comparability=comparability,
        reason=reason,
    )


async def test_growth_is_computed_by_the_engine_from_the_current_and_prior_cells() -> None:
    engine = Engine()
    out = await derive_cell(
        engine,
        "RevenueGrowthYoY",
        GROWTH,
        "A",
        {"Revenue": cell("120")},
        {"Revenue": cell("100", label="FY2025")},
    )
    assert engine.calls == [("growth", {"current": Decimal(120), "prior": Decimal(100)})]
    assert out.value == Decimal("0.2")
    assert out.unit is Unit.RATIO
    assert out.derived is True
    assert out.provider == "calculation_engine"
    assert out.gaap is False
    assert out.fiscal_label == "FY2026"
    assert out.accession == "0000000001-26-000001"
    assert out.source_field == "derived: growth(Revenue, FY2026 vs the period before)"


async def test_a_ratio_passes_numerator_and_denominator_in_that_order() -> None:
    engine = Engine()
    out = await derive_cell(
        engine,
        "SegmentOperatingMargin",
        RATIO,
        "A",
        {"SegmentOperatingIncome": cell("50"), "SegmentRevenue": cell("200")},
        {},
    )
    assert engine.calls == [("ratio", {"numerator": Decimal(50), "denominator": Decimal(200)})]
    assert out.value == Decimal("0.25")
    assert out.source_field == "derived: SegmentOperatingIncome / SegmentRevenue"


async def test_a_missing_prior_period_is_a_reason_and_the_engine_is_never_called() -> None:
    engine = Engine()
    out = await derive_cell(engine, "RevenueGrowthYoY", GROWTH, "A", {"Revenue": cell("120")}, {})
    assert out.value is None
    assert out.reason == "cannot derive RevenueGrowthYoY: no value for prior"
    assert engine.calls == []


async def test_a_missing_denominator_names_what_is_missing() -> None:
    out = await derive_cell(
        Engine(), "SegmentOperatingMargin", RATIO, "A", {"SegmentOperatingIncome": cell("50")}, {}
    )
    assert out.reason == "cannot derive SegmentOperatingMargin: no value for denominator"


async def test_a_cell_with_no_value_counts_as_missing() -> None:
    out = await derive_cell(
        Engine(), "RevenueGrowthYoY", GROWTH, "A", {"Revenue": cell(None)}, {"Revenue": cell("100")}
    )
    assert out.value is None
    assert "no value for current" in (out.reason or "")


async def test_an_undefined_result_is_a_reason_not_a_zero() -> None:
    out = await derive_cell(
        Engine(undefined=True),
        "RevenueGrowthYoY",
        GROWTH,
        "A",
        {"Revenue": cell("1")},
        {"Revenue": cell("0")},
    )
    assert out.value is None
    assert "could not compute RevenueGrowthYoY" in (out.reason or "")


async def test_the_derived_cell_inherits_the_weakest_tier_of_its_inputs() -> None:
    out = await derive_cell(
        Engine(),
        "SegmentOperatingMargin",
        RATIO,
        "A",
        {"SegmentOperatingIncome": cell("50", tier=1), "SegmentRevenue": cell("200", tier=4)},
        {},
    )
    assert out.tier == 4


async def test_a_proxy_segments_caveat_follows_into_the_derived_cell() -> None:
    caveat = "proxy: Azure is not separately disclosed"
    out = await derive_cell(
        Engine(),
        "SegmentOperatingMargin",
        RATIO,
        "A",
        {
            "SegmentOperatingIncome": cell("50", comparability="proxy", reason=caveat),
            "SegmentRevenue": cell("200", comparability="proxy", reason=caveat),
        },
        {},
    )
    assert out.comparability == "proxy"
    assert out.reason == caveat


async def test_a_company_cell_has_no_stray_reason_after_derivation() -> None:
    out = await derive_cell(
        Engine(),
        "RevenueGrowthYoY",
        GROWTH,
        "A",
        {"Revenue": cell("120")},
        {"Revenue": cell("100")},
    )
    assert out.reason is None
    assert out.comparability == "company"
