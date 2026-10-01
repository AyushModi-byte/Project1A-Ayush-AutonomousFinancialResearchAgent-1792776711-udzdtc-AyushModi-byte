"""Tests for scripts/check_ledger.py.

The checker is what will catch a future regression in the audit artefacts, so its detection logic is
tested against deliberately broken ledgers rather than only against the real one.
"""

import json
from pathlib import Path

import pytest

from scripts.check_ledger import (
    LedgerRow,
    check_all,
    load_corrections,
    main,
    parse_error_log,
    parse_ledger,
    parse_summary_counts,
    render,
)

HEADER = (
    "| Claim ID | Loc. | Claim | Category | Verify | Method | Status |\n"
    "|---|---|---|---|---|---|---|\n"
)


def ledger(rows: str, summary: str = "") -> str:
    """Build a minimal ledger document for the parser."""
    return f"# Ledger\n\n{HEADER}{rows}\n{summary}"


# --------------------------------------------------------------------------- row parsing
def test_parses_claim_rows_and_ignores_prose() -> None:
    text = ledger(
        "| A-01 | p.1 | something | count | Y | INT | OK - fine |\n"
        "| A-02 | p.2 | another | date | N | - | N/A |\n"
    )
    rows = parse_ledger("Some prose.\n\n" + text + "\nMore prose.\n")
    assert [row.claim_id for row in rows] == ["A-01", "A-02"]
    assert rows[0].verify is True
    assert rows[1].verify is False


def test_ignores_header_and_separator_rows() -> None:
    assert parse_ledger(ledger("")) == []


def test_ignores_tables_whose_first_cell_is_not_a_claim_id() -> None:
    text = "| Status | Rows |\n|---|---|\n| OK | 98 |\n"
    assert parse_ledger(text) == []


def test_strips_bold_markers_from_cells() -> None:
    row = "| **A-36** | **p.19** | x | **formula** | **Y** | **INT** | **ERROR -> E1** |\n"
    rows = parse_ledger(ledger(row))
    assert rows[0].claim_id == "A-36"
    assert rows[0].category == "formula"
    assert rows[0].verify is True
    assert rows[0].status == "ERROR"


def test_accepts_appendix_claim_ids() -> None:
    rows = parse_ledger(ledger("| APP-11 | p.70 | bps | formula | Y | EXT | OK |\n"))
    assert rows[0].claim_id == "APP-11"


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ("OK - verified", "OK"),
        ("ERROR -> E1", "ERROR"),
        ("CANDIDATE (R5) - note", "CANDIDATE"),
        ("N/A - descriptive", "N/A"),
        ("IMPRECISE", "IMPRECISE"),
        ("UNVERIFIED", "UNVERIFIED"),
        ("See A-26", "S"),
    ],
)
def test_status_token_extraction(cell: str, expected: str) -> None:
    row = LedgerRow("A-01", "p.1", "cat", True, "INT", cell)
    assert row.status == expected


def test_prose_status_is_treated_as_unresolved() -> None:
    """A cell like "See A-26" is exactly the sloppiness the checker exists to catch."""
    row = LedgerRow("A-44", "p.23", "cat", True, "INT", "See A-26 (R5)")
    assert row.resolved is False


def test_unverifiable_rows_need_no_status() -> None:
    rows = parse_ledger(ledger("| A-07 | p.3 | guidance | definition | N | - | N/A |\n"))
    assert rows[0].verify is False


# --------------------------------------------------------------------------- summary parsing
def test_parses_summary_counts() -> None:
    summary = (
        "## Ledger summary\n\n| Status | Rows |\n|---|---|\n"
        "| OK | 98 |\n| ERROR | 9 |\n| Total | 150 |\n"
    )
    assert parse_summary_counts(summary) == {"OK": 98, "ERROR": 9, "Total": 150}


def test_summary_parsing_stops_at_the_next_heading() -> None:
    text = (
        "## Ledger summary\n\n| Status | Rows |\n|---|---|\n| OK | 5 |\n"
        "\n## Something else\n\n| Status | Rows |\n|---|---|\n| OK | 999 |\n"
    )
    assert parse_summary_counts(text) == {"OK": 5}


def test_summary_handles_na_label() -> None:
    text = "## Ledger summary\n\n| Status | Rows |\n|---|---|\n| N/A | 20 |\n"
    assert parse_summary_counts(text) == {"N/A": 20}


# --------------------------------------------------------------------------- error log parsing
def test_parses_error_log_entries() -> None:
    log = (
        "# Log\n\n## E1 — Something wrong\n\n| Field | Content |\n|---|---|\n"
        "| **Location** | p.19 (ledger A-36) |\n| **Guard** | a guard |\n\n"
        "## E2 — Another\n\n| Field | Content |\n|---|---|\n| **Location** | p.21 |\n"
    )
    entries = parse_error_log(log)
    assert set(entries) == {"E1", "E2"}
    assert entries["E1"]["Location"] == "p.19 (ledger A-36)"
    assert entries["E1"]["Guard"] == "a guard"


def test_non_error_headings_end_the_current_entry() -> None:
    log = (
        "## E1 — Wrong\n\n| Field | Content |\n|---|---|\n| **Location** | p.1 |\n"
        "\n## Residual candidates\n\n| ID | Claim |\n|---|---|\n| R1 | x |\n"
    )
    entries = parse_error_log(log)
    assert set(entries) == {"E1"}
    assert "ID" not in entries["E1"]


# --------------------------------------------------------------------------- detection logic
def test_real_repository_artefacts_pass() -> None:
    report = check_all()
    assert report.ok, f"{report.problems} {report.summary_mismatches} {report.unresolved}"
    assert report.unresolved == []
    assert report.ledger_rows > 100


def test_detects_an_unresolved_claim(tmp_path: Path) -> None:
    _fake_repo(tmp_path, rows="| A-01 | p.1 | x | cat | Y | INT |  |\n")
    report = check_all(tmp_path)
    assert report.unresolved == ["A-01"]
    assert report.ok is False


def test_detects_a_summary_that_disagrees_with_the_rows(tmp_path: Path) -> None:
    _fake_repo(
        tmp_path,
        rows="| A-01 | p.1 | x | cat | Y | INT | OK |\n",
        summary="## Ledger summary\n\n| Status | Rows |\n|---|---|\n| OK | 42 |\n",
    )
    report = check_all(tmp_path)
    assert any("summary says 42 OK" in item for item in report.summary_mismatches)
    assert report.ok is False


def test_detects_a_wrong_total(tmp_path: Path) -> None:
    _fake_repo(
        tmp_path,
        rows="| A-01 | p.1 | x | cat | Y | INT | OK |\n",
        summary="## Ledger summary\n\n| Status | Rows |\n|---|---|\n| OK | 1 |\n| Total | 99 |\n",
    )
    report = check_all(tmp_path)
    assert any("99 total rows" in item for item in report.summary_mismatches)


def test_detects_duplicate_claim_ids(tmp_path: Path) -> None:
    _fake_repo(
        tmp_path,
        rows=("| A-01 | p.1 | x | cat | Y | INT | OK |\n| A-01 | p.2 | y | cat | Y | INT | OK |\n"),
    )
    report = check_all(tmp_path)
    assert any("duplicate claim IDs" in item for item in report.problems)


def test_detects_a_missing_required_field_in_the_log(tmp_path: Path) -> None:
    _fake_repo(
        tmp_path,
        rows="| A-01 | p.1 | x | cat | Y | INT | ERROR |\n",
        log=(
            "## E1 — Wrong\n\n| Field | Content |\n|---|---|\n"
            "| **Location** | p.1 (ledger A-01) |\n"
        ),
    )
    report = check_all(tmp_path)
    assert any("missing field" in item for item in report.log_errors)


def test_detects_a_log_entry_citing_an_unknown_claim(tmp_path: Path) -> None:
    _fake_repo(
        tmp_path,
        rows="| A-01 | p.1 | x | cat | Y | INT | OK |\n",
        log=_full_log_entry("E1", "ledger A-99"),
    )
    report = check_all(tmp_path)
    assert any("unknown claim ID A-99" in item for item in report.problems)


def test_detects_a_log_entry_missing_from_the_registry(tmp_path: Path) -> None:
    _fake_repo(
        tmp_path,
        rows="| A-01 | p.1 | x | cat | Y | INT | ERROR |\n",
        log=_full_log_entry("E1", "ledger A-01") + _full_log_entry("E2", "ledger A-01"),
    )
    report = check_all(tmp_path)
    assert any("not in the registry" in item for item in report.problems)


def test_detects_an_error_row_the_log_never_cites(tmp_path: Path) -> None:
    _fake_repo(
        tmp_path,
        rows=(
            "| A-01 | p.1 | x | cat | Y | INT | ERROR |\n"
            "| A-02 | p.2 | y | cat | Y | INT | ERROR |\n"
        ),
        log=_full_log_entry("E1", "ledger A-01"),
    )
    report = check_all(tmp_path)
    assert any("A-02" in item and "never cites it" in item for item in report.problems)


def test_detects_a_registry_entry_without_a_guard(tmp_path: Path) -> None:
    _fake_repo(
        tmp_path,
        rows="| A-01 | p.1 | x | cat | Y | INT | ERROR |\n",
        log=_full_log_entry("E1", "ledger A-01"),
        registry=(
            "corrections:\n  - id: E1\n    claim_ids: ['A-01']\n    location: p.1\n"
            "    wrong: w\n    correct: c\n"
        ),
    )
    report = check_all(tmp_path)
    assert any("missing `guard`" in item for item in report.problems)


def test_missing_artefact_is_reported_not_raised(tmp_path: Path) -> None:
    report = check_all(tmp_path)
    assert report.ok is False
    assert any("cannot read" in item for item in report.problems)


def test_malformed_registry_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "bad.yaml").write_text("just a string\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="must contain a mapping"):
        load_corrections(tmp_path / "bad.yaml")


def test_absent_registry_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="is missing"):
        load_corrections(tmp_path / "nope.yaml")


# --------------------------------------------------------------------------- rendering & CLI
def test_render_reports_a_clean_run() -> None:
    output = render(check_all())
    assert "Unresolved claims: 0" in output
    assert "RESULT: OK" in output


def test_main_exits_zero_on_the_real_repository(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "RESULT: OK" in capsys.readouterr().out


def test_main_json_output_is_machine_readable(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["unresolved"] == []
    assert payload["status_counts"]["ERROR"] == 9


# --------------------------------------------------------------------------- helpers
def _full_log_entry(error_id: str, citation: str) -> str:
    fields = (
        ("Location", f"p.1 ({citation})"),
        ("Original claim", "claim"),
        ("Verification method", "method"),
        ("Why incorrect", "because"),
        ("Correct version", "correct"),
        ("Evidence", "evidence"),
        ("Implementation impact", "impact"),
        ("Guard", "guard"),
        ("Resolution status", "RESOLVED"),
    )
    rows = "".join(f"| **{name}** | {value} |\n" for name, value in fields)
    return f"## {error_id} — Title\n\n| Field | Content |\n|---|---|\n{rows}\n"


def _fake_repo(
    root: Path,
    *,
    rows: str,
    summary: str = "",
    log: str | None = None,
    registry: str | None = None,
) -> None:
    """Write a minimal set of audit artefacts into ``root``."""
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "ERROR_AUDIT_LEDGER.md").write_text(ledger(rows, summary), encoding="utf-8")
    (root / "ERROR_LOG.md").write_text(
        log if log is not None else "# Log\n\nNo entries.\n", encoding="utf-8"
    )
    (root / "config" / "error_audit_corrections.yaml").write_text(
        registry
        if registry is not None
        else (
            "corrections:\n  - id: E1\n    claim_ids: ['A-01']\n    location: p.1\n"
            "    wrong: w\n    correct: c\n    guard: g\n    guard_kind: config\n"
        ),
        encoding="utf-8",
    )
