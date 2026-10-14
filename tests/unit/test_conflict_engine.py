"""Conflict detection: configuration, value comparison, grouping, causes, properties (P28)."""

from __future__ import annotations

import itertools
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from ara.errors import ConfigError
from ara.models.enums import ConflictCause, ConflictKind, Unit
from ara.models.evidence import Evidence
from ara.models.primitives import Quantity
from synthesis.conflict_config import load_conflict_config
from synthesis.conflict_values import (
    is_scale_slip,
    reference_of,
    relative_difference,
    rounding_half_width,
)
from synthesis.engine import ConflictEngine
from tests.unit.conflict_eval import THRESHOLDS, evaluate
from tests.unit.conflict_support import make_evidence

ROOT = Path(__file__).resolve().parents[2]


def _engine() -> ConflictEngine:
    return ConflictEngine()


def _detect(*evidence: Evidence):  # type: ignore[no-untyped-def]
    return _engine().detect_numeric(list(evidence))


# ======================================================================================= config
def test_the_shipped_policy_loads_with_the_specified_thresholds() -> None:
    cfg = load_conflict_config()
    assert cfg.quantitative.tolerance == 0.01  # PRD §35
    assert cfg.quantitative.flag_threshold == 0.05  # PRD §35, ledger A-27
    assert "news_article" in cfg.stance.doc_types


def _write(tmp_path: Path, mutate: dict[str, object]) -> Path:
    raw = yaml.safe_load((ROOT / "config" / "conflict.yaml").read_text(encoding="utf-8"))
    raw["quantitative"].update(mutate)
    (tmp_path / "conflict.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    return tmp_path


def test_a_flag_threshold_below_the_tolerance_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="flag_threshold"):
        load_conflict_config(_write(tmp_path, {"flag_threshold": 0.001}))


def test_an_unknown_policy_key_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_conflict_config(_write(tmp_path, {"tolerence": 0.02}))


def test_a_missing_policy_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_conflict_config(tmp_path)


def test_the_tolerance_is_configurable_and_changes_the_answer(tmp_path: Path) -> None:
    pair = (make_evidence("E1", "1000"), make_evidence("E2", "1030"))
    assert ConflictEngine().detect_numeric(list(pair)).conflicts  # 3% > 1%
    loose = load_conflict_config(_write(tmp_path, {"tolerance": 0.05, "flag_threshold": 0.1}))
    assert not ConflictEngine(loose).detect_numeric(list(pair)).conflicts


# ======================================================================================= values
@pytest.mark.parametrize(
    ("value", "reference", "expected"),
    [
        ("101", "100", "0.01"),
        ("99", "100", "0.01"),
        ("0", "0", "0"),
        ("5", "0", None),
        ("-5", "5", "2"),
    ],
)
def test_relative_difference_is_exact_and_handles_zero(
    value: str, reference: str, expected: str | None
) -> None:
    got = relative_difference(Decimal(value), Decimal(reference))
    assert got == (None if expected is None else Decimal(expected))


@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        ("$60.9 billion", "50000000"),  # half of 0.1 billion
        ("$1.25 billion", "5000000"),
        ("18.5%", "0.0005"),
        ("150 bps", "0.00005"),
        ("$391,035 million", "500000"),
        ("(1.2) million", "50000"),
    ],
)
def test_the_rounding_half_width_follows_the_printed_precision(printed: str, expected: str) -> None:
    quantity = Quantity(value=Decimal(1), unit=Unit.RATIO, as_reported=printed)
    assert rounding_half_width(quantity) == Decimal(expected)


def test_the_stored_decimals_stand_in_when_the_printed_form_is_unknown() -> None:
    per_share = Quantity(value=Decimal("0.17"), unit=Unit.RATIO)
    assert rounding_half_width(per_share) == Decimal("0.005")
    whole = Quantity(value=Decimal("4224000000"), unit=Unit.COUNT)
    assert rounding_half_width(whole) is None  # no decimals says nothing about rounding


@pytest.mark.parametrize(
    ("a", "b", "slip"),
    [
        ("69", "0.69", True),
        ("1000000", "1000000000", True),
        ("5", "50", False),  # 10x is too common between unrelated values
        ("100", "100", False),
        ("-69", "0.69", False),  # signs disagree: not a clean scale slip
        ("0", "5", False),
    ],
)
def test_scale_slips_are_powers_of_ten_of_at_least_one_hundred(a: str, b: str, slip: bool) -> None:
    assert is_scale_slip(Decimal(a), Decimal(b), slack=0.005) is slip


def test_the_reference_is_the_best_tier_then_the_newest_filing_then_the_id() -> None:
    old = make_evidence("E2", tier=1, filed="2023-02-01")
    new = make_evidence("E3", tier=1, filed="2024-02-01")
    vendor = make_evidence("E1", tier=2)
    assert reference_of([vendor, old, new]).evidence_id == "E3"
    assert (
        reference_of([make_evidence("E9", tier=2), make_evidence("E4", tier=2)]).evidence_id == "E4"
    )


# ===================================================================== engine behaviour in detail
def test_a_conflict_carries_members_the_difference_and_the_tolerance_applied() -> None:
    result = _detect(make_evidence("E1", "1000"), make_evidence("E2", "1060"))
    (conflict,) = result.conflicts
    assert conflict.kind is ConflictKind.QUANTITATIVE
    assert conflict.members == ("E1", "E2")
    assert conflict.max_relative_difference == Decimal("0.06") / Decimal(1) * Decimal(
        1000
    ) / Decimal(1060)
    assert conflict.tolerance_applied == Decimal("0.01")
    assert conflict.flagged
    assert conflict.period is not None
    assert conflict.period.fiscal_label == "FY2023"
    assert conflict.detected_by == "numeric_tolerance"


def test_the_difference_is_measured_against_the_audited_value() -> None:
    audited = make_evidence("E1", "1000", tier=1, doc_type="10-K", filed="2024-02-01")
    vendor = make_evidence("E2", "1011", tier=2)
    (conflict,) = _detect(audited, vendor).conflicts
    assert conflict.max_relative_difference == Decimal("0.011")  # |1011-1000| / 1000, not / 1011


def test_without_a_tier_difference_the_larger_magnitude_is_the_basis() -> None:
    (conflict,) = _detect(make_evidence("E1", "1000"), make_evidence("E2", "1011")).conflicts
    assert conflict.max_relative_difference == Decimal(11) / Decimal(1011)


def test_a_group_of_one_is_counted_not_examined() -> None:
    result = _detect(make_evidence("E1", "1000"), make_evidence("E2", "5", period="FY2024"))
    assert result.conflicts == ()
    assert (result.single_record_groups, result.groups_examined) == (2, 0)


def test_agreement_is_counted() -> None:
    result = _detect(make_evidence("E1", "1000"), make_evidence("E2", "1001"))
    assert (result.groups_examined, result.groups_agreeing, result.conflicts) == (1, 1, ())


def test_a_record_without_an_entity_is_reported_not_compared() -> None:
    result = _detect(make_evidence("E1", "1", entity=None), make_evidence("E2", "9", entity=None))
    assert result.conflicts == ()
    assert any("no entity" in n for n in result.notes)


def test_findings_say_why_two_records_were_set_apart() -> None:
    consolidated = make_evidence("E1", "61000000000", scope="consolidated")
    segment = make_evidence("E2", "18400000000", scope="Data Center")
    (finding,) = _detect(consolidated, segment).findings
    assert (finding.kind, finding.members) == ("scope", ("E1", "E2"))
    assert "consolidated" in finding.reason
    assert "data center" in finding.reason


def test_a_period_finding_names_the_convention_difference() -> None:
    calendar = make_evidence("E1", "1", period="FY2023Q1", convention="calendar_jan_dec")
    fiscal = make_evidence("E2", "2", period="FY2023Q1", convention="fiscal_oct_sep")
    (finding,) = _detect(calendar, fiscal).findings
    assert finding.kind == "period"
    assert "different months" in finding.reason


def test_a_restatement_note_names_both_filings_and_values() -> None:
    first = make_evidence("E1", "1000", tier=1, filed="2023-02-15", accession="A-1")
    second = make_evidence("E2", "1100", tier=1, filed="2024-02-14", accession="A-2")
    (conflict,) = _detect(first, second).conflicts
    assert conflict.cause_candidates == (ConflictCause.RESTATEMENT,)
    (note,) = conflict.notes
    assert "2023-02-15" in note
    assert "2024-02-14" in note
    assert "1000" in note
    assert "1100" in note


def test_two_records_of_the_same_filing_date_are_not_a_restatement() -> None:
    """Two providers reading one filing differ, but nothing was refiled: not a restatement."""
    one = make_evidence("E1", "1000", tier=1, filed="2023-02-15", accession="A-1")
    two = make_evidence("E2", "1300", tier=1, filed="2023-02-15", accession="A-1")
    (conflict,) = _detect(one, two).conflicts
    assert ConflictCause.RESTATEMENT not in conflict.cause_candidates
    assert conflict.cause_candidates == (ConflictCause.TRUE_DISAGREEMENT,)


def test_the_restatement_signal_can_be_switched_off(tmp_path: Path) -> None:
    cfg = load_conflict_config(_write(tmp_path, {"restatement_signal": False}))
    first = make_evidence("E1", "1000", tier=1, filed="2023-02-15", accession="A-1")
    second = make_evidence("E2", "1100", tier=1, filed="2024-02-14", accession="A-2")
    (conflict,) = ConflictEngine(cfg).detect_numeric([first, second]).conflicts
    assert ConflictCause.RESTATEMENT not in conflict.cause_candidates


def test_true_disagreement_is_listed_only_when_nothing_decisive_explains_the_difference() -> None:
    plain = _detect(make_evidence("E1", "1000"), make_evidence("E2", "1300")).conflicts[0]
    assert plain.cause_candidates == (ConflictCause.TRUE_DISAGREEMENT,)
    slip = _detect(make_evidence("E1", "1000000"), make_evidence("E2", "1000000000")).conflicts[0]
    assert ConflictCause.TRUE_DISAGREEMENT not in slip.cause_candidates


def test_causes_follow_the_enum_order() -> None:
    members = [
        make_evidence(
            "E1",
            "1000",
            gaap=None,
            source_as_of="2023-12-31",
            tier=1,
            filed="2023-02-01",
            accession="A",
        ),
        make_evidence(
            "E2",
            "1300",
            gaap=True,
            source_as_of="2024-03-31",
            tier=1,
            filed="2024-02-01",
            accession="B",
        ),
    ]
    (conflict,) = _detect(*members).conflicts
    order = list(ConflictCause)
    positions = [order.index(c) for c in conflict.cause_candidates]
    assert positions == sorted(positions)
    assert {ConflictCause.DEFINITION, ConflictCause.TEMPORAL, ConflictCause.RESTATEMENT} <= set(
        conflict.cause_candidates
    )


# ===================================================================================== properties
_values = st.lists(st.integers(min_value=1, max_value=10**6), min_size=2, max_size=5)


@settings(max_examples=60, deadline=None)
@given(values=_values, seed=st.integers(min_value=0, max_value=1000))
def test_detection_does_not_depend_on_arrival_order(values: list[int], seed: int) -> None:
    evidence = [make_evidence(f"E{i + 1}", str(v)) for i, v in enumerate(values)]
    base = ConflictEngine().detect_numeric(evidence)
    shuffled = sorted(evidence, key=lambda e: (hash((e.evidence_id, seed)), e.evidence_id))
    again = ConflictEngine().detect_numeric(shuffled)
    assert again.conflicts == base.conflicts
    assert again.findings == base.findings


@settings(max_examples=60, deadline=None)
@given(values=_values)
def test_detecting_twice_gives_the_same_conflict_ids(values: list[int]) -> None:
    evidence = [make_evidence(f"E{i + 1}", str(v)) for i, v in enumerate(values)]
    engine = ConflictEngine()
    first = engine.detect_numeric(evidence)
    second = engine.detect_numeric(evidence)
    assert [c.conflict_id for c in first.conflicts] == [c.conflict_id for c in second.conflicts]


@settings(max_examples=80, deadline=None)
@given(
    base=st.integers(min_value=1000, max_value=10**9), bump=st.integers(min_value=0, max_value=9)
)
def test_a_difference_under_one_percent_is_never_a_conflict(base: int, bump: int) -> None:
    other = base + (base * bump) // 1000  # up to 0.9%
    assert not _detect(make_evidence("E1", str(base)), make_evidence("E2", str(other))).conflicts


@settings(max_examples=80, deadline=None)
@given(
    base=st.integers(min_value=1000, max_value=10**9),
    extra=st.integers(min_value=11, max_value=500),
)
def test_a_difference_over_one_percent_is_always_a_conflict(base: int, extra: int) -> None:
    other = base + (base * extra) // 1000 + 1  # more than 1.1%
    result = _detect(make_evidence("E1", str(base)), make_evidence("E2", str(other)))
    assert len(result.conflicts) == 1


def test_every_pair_in_a_group_is_checked_not_just_neighbours() -> None:
    values = ["1000", "1005", "1010", "1015"]  # neighbours within 1%, ends 1.5% apart
    pairs = list(itertools.combinations(values, 2))
    assert any(abs(int(b) - int(a)) / int(b) > 0.01 for a, b in pairs)
    evidence = [make_evidence(f"E{i}", v) for i, v in enumerate(values, 1)]
    assert len(ConflictEngine().detect_numeric(evidence).conflicts) == 1


# ================================================================================ labelled set
async def test_the_labelled_set_meets_the_documented_thresholds() -> None:
    report = await evaluate()
    assert report.mismatches == (), report.mismatches
    assert report.cases >= 50
    assert report.precision >= THRESHOLDS["precision"]
    assert report.recall >= THRESHOLDS["recall"]
    assert report.cause_accuracy >= THRESHOLDS["cause_accuracy"]
    assert report.finding_recall >= THRESHOLDS["finding_recall"]
    assert report.flag_accuracy >= THRESHOLDS["flag_accuracy"]
    assert min(report.cause_cases, report.finding_cases, report.flag_cases) >= 5


def test_the_thresholds_equal_the_ones_the_financial_data_tool_reconciles_with() -> None:
    """T04 reconciles providers at 1% / 5% (ADR-035); one policy, two copies, held equal."""
    from tools.fin_reconcile import FLAG_TOLERANCE, MATCH_TOLERANCE

    cfg = load_conflict_config().quantitative
    assert Decimal(str(cfg.tolerance)) == MATCH_TOLERANCE
    assert Decimal(str(cfg.flag_threshold)) == FLAG_TOLERANCE
