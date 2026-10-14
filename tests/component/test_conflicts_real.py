"""Conflict detection over real recorded evidence (P28).

The evidence is what the production extractors made of responses providers actually sent (the
P07-P13 cassettes, via ``tests/component/norm_real.py``): five fiscal years of Microsoft statements
from three providers, NVIDIA's from two, Microsoft's ratios, and Palantir's XBRL facts in which a
later filing restated an earlier period. Nothing is typed in. The expectations were checked by hand
against the figures themselves, not derived from the engine's output (see each test).
"""

from __future__ import annotations

from decimal import Decimal

from ara.models.enums import ConflictCause, ConflictKind
from ara.models.evidence import Evidence
from synthesis.conflict_models import DetectionResult
from synthesis.engine import ConflictEngine
from tests.component import norm_real as real
from tests.unit.norm_support import call_record, make_normalizer, period_of, quantity_of

_CACHE: list[tuple[tuple[Evidence, ...], DetectionResult]] = []


async def _world() -> tuple[tuple[Evidence, ...], DetectionResult]:
    if not _CACHE:
        normalizer = make_normalizer()
        evidence: list[Evidence] = []
        for tool, result in (
            ("financial_data_api", await real.financial_data("MSFT")),
            ("financial_data_api", await real.financial_data("NVDA")),
            ("financial_data_api", await real.financial_ratios("MSFT")),
            ("sec_filing_search", await real.sec_facts()),
            ("peer_comparison", await real.peer_matrix()),
        ):
            new, _ = await normalizer.normalize(call_record(tool, result.data))
            evidence.extend(new)
        _CACHE.append((tuple(evidence), await ConflictEngine().detect(list(evidence))))
    return _CACHE[0]


def _by_id(evidence: tuple[Evidence, ...]) -> dict[str, Evidence]:
    return {e.evidence_id: e for e in evidence}


async def test_palantirs_restated_accrued_liabilities_are_a_restatement_conflict() -> None:
    """XBRL facts report the 31 Dec 2025 balance twice, filed 2026-02-17 and 2026-08-04 (P27)."""
    evidence, result = await _world()
    (conflict,) = [
        c
        for c in result.conflicts
        if c.entity_id == "PLTR" and c.metric == "AccruedLiabilitiesCurrent"
    ]
    members = [_by_id(evidence)[m] for m in conflict.members]
    assert [m.filing_date.date().isoformat() for m in members if m.filing_date] == [
        "2026-02-17",
        "2026-08-04",
    ]
    assert [quantity_of(m).value for m in members] == [Decimal(355_624_000), Decimal(409_552_000)]
    assert conflict.cause_candidates == (ConflictCause.RESTATEMENT,)
    assert members[1].supersedes == members[0].evidence_id
    assert conflict.flagged  # 13.2% > the 5% flag
    assert "filed 2026-02-17" in conflict.notes[1]


async def test_microsofts_revenue_agrees_across_fmp_yahoo_and_sec_xbrl() -> None:
    evidence, result = await _world()
    revenue = [e for e in evidence if e.entity_id == "MSFT" and e.metric == "Revenue" and e.period]
    assert len({period_of(e).fiscal_label for e in revenue}) >= 5
    assert len(revenue) >= 10  # three providers over five years
    assert not [c for c in result.conflicts if c.entity_id == "MSFT" and c.metric == "Revenue"]


async def test_a_provider_rounding_to_two_decimals_is_not_a_disagreement() -> None:
    """NVIDIA FY2023 diluted EPS: FMP stores 0.17, Yahoo 0.174. Both are the split-adjusted
    $1.74 / 10; FMP just rounds. 0.17 and 0.18 for basic EPS (0.176) are the same story."""
    evidence, result = await _world()
    eps = [
        e
        for e in evidence
        if e.entity_id == "NVDA"
        and e.metric in {"EPSDiluted", "EPSBasic"}
        and period_of(e).fiscal_label == "FY2023"
    ]
    assert {str(quantity_of(e).value) for e in eps} >= {"0.17", "0.174"}
    assert not [c for c in result.conflicts if c.metric in {"EPSDiluted", "EPSBasic"}]


async def test_providers_that_really_differ_are_reported_with_the_size_of_the_gap() -> None:
    """Checked by hand: FMP and Yahoo give Microsoft FY2025 depreciation and amortisation as
    34.153B and 29.433B (a 13.8% gap on the larger); a definition difference is possible but
    nothing in either record says so, so the cause is left as a true disagreement."""
    _, result = await _world()
    (conflict,) = [
        c
        for c in result.conflicts
        if (c.entity_id, c.metric, c.period and c.period.fiscal_label)
        == ("MSFT", "DepreciationAndAmortization", "FY2025")
    ]
    assert conflict.cause_candidates == (ConflictCause.TRUE_DISAGREEMENT,)
    assert conflict.max_relative_difference is not None
    assert Decimal("0.138") < conflict.max_relative_difference < Decimal("0.139")
    assert conflict.flagged


async def test_every_real_conflict_satisfies_the_invariants() -> None:
    evidence, result = await _world()
    by_id = _by_id(evidence)
    assert result.conflicts
    for c in result.conflicts:
        assert c.kind is ConflictKind.QUANTITATIVE
        members = [by_id[m] for m in c.members]
        assert len(members) >= 2
        assert {(m.entity_id, m.metric) for m in members} == {(c.entity_id, c.metric)}
        assert {period_of(m).fiscal_label for m in members} == {c.period.fiscal_label}  # type: ignore[union-attr]
        assert c.max_relative_difference is not None
        assert c.max_relative_difference > c.tolerance_applied  # type: ignore[operator]
        assert c.flagged == (c.max_relative_difference > Decimal("0.05"))
        assert c.cause_candidates


async def test_the_real_set_is_mostly_agreement_which_is_what_a_good_pipeline_looks_like() -> None:
    _, result = await _world()
    assert result.groups_examined > 150
    assert result.groups_agreeing / result.groups_examined > 0.9
    assert len(result.conflicts) == result.groups_examined - result.groups_agreeing


async def test_detecting_twice_over_real_evidence_gives_identical_conflicts() -> None:
    evidence, result = await _world()
    again = await ConflictEngine().detect(list(reversed(evidence)))
    assert again.conflicts == result.conflicts
    assert again.findings == result.findings
