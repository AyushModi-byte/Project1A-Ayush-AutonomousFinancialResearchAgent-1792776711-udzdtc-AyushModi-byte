"""Conflict resolution against the worked examples (P29; Blueprint §8, PRD §38-§39).

Every case in ``tests/fixtures/conflicts/worked_examples.yaml`` is detected, resolved and
triangulated by the production classes, and must produce the expected method, cause, evidence
sets, disclosure wording and triangulation outcome. This is the acceptance test: "every documented
case yields the expected method and disclosure".
"""

from __future__ import annotations

from typing import Any

import pytest

from ara.models.enums import ResolutionMethod
from ara.models.evidence import Evidence
from tests.unit.resolution_support import NOW, Rig, load_worked, rec

CASES = load_worked()


def _records(spec: dict[str, Any]) -> list[Evidence]:
    out: list[Evidence] = []
    for raw in spec["records"]:
        fields = {k: v for k, v in raw.items() if k not in {"id", "value", "origin"}}
        out.append(rec(raw["id"], raw["value"], raw["origin"], **fields))
    return out


def test_the_worked_examples_cover_every_rule_and_outcome() -> None:
    methods = {c["expect"].get("method") for c in CASES} - {None}
    expected = {
        m.value
        for m in ResolutionMethod
        if m not in {ResolutionMethod.UNRESOLVED}  # stance only; see test_resolution_stance
    }
    assert methods == expected
    outcomes = {t["outcome"] for c in CASES for t in c["expect"].get("triangulations", [])}
    assert outcomes == {"high", "range", "single_source"}


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_the_worked_example(case: dict[str, Any]) -> None:
    rig = Rig.build()
    evidence = _records(case)
    expect = case["expect"]

    found = rig.conflicts(*evidence)
    assert len(found) == expect["conflicts"], [c.cause_candidates for c in found]

    if found:
        by_id = {e.evidence_id: e for e in evidence}
        res = rig.resolver.resolve(found[0], by_id, now=NOW)
        if "method" in expect:
            assert res.method.value == expect["method"], res.rationale
        if "cause" in expect:
            assert res.cause.value == expect["cause"]
        for key, got in (
            ("chosen", res.chosen_evidence),
            ("rejected", res.rejected_evidence),
            ("superseded", res.superseded_evidence),
        ):
            if key in expect:
                assert sorted(got) == sorted(expect[key]), f"{key}: {res.rationale}"
        for text in expect.get("disclosure", []):
            assert text in res.disclosure_text, res.disclosure_text
        for text in expect.get("absent", []):
            assert text not in res.disclosure_text, res.disclosure_text
        for text in expect.get("rationale", []):
            assert text in res.rationale, res.rationale
        for text in expect.get("residual", []):
            assert text in (res.residual_uncertainty or ""), res.residual_uncertainty
        # every conflict member is accounted for exactly once
        accounted = [*res.chosen_evidence, *res.rejected_evidence, *res.superseded_evidence]
        assert sorted(accounted) == sorted(found[0].members)

    if "triangulations" in expect:
        tris = rig.triangulator.triangulate(evidence)
        want = expect["triangulations"]
        assert [(t.metric, t.outcome.value) for t in tris] == [
            (w["metric"], w["outcome"]) for w in want
        ]
        for tri, w in zip(tris, want, strict=True):
            assert tri.independent_origins == w["origins"]
            assert tri.agreeing_count == w["agreeing"]


# ================================================== cases found by the mutation check (P29)
def _resolve(*evidence: Evidence):  # type: ignore[no-untyped-def]
    return Rig.build().resolve(*evidence)


def test_a_restatement_wins_even_when_the_filings_also_carry_different_as_of_dates() -> None:
    """The as-of difference is a consequence of the later filing, not a separate timing."""
    res = _resolve(
        rec("E1", "100000000000", "sec", filed="2023-07-27", source_as_of="2022-12-31"),
        rec("E2", "104000000000", "sec", filed="2024-07-30", source_as_of="2023-12-31"),
    )
    assert res.method is ResolutionMethod.RESTATEMENT_LATEST
    assert res.superseded_evidence == ("E1",)
    assert "more specific" in res.rationale


def test_two_primary_origins_that_disagree_are_a_range_not_a_pick() -> None:
    res = _resolve(
        rec("E1", "100000000000", "sec"),
        rec("E2", "90000000000", "sec", url="https://www.sec.gov/other"),
    )
    assert res.method is ResolutionMethod.RANGE_REPORTED
    assert sorted(res.chosen_evidence) == ["E1", "E2"]


def test_an_older_filing_that_agrees_with_the_latest_is_not_superseded() -> None:
    res = _resolve(
        rec("E1", "100000000000", "sec", filed="2023-07-27"),
        rec("E2", "104000000000", "sec", filed="2024-07-30"),
        rec("E3", "104000000000", "sec", filed="2023-09-01", url="https://www.sec.gov/amended"),
    )
    assert res.method is ResolutionMethod.RESTATEMENT_LATEST
    assert res.superseded_evidence == ("E1",)
    assert sorted(res.chosen_evidence) == ["E2", "E3"]


def test_a_range_rejects_the_lower_tier_figures_outside_the_tie() -> None:
    res = _resolve(
        rec("E1", "100000000000", "fmp"),
        rec("E2", "90000000000", "yahoo"),
        rec("E3", "80000000000", "reuters"),
    )
    assert res.method is ResolutionMethod.RANGE_REPORTED
    assert sorted(res.chosen_evidence) == ["E1", "E2"]
    assert res.rejected_evidence == ("E3",)
    assert "E3 (below the tied tier-2 values)" in res.rationale
