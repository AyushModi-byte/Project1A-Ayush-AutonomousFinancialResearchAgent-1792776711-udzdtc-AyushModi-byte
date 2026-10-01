"""Check the Error Audit artefacts for completeness and internal agreement (P03).

Three documents have to stay in step: the claims ledger (`docs/ERROR_AUDIT_LEDGER.md`), the written
log (`ERROR_LOG.md`) and the machine-readable registry (`config/error_audit_corrections.yaml`). This
script is what makes drift between them a build failure rather than a surprise in P56.

It checks:

1. **Ledger completeness** — every claim marked "verify = Y" carries a resolved status. An
   unresolved row is the thing this script exists to find, and its count is printed first.
2. **Ledger summary accuracy** — the status tallies printed at the bottom of the ledger match the
   rows actually in it, so the summary cannot quietly go stale.
3. **Log completeness** — every confirmed error has all nine required fields, and its claim IDs
   exist in the ledger.
4. **Guard coverage** — every error in the registry names a guard, and every error in the log
   appears in the registry (and vice versa).

Run it directly, or let ``make check`` run the equivalent assertions through
``tests/unit/test_error_audit_guards.py``::

    python scripts/check_ledger.py          # human-readable report
    python scripts/check_ledger.py --json   # machine-readable

Exit codes: ``0`` everything agrees · ``1`` a problem was found · ``2`` an artefact is missing or
unparsable.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import yaml

from ara.config import project_root

__all__ = [
    "CheckReport",
    "LedgerRow",
    "check_all",
    "load_corrections",
    "main",
    "parse_error_log",
    "parse_ledger",
]

LEDGER_PATH: Final = Path("docs/ERROR_AUDIT_LEDGER.md")
LOG_PATH: Final = Path("ERROR_LOG.md")
CORRECTIONS_PATH: Final = Path("config/error_audit_corrections.yaml")

#: Statuses a resolved claim may carry. Anything else is treated as unresolved.
RESOLVED_STATUSES: Final[frozenset[str]] = frozenset(
    {"OK", "ERROR", "CANDIDATE", "IMPRECISE", "N/A", "UNVERIFIED"}
)

#: The nine fields the audit protocol (PRD §86) requires for every confirmed error.
REQUIRED_LOG_FIELDS: Final[tuple[str, ...]] = (
    "Location",
    "Original claim",
    "Verification method",
    "Why incorrect",
    "Correct version",
    "Evidence",
    "Implementation impact",
    "Guard",
    "Resolution status",
)

#: A claim ID looks like `A-36`, `B-06`, `APP-11`.
_CLAIM_ID = re.compile(r"\b((?:APP|[A-F])-\d{2})\b")


@dataclass(frozen=True)
class LedgerRow:
    """One parsed claim from the ledger."""

    claim_id: str
    location: str
    category: str
    verify: bool
    method: str
    status_cell: str

    @property
    def status(self) -> str:
        """Return the leading status token, e.g. ``OK`` from ``OK — verified``."""
        cleaned = self.status_cell.strip().strip("*").strip()
        if cleaned.upper().startswith("N/A"):
            return "N/A"
        match = re.match(r"([A-Z/]+)", cleaned)
        return match.group(1) if match else ""

    @property
    def resolved(self) -> bool:
        """Return True when this row carries a recognised status."""
        return self.status in RESOLVED_STATUSES


@dataclass
class CheckReport:
    """Outcome of every check, in one place."""

    ledger_rows: int = 0
    verify_rows: int = 0
    unresolved: list[str] = field(default_factory=list)
    status_counts: dict[str, int] = field(default_factory=dict)
    summary_mismatches: list[str] = field(default_factory=list)
    log_errors: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Return True when nothing needs attention."""
        return not (self.unresolved or self.summary_mismatches or self.problems)


def _strip_markdown(cell: str) -> str:
    """Remove bold markers and collapse whitespace in a table cell."""
    return " ".join(cell.replace("**", "").split())


def parse_ledger(text: str) -> list[LedgerRow]:
    """Parse every claim row out of the ledger's markdown tables.

    A claim row is any table row whose first cell is a claim ID; everything else (headers,
    separators, the summary table) is skipped, so the parser does not need to know how many tables
    the document has.
    """
    rows: list[LedgerRow] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [_strip_markdown(cell) for cell in stripped.strip("|").split("|")]
        if len(cells) < 7:
            continue
        if not _CLAIM_ID.fullmatch(cells[0]):
            continue
        rows.append(
            LedgerRow(
                claim_id=cells[0],
                location=cells[1],
                category=cells[3],
                verify=cells[4].upper().startswith("Y"),
                method=cells[5],
                status_cell=cells[6],
            )
        )
    return rows


def parse_summary_counts(text: str) -> dict[str, int]:
    """Read the status tallies out of the ledger's summary table.

    Returns a mapping of status token to the count the document claims, so :func:`check_all` can
    compare it with the rows actually present.
    """
    counts: dict[str, int] = {}
    in_summary = False
    for line in text.splitlines():
        if line.startswith("## Ledger summary"):
            in_summary = True
            continue
        if in_summary and line.startswith("##"):
            break
        if not (in_summary and line.strip().startswith("|")):
            continue
        cells = [_strip_markdown(cell) for cell in line.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        label = cells[0].strip()
        number = re.match(r"(\d+)", cells[1].strip())
        if not number:
            continue
        if label.upper().startswith("TOTAL"):
            counts["Total"] = int(number.group(1))
            continue
        if label.upper().startswith("N/A"):
            counts["N/A"] = int(number.group(1))
            continue
        status = re.match(r"([A-Z/]+)", label)
        if status:
            counts[status.group(1)] = int(number.group(1))
    return counts


def parse_error_log(text: str) -> dict[str, dict[str, str]]:
    """Parse the confirmed-error sections of ``ERROR_LOG.md``.

    Returns a mapping of error ID (``E1``…) to its field table, so missing fields can be reported
    per error rather than as one undifferentiated failure.
    """
    entries: dict[str, dict[str, str]] = {}
    current: str | None = None
    for line in text.splitlines():
        heading = re.match(r"^##\s+(E\d+)\s+—", line)
        if heading:
            current = heading.group(1)
            entries[current] = {}
            continue
        if line.startswith("## ") and not heading:
            current = None
            continue
        if current and line.strip().startswith("|"):
            cells = [_strip_markdown(cell) for cell in line.strip().strip("|").split("|")]
            if len(cells) >= 2 and cells[0] not in {"Field", "---"}:
                entries[current][cells[0]] = cells[1]
    return entries


def load_corrections(path: Path) -> dict[str, object]:
    """Load the corrections registry.

    Raises:
        SystemExit: If the file is missing or not valid YAML; there is nothing to check without it.
    """
    try:
        parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"error: {path} is missing") from None
    except yaml.YAMLError as exc:
        raise SystemExit(f"error: {path} is not valid YAML: {exc}") from None
    if not isinstance(parsed, dict):
        raise SystemExit(f"error: {path} must contain a mapping at the top level")
    return parsed


def check_all(root: Path | None = None) -> CheckReport:
    """Run every check and return the report."""
    base = root or project_root()
    report = CheckReport()

    ledger_text = _read(base / LEDGER_PATH, report)
    log_text = _read(base / LOG_PATH, report)
    if ledger_text is None or log_text is None:
        return report
    corrections = load_corrections(base / CORRECTIONS_PATH)

    # 1. Ledger completeness.
    rows = parse_ledger(ledger_text)
    report.ledger_rows = len(rows)
    report.verify_rows = sum(1 for row in rows if row.verify)
    report.unresolved = [row.claim_id for row in rows if row.verify and not row.resolved]
    report.status_counts = dict(Counter(row.status for row in rows))

    duplicates = [item for item, n in Counter(row.claim_id for row in rows).items() if n > 1]
    if duplicates:
        report.problems.append(f"duplicate claim IDs in ledger: {', '.join(sorted(duplicates))}")

    # 2. Ledger summary accuracy.
    claimed = parse_summary_counts(ledger_text)
    for status, stated in claimed.items():
        if status == "Total":  # compared against the row count below, not against a status tally
            continue
        actual = report.status_counts.get(status, 0)
        if stated != actual:
            report.summary_mismatches.append(
                f"summary says {stated} {status} rows, ledger has {actual}"
            )
    stated_total = claimed.get("Total")
    if stated_total is not None and stated_total != report.ledger_rows:
        report.summary_mismatches.append(
            f"summary says {stated_total} total rows, ledger has {report.ledger_rows}"
        )

    # 3. Log completeness.
    entries = parse_error_log(log_text)
    known_ids = {row.claim_id for row in rows}
    for error_id, fields in sorted(entries.items()):
        missing = [name for name in REQUIRED_LOG_FIELDS if name not in fields]
        if missing:
            report.log_errors.append(f"{error_id} is missing field(s): {', '.join(missing)}")
        cited = _CLAIM_ID.findall(" ".join(fields.values()))
        if not cited:
            report.log_errors.append(f"{error_id} cites no ledger claim ID")
        for claim_id in cited:
            if claim_id not in known_ids:
                report.log_errors.append(f"{error_id} cites unknown claim ID {claim_id}")
    report.problems.extend(report.log_errors)

    # 4. Guard coverage and registry/log agreement.
    registry = corrections.get("corrections")
    if not isinstance(registry, list):
        report.problems.append("corrections registry has no `corrections` list")
        return report
    registry_ids = set()
    for item in registry:
        if not isinstance(item, dict):
            report.problems.append("corrections registry contains a non-mapping entry")
            continue
        error_id = str(item.get("id", ""))
        registry_ids.add(error_id)
        for key in ("claim_ids", "wrong", "correct", "guard", "guard_kind", "location"):
            if not item.get(key):
                report.problems.append(f"{error_id}: registry entry is missing `{key}`")
        for claim_id in item.get("claim_ids") or []:
            if str(claim_id) not in known_ids:
                report.problems.append(f"{error_id}: unknown claim ID {claim_id} in registry")

    only_in_log = sorted(set(entries) - registry_ids)
    only_in_registry = sorted(registry_ids - set(entries))
    if only_in_log:
        report.problems.append(f"in ERROR_LOG.md but not in the registry: {', '.join(only_in_log)}")
    if only_in_registry:
        report.problems.append(
            f"in the registry but not in ERROR_LOG.md: {', '.join(only_in_registry)}"
        )

    # Every claim the ledger marks ERROR must be cited by some logged error.
    cited_everywhere = set(_CLAIM_ID.findall(log_text))
    for row in rows:
        if row.status == "ERROR" and row.claim_id not in cited_everywhere:
            report.problems.append(
                f"ledger marks {row.claim_id} as ERROR but ERROR_LOG.md never cites it"
            )
    return report


def _read(path: Path, report: CheckReport) -> str | None:
    """Read a required artefact, recording a problem instead of raising if it is absent."""
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        report.problems.append(f"cannot read {path}: {exc.strerror}")
        return None


def render(report: CheckReport) -> str:
    """Render the report for a human reader."""
    lines = [
        "Error Audit ledger check",
        "========================",
        "",
        f"Unresolved claims: {len(report.unresolved)}",
    ]
    if report.unresolved:
        lines.append(f"  {', '.join(report.unresolved)}")
    else:
        lines.append("  (every claim marked verify=Y carries a resolved status)")
    lines += [
        "",
        f"Ledger rows: {report.ledger_rows} ({report.verify_rows} requiring verification)",
        "Status tally: "
        + ", ".join(f"{status}={count}" for status, count in sorted(report.status_counts.items())),
        "",
    ]
    for label, items in (
        ("Summary mismatches", report.summary_mismatches),
        ("Problems", [p for p in report.problems if p not in report.summary_mismatches]),
    ):
        if items:
            lines.append(f"{label}:")
            lines.extend(f"  - {item}" for item in items)
            lines.append("")
    lines.append("RESULT: OK" if report.ok else "RESULT: PROBLEMS FOUND")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    parser = argparse.ArgumentParser(description="Check the Error Audit artefacts.")
    parser.add_argument("--json", action="store_true", help="emit JSON instead of a report")
    args = parser.parse_args(argv)

    report = check_all()
    if args.json:
        print(
            json.dumps(
                {
                    "ledger_rows": report.ledger_rows,
                    "verify_rows": report.verify_rows,
                    "unresolved": report.unresolved,
                    "status_counts": report.status_counts,
                    "summary_mismatches": report.summary_mismatches,
                    "problems": report.problems,
                    "ok": report.ok,
                },
                indent=2,
            )
        )
    else:
        print(render(report))
    return 0 if report.ok else 1


if __name__ == "__main__":  # pragma: no cover - exercised through main() in tests
    raise SystemExit(main())
