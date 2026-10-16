"""The drafter's ledger: a sentence and its claim are made together from recorded facts (P37)."""

from __future__ import annotations

import pytest

from agent.draft_book import ClaimBook
from ara.models.enums import ClaimKind, ReportSection

S = ReportSection.FINANCIAL_ANALYSIS


def book() -> ClaimBook:
    return ClaimBook(
        {"E1": 0.9, "E2": 0.6, "C1": 0.75}, frozenset({"E1", "E2", "E3"}), frozenset({"C1"})
    )


def test_a_statement_and_its_claim_are_made_from_the_same_arguments() -> None:
    ledger = book()
    stmt = ledger.state(S, ClaimKind.FACT, "Revenue was $1.00 billion.", evidence_ids=("E1",))
    [claim] = ledger.claims
    assert (stmt.claim_id, stmt.text, stmt.kind) == (claim.claim_id, claim.text, claim.kind)
    assert stmt.evidence_ids == claim.evidence_ids == ("E1",)
    assert claim.section is S


def test_claim_ids_are_sequential_and_unique() -> None:
    ledger = book()
    for _ in range(3):
        ledger.state(S, ClaimKind.FACT, "A statement.", evidence_ids=("E1",))
    assert [c.claim_id for c in ledger.claims] == ["CL1", "CL2", "CL3"]


def test_an_id_the_run_does_not_hold_is_refused() -> None:
    ledger = book()
    with pytest.raises(ValueError, match="cites E99, which this run does not hold"):
        ledger.state(S, ClaimKind.FACT, "Invented.", evidence_ids=("E1", "E99"))
    with pytest.raises(ValueError, match="C9"):
        ledger.state(S, ClaimKind.CALCULATION, "Invented.", calc_ids=("C9",))
    assert ledger.claims == ()  # a refused statement registers nothing


def test_confidence_is_the_weakest_recorded_among_the_cited_ids() -> None:
    ledger = book()
    stmt = ledger.state(
        S, ClaimKind.CALCULATION, "Growth.", evidence_ids=("E1", "E2"), calc_ids=("C1",)
    )
    assert stmt.confidence == pytest.approx(0.6)
    assert ledger.claims[0].confidence == pytest.approx(0.6)


def test_a_statement_with_no_recorded_confidence_takes_the_runs_floor_and_says_so() -> None:
    ledger = book()
    stmt = ledger.state(S, ClaimKind.FACT, "No recorded confidence.", evidence_ids=("E3",))
    assert stmt.confidence == pytest.approx(0.6)  # the lowest the run recorded, never invented
    assert any("E3" in note for note in ledger.notes)


def test_an_explicit_confidence_is_used_as_given() -> None:
    ledger = book()
    stmt = ledger.state(S, ClaimKind.UNCERTAINTY, "A stated gap.", confidence=1.0)
    assert stmt.confidence == 1.0
    assert not ledger.notes


def test_a_claim_that_breaks_the_grounding_rules_is_refused() -> None:
    ledger = book()
    with pytest.raises(ValueError, match="tagged FACT but names no evidence"):
        ledger.state(S, ClaimKind.FACT, "Unsourced.")
