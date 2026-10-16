"""No claim is allowed for a disclosed gap section, whatever the draft says (P36; PRD §54)."""

from __future__ import annotations

from ara.models.enums import ClaimKind, ReportSection
from tests.unit.verify_support import NOW, claim, make_pipeline, verify
from verification.context import VerificationContext
from verification.gaps import check_gap_section
from verification.models import Check, IssueCode, Severity

GAPS = frozenset({"financial_analysis"})
FACT = "Microsoft revenue was 56,189 million in FY2022."


def ctx(gaps: frozenset[str] = GAPS) -> VerificationContext:
    return make_pipeline().context([], [], {}, NOW, None, gap_sections=gaps)


def test_a_claim_for_a_gap_section_is_a_blocking_finding() -> None:
    (issue,) = check_gap_section(claim("C1", FACT), ctx())
    assert issue.code is IssueCode.GAP_SECTION
    assert issue.check is Check.GAP
    assert issue.severity is Severity.BLOCK
    assert "financial_analysis" in issue.message


def test_a_claim_for_another_section_is_untouched() -> None:
    other = claim("C1", FACT, section=ReportSection.COMPANY_OVERVIEW)
    assert check_gap_section(other, ctx()) == []


def test_an_uncertainty_statement_of_the_gap_is_the_only_thing_allowed_in_it() -> None:
    said = claim(
        "C1",
        "This section could not be completed: every source failed.",
        kind=ClaimKind.UNCERTAINTY,
        evidence_ids=(),
        metric=None,
        entity_id=None,
    )
    assert check_gap_section(said, ctx()) == []


async def test_the_pipeline_removes_a_correct_claim_written_for_a_gap() -> None:
    # E3 really does say this, so without the gap rule the claim would verify.
    claims = [claim("C1", FACT, evidence_ids=("E3",), period=None)]
    free = await verify(claims)
    gapped = await verify(claims, gap_sections=GAPS)
    assert free.verdict("C1") != "removed"
    assert gapped.verdict("C1") == "removed"
    assert gapped.text("C1") == ""
    assert "gap_section" in gapped.codes("C1")
