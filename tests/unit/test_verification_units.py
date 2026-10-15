"""The small pieces of the verification package (P31): ports, claim sweep, repairs, directory."""

from __future__ import annotations

from decimal import Decimal

import pytest

from ara.models.enums import ClaimKind, ReportSection, Unit
from ara.models.primitives import Quantity
from tests.unit.verify_doc_support import document, paragraph, section, statement
from tests.unit.verify_seeded_cases import P22, P23
from tests.unit.verify_support import NOW, claim, make_pipeline, store
from verification.claims import build_subjects, prepare
from verification.classify import ClaimClass, classify, fiscal_labels
from verification.correct import DocEdits, apply_fixes, apply_to_document, fold_fixes, merge_fixes
from verification.models import (
    Check,
    ClaimFix,
    Fix,
    Issue,
    IssueCode,
    PendingFix,
    Severity,
    TextEdit,
)
from verification.ports import RunEntityDirectory, find_quote

REVENUE = "Microsoft revenue was $61.9 billion in FY2023."


# ---------------------------------------------------------------------------- ports
def test_find_quote_is_verbatim_but_tolerates_whitespace_runs() -> None:
    text = "Competition in   cloud\nservices is intense."
    assert find_quote(text, "cloud services is") is not None
    assert find_quote(text, "competition") is None
    assert find_quote(text, "") is None


def test_the_run_directory_knows_its_entities_names_and_the_registry() -> None:
    directory = RunEntityDirectory(
        {"MSFT", "AAPL"}, {"MSFT": ("Microsoft",)}, registry=lambda t: t == "NVDA"
    )
    assert directory.is_known("MSFT")
    assert directory.is_known("NVDA")
    assert not directory.is_known("ZZZZ")
    assert directory.mentioned("Microsoft and AAPL grew") == {"MSFT", "AAPL"}
    assert directory.mentioned("the MSFTX fund") == frozenset()
    assert directory.mentioned("nothing here") == frozenset()


# ---------------------------------------------------------------------------- classification
@pytest.mark.parametrize(
    ("kwargs", "text", "figures", "expected"),
    [
        ({}, "Revenue rose to $5 billion.", True, ClaimClass.NUMERIC),
        ({"period": P23}, "Competition is intense.", False, ClaimClass.TEMPORAL),
        ({}, "In FY2023 competition was intense.", False, ClaimClass.TEMPORAL),
        ({}, "Competition is intense.", False, ClaimClass.ENTITY),
        ({"entity_id": None}, "Competition is intense.", False, ClaimClass.QUALITATIVE),
        (
            {"kind": ClaimKind.INTERPRETATION},
            "Demand may persist.",
            False,
            ClaimClass.INTERPRETATION,
        ),
    ],
)
def test_claims_are_classified(
    kwargs: dict[str, object], text: str, figures: bool, expected: ClaimClass
) -> None:
    assert classify(claim("C1", text, **kwargs), has_figures=figures) is expected


def test_fiscal_labels_are_read_as_written() -> None:
    assert fiscal_labels("FY2024Q3 beat fiscal year 2023 and fiscal 2022") == [
        "FY2024Q3",
        "fiscal year 2023",
        "fiscal 2022",
    ]


# ---------------------------------------------------------------------------- the sweep
def test_the_primary_figure_is_the_one_nearest_the_structured_number() -> None:
    q = Quantity(value=Decimal("61.9"), unit=Unit.CURRENCY, currency="USD", scale="billions")  # type: ignore[arg-type]
    subject = prepare(claim("C1", "Revenue rose 10.1% to $61.9 billion.", numeric=q), 1000)
    assert subject.asserted is not None
    assert subject.asserted.figure is not None
    assert subject.asserted.figure.raw.strip() == "$61.9 billion"
    assert [f.raw.strip() for f in subject.extras] == ["10.1%"]


def test_a_number_only_in_the_structured_field_is_still_checked() -> None:
    q = Quantity(value=Decimal(52), unit=Unit.CURRENCY, currency="USD", scale="billions")  # type: ignore[arg-type]
    subject = prepare(claim("C1", "Revenue was lower.", numeric=q), 1000)
    assert subject.asserted is not None
    assert subject.asserted.figure is None
    assert subject.asserted.canonical == Decimal("52000000000")


def test_with_several_figures_and_no_structured_number_none_is_primary() -> None:
    subject = prepare(claim("C1", "Revenue rose from $56.2 billion to $61.9 billion."), 1000)
    assert subject.asserted is None
    assert len(subject.extras) == 2


def test_statements_without_a_claim_become_claims_or_are_refused_with_a_reason() -> None:
    doc = document(
        section(
            ReportSection.FINANCIAL_ANALYSIS,
            paragraph(
                statement(REVENUE, claim_id="C1", evidence_ids=("E1",)),
                statement("Margins widened.", evidence_ids=("E1",)),
                statement("Margins widened a lot."),
            ),
        )
    )
    built = build_subjects([claim("C1", REVENUE)], doc, 1000)
    assert [s.claim.claim_id for s in built.subjects] == ["C1", "S-0-0-1"]
    assert built.subjects[1].location == (0, 0, 1)
    (refused,) = built.rejected
    assert refused.claim_id == "S-0-0-2"
    assert "no evidence" in refused.reason


# ---------------------------------------------------------------------------- repairs
def fix_issue(fix: Fix | None, severity: Severity = Severity.FIX) -> Issue:
    return Issue(
        code=IssueCode.NUMBER_MISMATCH, check=Check.NUMERIC, severity=severity, message="m", fix=fix
    )


def test_merge_fixes_combines_repairs_and_gives_up_if_any_has_none() -> None:
    a = Fix(edits=(TextEdit(old="a", new="b"),), drop_evidence=("E9",))
    b = Fix(edits=(TextEdit(old="a", new="b"), TextEdit(old="c", new="d")), period=P22)
    merged = merge_fixes([fix_issue(a), fix_issue(b)])
    assert merged is not None
    assert [e.old for e in merged.edits] == ["a", "c"]
    assert merged.drop_evidence == ("E9",)
    assert merged.period == P22
    assert merge_fixes([fix_issue(a), fix_issue(None)]) is None
    assert merge_fixes([fix_issue(None, Severity.DOWNGRADE)]) == Fix()


def test_apply_fixes_edits_the_text_and_ids_and_revalidates() -> None:
    original = claim("C1", "Revenue was $52.0 billion in FY2023.", evidence_ids=("E1", "E99"))
    fixed = apply_fixes(
        original,
        [Fix(edits=(TextEdit(old="$52.0 billion", new="$61.9 billion"),), drop_evidence=("E99",))],
    )
    assert fixed is not None
    assert fixed.text == "Revenue was $61.9 billion in FY2023."
    assert fixed.evidence_ids == ("E1",)


def test_a_repair_is_refused_when_its_text_is_gone_or_the_result_would_be_invalid() -> None:
    original = claim("C1", "Revenue was $52.0 billion.", evidence_ids=("E99",))
    assert apply_fixes(original, [Fix(edits=(TextEdit(old="nope", new="x"),))]) is None
    # dropping the only evidence leaves a FACT with none, which the model refuses
    assert apply_fixes(original, [Fix(drop_evidence=("E99",))]) is None


def test_repairs_accumulate_across_rounds_and_keep_the_first_original_text() -> None:
    first = fold_fixes(
        {}, {"C1": PendingFix(fix=Fix(), codes=(IssueCode.SCALE_SLIP,), text="old text")}, 1
    )
    second = fold_fixes(
        first,
        {
            "C1": PendingFix(
                fix=Fix(drop_evidence=("E9",)), codes=(IssueCode.EVIDENCE_MISSING,), text="newer"
            )
        },
        2,
    )
    record = second["C1"]
    assert isinstance(record, ClaimFix)
    assert record.original_text == "old text"
    assert len(record.fixes) == 2
    assert record.codes == (IssueCode.SCALE_SLIP, IssueCode.EVIDENCE_MISSING)
    assert record.attempts == 2


def test_an_edit_free_document_is_returned_as_the_same_object() -> None:
    doc = document(
        section(
            ReportSection.FINANCIAL_ANALYSIS, paragraph(statement(REVENUE, evidence_ids=("E1",)))
        )
    )
    assert apply_to_document(doc, DocEdits()) is doc
    assert not DocEdits().changes_anything(doc)


def test_markdown_bodies_are_edited_by_text() -> None:
    from ara.models.report import ReportSectionNode

    node = ReportSectionNode(
        section=ReportSection.FINANCIAL_ANALYSIS,
        heading="Financial analysis",
        body_markdown="Intro. Revenue was $52.0 billion. Outro.",
    )
    doc = document(node)
    edits = DocEdits()
    edits.texts["C1"] = ("$52.0 billion", "$61.9 billion")
    edits.removed_texts.add(" Outro.")
    out = apply_to_document(doc, edits)
    assert out.sections[0].body_markdown == "Intro. Revenue was $61.9 billion."


# ---------------------------------------------------------------------------- context
def test_the_context_indexes_numeric_evidence_by_entity_and_metric() -> None:
    ctx = make_pipeline().context(store(), [], {}, NOW)
    assert {e.evidence_id for e in ctx.numeric_evidence("MSFT", "Revenue")} == {
        "E1",
        "E2",
        "E3",
        "E4",
        "E9",
    }
    assert {e.evidence_id for e in ctx.numeric_evidence("aapl", "revenue")} == {"E5", "E6"}
    assert {e.entity_id for e in ctx.numeric_evidence(None, "Revenue")} == {"MSFT", "AAPL"}
    assert {e.metric for e in ctx.numeric_evidence("MSFT", None)} == {"Revenue", "NetIncome"}
    assert [e.evidence_id for e in ctx.evidence_for(["E1", "E99", "E3"])] == ["E1", "E3"]
