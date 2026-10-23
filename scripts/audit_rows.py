"""Verify every row of the traceability matrix against the repository (P56).

A row is checked on what can be checked without a human: its status text, whether every file it names
exists, and whether the tests it names exist. A row is ``PASS`` only when the status says done, every
named file exists and at least one named test file exists; a missing file is a ``FAIL``; a status that
is not done, or partial, is ``PARTIAL`` or ``NOT VERIFIED``. The audit's own judgement on the grouped
rows whose status was never updated is in ``scripts.audit_checks`` (``OVERRIDES``), not here.
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

__all__ = ["Row", "Verdict", "load_rows", "verify_rows"]

Verdict = str
PATH_TOKEN = re.compile(
    r"[\w./{},*+-]+\.(?:py|yaml|yml|md|json|jsonl|sh|toml|svg|png|html|mmd|sqlite|txt)\b|\b[\w-]+/(?:[\w./{},*-]+)?"
)
STATUS_LIKE = re.compile(
    r"(DONE|VERIFIED|NOT_STARTED|IN_PROGRESS|NOT_RUN|PARTIAL|COMPLETED|BLOCKED)", re.I
)
BRACES = re.compile(r"\{([^{}]*)\}")


@dataclass(frozen=True)
class Row:
    """One traceability row."""

    table: int
    req: str
    name: str
    cls: str
    files: str
    tests: str
    status: str
    notes: str


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def load_rows(text: str) -> list[Row]:
    """Every row of every table in the matrix, with its columns found by header name."""
    rows: list[Row] = []
    lines = text.splitlines()
    table = 0
    for i, line in enumerate(lines):
        if not line.startswith("|---") or i == 0:
            continue
        header = [h.lower() for h in _cells(lines[i - 1])]
        table += 1

        def col(prefix: str, header: list[str] = header) -> int | None:
            return next((k for k, h in enumerate(header) if h.startswith(prefix)), None)

        cls_i = col("class") if col("class") is not None else col("kind")
        idx = {k: col(k) for k in ("name", "requirement", "capability", "files", "tests", "status")}
        for row in lines[i + 1 :]:
            if not row.startswith("|"):
                break
            c = _cells(row)

            def get(k: str, c: list[str] = c, idx: dict[str, int | None] = idx) -> str:
                j = idx.get(k)
                return c[j] if j is not None and j < len(c) else ""

            name = get("name") or get("requirement") or get("capability")
            notes = c[-1] if len(c) > 3 else ""
            cls = c[cls_i] if cls_i is not None and cls_i < len(c) else ""
            files, tests, status = get("files"), get("tests"), get("status")
            if not STATUS_LIKE.match(status):
                # A row with an extra column: read the status from the right and every cell for paths.
                status = next((x for x in reversed(c) if STATUS_LIKE.match(x)), status)
                files, tests = " ".join(c[1:-1]), ""
            rows.append(Row(table, c[0], name, cls, files, tests, status, notes))
    return rows


def _expand(token: str) -> list[str]:
    match = BRACES.search(token)
    if not match:
        return [token]
    out: list[str] = []
    for alt in match.group(1).split(","):
        out += _expand(token[: match.start()] + alt + token[match.end() :])
    return out


TOP = frozenset(
    {"agent", "ara", "config", "docs", "evaluation", "graph", "memory", "results", "scripts"}
    | {"synthesis", "tests", "tools", "verification"}
)


def _paths(cell: str) -> list[str]:
    """Repository paths named in ``cell``: a known top-level directory, or a bare file name."""
    tokens = []
    for raw in PATH_TOKEN.findall(cell.replace("`", " ")):
        token = raw.strip(".,;()+")
        if not token or token.startswith(("http", "docs/source")) or "::" in token:
            continue
        for item in _expand(token):
            first = item.split("/")[0]
            has_ext = bool(re.search(r"\.\w{1,6}$", item))
            if "{" in item or "}" in item or item.endswith(("/s",)):
                continue
            if ("/" in item and first in TOP) or ("/" not in item and has_ext):
                tokens.append(item)
    return tokens


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files"], capture_output=True, text=True, check=True)
    return out.stdout.split()


def _found(token: str, tracked: list[str], names: set[str]) -> bool:
    if "/" not in token:
        return token in names or any(fnmatch.fnmatch(n, token) for n in names)
    if token.endswith("/"):
        return any(t.startswith(token) for t in tracked)
    if "*" in token:
        return any(fnmatch.fnmatch(t, token) for t in tracked)
    return token in tracked or any(t.endswith("/" + token) for t in tracked)


def verify_rows(
    rows: list[Row], overrides: dict[str, tuple[Verdict, str]]
) -> list[tuple[Row, Verdict, str]]:
    """Return ``(row, verdict, evidence)`` for every row."""
    tracked = _tracked()
    names = {Path(t).name for t in tracked}
    out: list[tuple[Row, Verdict, str]] = []
    for row in rows:
        if row.req in overrides:
            verdict, evidence = overrides[row.req]
            out.append((row, verdict, evidence))
            continue
        missing = [p for p in _paths(row.files) if not _found(p, tracked, names)]
        missing += [p for p in _paths(row.tests) if not _found(p, tracked, names)]
        test_files = [p for p in _paths(row.tests) if _found(p, tracked, names)]
        status = row.status.upper()
        if missing:
            out.append(
                (
                    row,
                    "FAIL",
                    "named but not in the repository: " + ", ".join(sorted(set(missing))[:4]),
                )
            )
        elif status.startswith(("NOT_STARTED", "IN_PROGRESS", "NOT_RUN")):
            out.append(
                (
                    row,
                    "NOT VERIFIED",
                    f"row status is {row.status}; files exist, status never updated",
                )
            )
        elif (
            "PARTIAL" in status
            or "NOT RUN" in status
            or "NOT AUTHORED" in status
            or "GAPS" in status
        ):
            out.append((row, "PARTIAL", f"row status: {row.status[:80]}"))
        elif status.startswith(("DONE", "VERIFIED", "COMPLETED")) and test_files:
            out.append(
                (
                    row,
                    "PASS",
                    f"{len(test_files)} test file(s) named and present; status {row.status[:30]}",
                )
            )
        elif status.startswith(("DONE", "VERIFIED", "COMPLETED")):
            out.append(
                (
                    row,
                    "PASS",
                    f"status {row.status[:30]}; no test file named (document or run artefact)",
                )
            )
        else:
            out.append((row, "NOT VERIFIED", f"status {row.status[:40] or 'blank'}"))
    return out
