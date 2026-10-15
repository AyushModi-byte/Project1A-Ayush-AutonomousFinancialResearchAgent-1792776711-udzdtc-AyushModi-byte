"""Derived analysis: settled values, growth and margin calculations, de-duplication (P30)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

import pytest

from agent.synth_calc import ToolCalculationProvider
from ara.errors import CalcError
from ara.ids import IdFactory
from ara.models.enums import CalcType, ResolutionMethod
from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord
from synthesis.derived import DerivedAnalyzer, settle_values
from synthesis.engine import ConflictEngine
from synthesis.synth_config import load_synthesis_config
from tests.unit.resolution_support import NOW, Rig
from tests.unit.synth_support import statement
from tools.calculation_engine import CalculationEngineTool

CFG = load_synthesis_config().derived
RIG = Rig.build()


def _provider() -> ToolCalculationProvider:
    return ToolCalculationProvider(CalculationEngineTool(ids=IdFactory()))


def _settled(evidence: list[Evidence]):  # type: ignore[no-untyped-def]
    conflicts = ConflictEngine().detect_numeric(evidence).conflicts
    resolutions = RIG.resolver.resolve_all(conflicts, evidence, now=NOW)
    return settle_values(evidence, conflicts, resolutions)


def _two_years() -> list[Evidence]:
    return [
        statement("E1", "XYZ", "Revenue", "FY2023", "100000000000", "sec"),
        statement("E2", "XYZ", "Revenue", "FY2023", "100000000000", "fmp"),
        statement("E3", "XYZ", "Revenue", "FY2024", "120000000000", "sec"),
        statement("E4", "XYZ", "Revenue", "FY2024", "120000000000", "fmp"),
    ]


# ================================================================================ settled values
def test_agreeing_sources_settle_on_the_best_tier_record_and_remember_who_else_holds_it() -> None:
    settled = _settled(_two_years())
    item = settled.values[("XYZ", "Revenue", "FY2024")]
    assert item.evidence.evidence_id == "E3"  # the filing, not the aggregator
    assert item.supporting == ("E3", "E4")
    assert settled.notes == ()


def test_a_conflict_settled_by_tier_settles_on_the_chosen_record() -> None:
    evidence = [
        statement("E1", "XYZ", "Revenue", "FY2024", "120000000000", "sec"),
        statement("E2", "XYZ", "Revenue", "FY2024", "100000000000", "fmp"),
    ]
    settled = _settled(evidence)
    assert settled.values[("XYZ", "Revenue", "FY2024")].evidence.evidence_id == "E1"


def test_a_range_is_not_settled_and_nothing_is_computed_from_it() -> None:
    evidence = [
        statement("E1", "XYZ", "Revenue", "FY2024", "120000000000", "fmp"),
        statement("E2", "XYZ", "Revenue", "FY2024", "100000000000", "yahoo"),
    ]
    resolutions = RIG.resolver.resolve_all(
        ConflictEngine().detect_numeric(evidence).conflicts, evidence, now=NOW
    )
    assert resolutions[0].method is ResolutionMethod.RANGE_REPORTED
    settled = _settled(evidence)
    assert settled.values == {}
    assert "XYZ/Revenue/FY2024 was not settled (range_reported)" in settled.notes[0]


def test_the_consolidated_gaap_figure_is_preferred_over_a_segment_one() -> None:
    evidence = [
        statement("E1", "XYZ", "Revenue", "FY2024", "120000000000", "sec", scope="consolidated"),
        statement("E2", "XYZ", "Revenue", "FY2024", "40000000000", "sec", scope="Cloud"),
    ]
    settled = _settled(evidence)
    assert settled.values[("XYZ", "Revenue", "FY2024")].evidence.evidence_id == "E1"


# ================================================================================ the calculations
async def test_growth_comes_from_the_real_engine_with_its_formula_and_inputs() -> None:
    result = await DerivedAnalyzer(CFG, _provider()).run(_settled(_two_years()))
    (growth,) = result.growth
    assert growth.metric == "Revenue"
    assert growth.growth == Decimal("0.2")
    assert (growth.period.fiscal_label, growth.prior.fiscal_label) == ("FY2024", "FY2023")
    (record,) = result.calculations
    assert record.calc_type is CalcType.GROWTH_YOY
    assert record.input_evidence == {"current": "E3", "prior": "E1"}  # the filings, by name
    assert record.formula
    assert result.new_calculations == 1


async def test_margins_use_the_settled_numerator_and_revenue() -> None:
    evidence = [
        *_two_years(),
        statement("E5", "XYZ", "OperatingIncome", "FY2024", "30000000000", "sec"),
        statement("E6", "XYZ", "NetIncome", "FY2024", "24000000000", "sec"),
    ]
    result = await DerivedAnalyzer(CFG, _provider()).run(_settled(evidence))
    by_kind = {m.kind: m for m in result.margins}
    assert by_kind["operating"].margin == Decimal("0.25")
    assert by_kind["net"].margin == Decimal("0.2")
    assert "gross" not in by_kind  # no gross profit was supplied


async def test_no_calculation_engine_means_nothing_is_derived_and_the_result_says_so() -> None:
    result = await DerivedAnalyzer(CFG, None).run(_settled(_two_years()))
    assert result.calculations == ()
    assert "no calculation engine" in result.notes[0]


async def test_existing_calculations_are_reused_and_not_counted_as_new() -> None:
    first = await DerivedAnalyzer(CFG, _provider()).run(_settled(_two_years()))
    again = await DerivedAnalyzer(CFG, _provider()).run(_settled(_two_years()), first.calculations)
    assert again.new_calculations == 0
    assert again.calculations == ()
    assert [g.calc_id for g in again.growth] == [g.calc_id for g in first.growth]


class _Refusing:
    async def calculate(
        self,
        calc_type: CalcType,
        operands: Mapping[str, Evidence],
        *,
        kind: str | None,
        entity_id: str,
    ) -> CalcRecord:
        raise CalcError("revenue must be positive")


async def test_a_refusal_by_the_engine_is_recorded_and_skipped() -> None:
    result = await DerivedAnalyzer(CFG, _Refusing()).run(_settled(_two_years()))
    assert result.growth == ()
    refusals = [n for n in result.notes if "growth_yoy for XYZ was refused" in n]
    assert refusals
    assert "must be positive" in refusals[0]


async def test_only_year_over_year_pairs_are_formed() -> None:
    evidence = [
        statement("E1", "XYZ", "Revenue", "FY2021", "80000000000", "sec"),
        statement("E2", "XYZ", "Revenue", "FY2023", "100000000000", "sec"),
    ]  # FY2022 is missing: FY2023 has no prior year, so no pair
    result = await DerivedAnalyzer(CFG, _provider()).run(_settled(evidence))
    assert result.growth == ()


async def test_the_most_recent_pairs_come_first_and_are_capped() -> None:
    labels = ["FY2021", "FY2022", "FY2023", "FY2024", "FY2025"]
    evidence = [
        statement(
            f"E{i}", "XYZ", "Revenue", label, str(100_000_000_000 + i * 10_000_000_000), "sec"
        )
        for i, label in enumerate(labels, start=1)
    ]
    result = await DerivedAnalyzer(CFG, _provider()).run(_settled(evidence))
    assert [g.period.fiscal_label for g in result.growth] == ["FY2025", "FY2024", "FY2023"]


@pytest.mark.parametrize("metric", ["Goodwill", "Employees"])
async def test_a_metric_that_is_not_a_growth_metric_gets_no_growth(metric: str) -> None:
    evidence = [
        statement("E1", "XYZ", metric, "FY2023", "100", "sec", unit="count", currency=None),
        statement("E2", "XYZ", metric, "FY2024", "120", "sec", unit="count", currency=None),
    ]
    assert (await DerivedAnalyzer(CFG, _provider()).run(_settled(evidence))).growth == ()
