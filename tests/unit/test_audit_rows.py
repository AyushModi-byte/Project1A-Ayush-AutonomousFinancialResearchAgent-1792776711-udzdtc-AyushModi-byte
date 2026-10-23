"""The audit's row verification reads the matrix honestly (P56)."""

from __future__ import annotations

from scripts.audit_rows import load_rows, verify_rows

TABLE = """\
| REQ | Name | Class | Files | Tests | Status | Notes |
|---|---|---|---|---|---|---|
| R-1 | present | REQ | ara/budget.py | tests/unit/test_budget.py | DONE | ok |
| R-2 | file missing | REQ | ara/not_a_module.py | tests/unit/test_budget.py | DONE | ok |
| R-3 | never updated | REQ | ara/budget.py | tests/unit/test_budget.py | NOT_STARTED | - |
| R-4 | partial | REQ | ara/budget.py | tests/unit/test_budget.py | PARTIAL (P25) | gap |
| R-5 | no test named | REQ | docs/DECISIONS.md | - | DONE | doc |
| R-6 | prose | REQ | ara/budget.py (5 req/s, 21/21) | tests/unit/test_budget.py | DONE | ok |
| R-7 | braces | REQ | ara/{budget,clock}.py | tests/unit/test_budget.py | DONE | ok |
"""


def verdicts(overrides: dict[str, tuple[str, str]] | None = None) -> dict[str, str]:
    rows = load_rows(TABLE)
    return {row.req: verdict for row, verdict, _ in verify_rows(rows, overrides or {})}


def test_a_done_row_with_existing_files_and_tests_passes() -> None:
    assert verdicts()["R-1"] == "PASS"


def test_a_named_file_that_does_not_exist_fails_the_row() -> None:
    assert verdicts()["R-2"] == "FAIL"


def test_a_status_that_was_never_updated_is_not_verified_not_passed() -> None:
    assert verdicts()["R-3"] == "NOT VERIFIED"


def test_a_partial_status_stays_partial() -> None:
    assert verdicts()["R-4"] == "PARTIAL"


def test_a_document_row_without_a_test_passes_on_existence() -> None:
    assert verdicts()["R-5"] == "PASS"


def test_prose_in_a_files_cell_is_not_mistaken_for_a_path() -> None:
    assert verdicts()["R-6"] == "PASS"


def test_brace_lists_are_expanded() -> None:
    assert verdicts()["R-7"] == "PASS"


def test_the_audits_own_judgement_replaces_the_mechanical_one() -> None:
    assert verdicts({"R-3": ("PASS", "checked by hand")})["R-3"] == "PASS"
