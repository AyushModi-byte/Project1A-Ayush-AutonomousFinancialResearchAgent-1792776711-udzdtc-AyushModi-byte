"""Conflict resolution and triangulation over real recorded evidence (P29).

The same evidence as ``test_conflicts_real``: what the production extractors made of responses the
providers actually sent (P07-P13 cassettes). Nothing is typed in. The expectations below were
checked by hand against the figures, not derived from the resolver's output:

* Palantir's accrued liabilities at 31 December 2025 were filed twice (355,624,000 on 2026-02-17,
  409,552,000 on 2026-08-04): the newest filing is reported, the earlier one superseded;
* five Microsoft/NVIDIA figures that FMP and Yahoo report differently, with no third source in the
  recording: two origins of the same tier cannot be ranked, so the range is reported (NVIDIA's
  FY2023 operating income 4.224 billion against 5.577 billion, whose midpoint 4.9005 billion must
  not appear anywhere).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from ara.models.enums import ResolutionMethod, TriangulationOutcome
from ara.models.evidence import Evidence
from synthesis.settlement import Settlement
from tests.component.test_conflicts_real import _world
from tests.unit.norm_support import quantity_of
from tests.unit.resolution_support import Rig

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
_CACHE: list[tuple[tuple[Evidence, ...], Settlement]] = []


async def _settled() -> tuple[tuple[Evidence, ...], Settlement]:
    if not _CACHE:
        evidence, result = await _world()
        settlement = Rig.build().settler.settle(evidence, result.conflicts, now=NOW)
        _CACHE.append((evidence, settlement))
    return _CACHE[0]


async def test_every_real_conflict_is_resolved_and_accounted_for() -> None:
    evidence, settlement = await _settled()
    _, result = await _world()
    assert len(settlement.resolutions) == len(result.conflicts) == 6
    members = {c.conflict_id: c.members for c in result.conflicts}
    for res in settlement.resolutions:
        accounted = [*res.chosen_evidence, *res.rejected_evidence, *res.superseded_evidence]
        assert sorted(accounted) == sorted(members[res.conflict_id])
        assert res.rationale
        assert res.disclosure_text
    assert len(settlement.confidence) == len(evidence)
    assert all(0.0 <= v <= 1.0 for v in settlement.confidence.values())


async def test_palantirs_restatement_reports_the_august_filing_and_supersedes_february() -> None:
    evidence, settlement = await _settled()
    by_id = {e.evidence_id: e for e in evidence}
    (res,) = [r for r in settlement.resolutions if r.method is ResolutionMethod.RESTATEMENT_LATEST]
    (chosen,) = res.chosen_evidence
    (old,) = res.superseded_evidence
    assert quantity_of(by_id[chosen]).value == Decimal(409_552_000)
    filed = by_id[chosen].filing_date
    assert filed is not None
    assert filed.date().isoformat() == "2026-08-04"
    assert quantity_of(by_id[old]).value == Decimal(355_624_000)
    assert "was restated from $355.624 million" in res.disclosure_text
    assert "to $409.552 million" in res.disclosure_text
    assert "3. Restatement: the newest filing" in res.rationale


async def test_two_providers_of_one_tier_that_disagree_are_a_range_never_a_blend() -> None:
    _, settlement = await _settled()
    ranges = [r for r in settlement.resolutions if r.method is ResolutionMethod.RANGE_REPORTED]
    assert len(ranges) == 5
    nvda = next(r for r in ranges if "NVDA OperatingIncome" in r.disclosure_text)
    assert "range from $4.224 billion to $5.577 billion" in nvda.disclosure_text
    assert "$4.9" not in nvda.disclosure_text  # the midpoint, 4.9005 billion, is nobody's figure
    assert "Financial Modeling Prep" in nvda.disclosure_text
    assert "Yahoo Finance" in nvda.disclosure_text
    assert nvda.confidence < 0.5  # a range is low confidence


async def test_microsofts_revenue_is_corroborated_by_independent_origins() -> None:
    _, settlement = await _settled()
    revenue = [
        t for t in settlement.triangulations if t.entity_id == "MSFT" and t.metric == "Revenue"
    ]
    assert len(revenue) == 5
    assert {t.outcome for t in revenue} == {TriangulationOutcome.HIGH}
    assert sorted({t.independent_origins for t in revenue}) == [2, 3]
    assert all(t.agreeing_count == t.independent_origins for t in revenue)


async def test_each_real_disagreement_is_a_range_triangulation() -> None:
    _, settlement = await _settled()
    ranges = [t for t in settlement.triangulations if t.outcome is TriangulationOutcome.RANGE]
    assert len(ranges) == 5
    assert all(t.low is not None and t.high is not None and t.low < t.high for t in ranges)
    assert all(t.independent_origins == 2 for t in ranges)


async def test_the_audited_figure_is_trusted_more_than_a_lone_aggregator_figure() -> None:
    evidence, settlement = await _settled()
    sec = [e for e in evidence if e.source.tier == 1]
    lone = [
        e for e in evidence if e.source.tier == 2 and settlement.confidence[e.evidence_id] <= 0.5
    ]
    assert sec
    assert lone
    best_sec = max(settlement.confidence[e.evidence_id] for e in sec)
    assert best_sec > max(settlement.confidence[e.evidence_id] for e in lone)
