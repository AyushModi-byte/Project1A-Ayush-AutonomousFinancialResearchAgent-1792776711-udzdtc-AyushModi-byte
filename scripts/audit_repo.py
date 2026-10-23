"""Independent audit of the repository against PRD.md and the traceability matrix (P56).

    python -m scripts.audit_repo            # writes FINAL_AUDIT_REPORT.md (about two minutes)

Reports only; it changes nothing but the report. Area checks live in ``scripts.audit_checks``, the
per-row verification of the traceability matrix in ``scripts.audit_rows``. Static analysis (ruff, mypy,
import contracts, schema and ledger checks) and the offline end-to-end run are executed here, and
their results quoted. The full test run is not repeated: its result and the coverage figure are read
from the files the runs wrote (``results/_p53_pytest.out``, ``results/_p56_cov.out``).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from scripts.audit_checks import Finding, area_checks
from scripts.audit_rows import Row, load_rows, verify_rows

__all__ = ["main"]

ROOT = Path.cwd()
OUT = Path("FINAL_AUDIT_REPORT.md")
ENV = {
    **os.environ,
    "PATH": f"{ROOT / '.venv' / 'Scripts'}{os.pathsep}{os.environ.get('PATH', '')}",
    "PYTHONIOENCODING": "utf-8",
}

#: The audit's own verdicts for the grouped rows whose status was never updated (evidence checked here).
OVERRIDES: dict[str, tuple[str, str]] = {
    "FR-012": (
        "PASS",
        "ara/budget.py (TaskBudget: call, attempt and deadline caps) and tests/unit/test_budget.py; the executor refuses past the cap (BudgetExhaustedError); row status was never updated.",
    ),
    "MEM-006": (
        "PASS",
        "scripts/seed_corpus.py + config/seed_corpus.yaml; results/seed_corpus_report.md (1,652 records, 35 companies); Challenge 7 run before and after. Row status was never updated.",
    ),
    "SYN-007": (
        "PASS",
        "synthesis/confidence.py, agent/degradation.py; tests/unit/test_confidence.py and test_gap_confidence.py; every section carries a confidence and its reductions are disclosed. Row status was never updated.",
    ),
    "ERR-006": (
        "PASS",
        "agent/fault_injection.py, tools/fault_gate.py, config/faults.yaml (profiles 10% and challenge_8 50%), tests/stress/test_failure_matrix.py (254 tests), tests/faults/; run via `run_challenge --inject-faults/--seed`. The row names scripts/inject.py, which does not exist (the blueprint's inject_failures.py neither).",
    ),
    "TOOL-001..012": (
        "PARTIAL",
        "see area A03: all 12 tools are built, registered, schema-validated and tested; the short-fall is fallback depth and live-span evidence for 4 pipeline-used tools.",
    ),
    "TEST-001..007": (
        "PASS",
        "tests/{unit,component,integration,e2e,stress,faults,fixtures}/ all populated; pytest-socket blocks the network; live tests marked and skipped without ARA_LIVE=1. Row status was never updated.",
    ),
    "OBS-003": (
        "PASS",
        "ToolCallRecord.reason and alternatives_rejected in every state.json; conflicts and resolutions as spans; evaluation/attribution.py; tests/unit/test_tracing.py, test_models.py. Row status was never updated.",
    ),
    "DOC-001..009": (
        "PARTIAL",
        "see area A16: all documents exist; the diagrams are in docs/ not the root; license, AI-tools confirmation and the video are the author's.",
    ),
    "NFR-001..008": (
        "FAIL",
        "NFR-001 latency under 5 min: met in 1 of 8 challenges (AB-5, Challenge 6: 239 s); NFR-002 tool efficiency 70%: 5 of 8; NFR-003 hallucination 0: met 8 of 8; NFR-004 free-tier budgets: met (governor, no quota breach in 8 live runs); NFR-005 five concurrent runs: stable offline (tests/stress, TD-230: not live); NFR-006 offline suite under 5 min: not met (26 min); NFR-007 no secrets: met (area A17); NFR-008 files at most 400 lines: not met (area A18b).",
    ),
    "RPT-012": (
        "PARTIAL",
        "run live in this audit (ARA_LIVE=1): as written it FAILS, because pytest's addopts `--allow-hosts=127.0.0.1,::1` blocks the real connection (tests/conftest.py exempts live tests only from the credential guard); with `--force-enable-socket` it PASSES (1 passed, 6 min 25 s). A test defect, not a pipeline defect.",
    ),
    "EVAL-024": (
        "PASS",
        "gold summaries are authored for AAPL, MSFT and TSLA (5 cited facts each; `python -m scripts.check_gold` prints OK) and benchmarks ran on Challenges 1-4 and 7; the row text still says NOT AUTHORED.",
    ),
    "EVL-028": (
        "PASS",
        "the benchmark harness ran on gold reports: BM-1..BM-5 values in results/challenge_{1,2,3,4,7}.metrics.json; the row text still says NOT RUN.",
    ),
}

#: Challenge acceptance (PRD section 75) against what the runs show; evidence from results/ and docs/challenges/.
CHALLENGES: dict[int, tuple[str, str]] = {
    1: (
        "PASS",
        "FA-1 1.0, FA-4 1.0, CO-1 1.0, formatting 1.0 (3-5 pp); as-of dates stated. Not met: CO-2, AD-1/2, AB-1, AB-4, AB-5 (813 s). docs/challenges/challenge_1.md.",
    ),
    2: (
        "PARTIAL",
        "guidance and a beat/miss table exist, but consensus is quoted from tier-4 press and never parsed, so no numeric beat or miss is computed (TD-220, TD-222); CO-3 2 years, AB-5 554 s.",
    ),
    3: (
        "PARTIAL",
        "CO-4 1.0 (risk factors mapped), AD-3 35, AD-4 2; formatting 0.833 (length outside 8-10 pp), FA-2 0.89, AB-5 1,494 s.",
    ),
    4: (
        "PARTIAL",
        "methodology note and segment table delivered; about 4,500 words against 10-12 pp (TD-224); market share rests on tier-5 pages; the demo recording the PRD asks for is not made (USER ACTION).",
    ),
    5: (
        "PASS",
        "conflict log results/challenge_5_conflict_log.json with classification and resolution; sentiment-fact divergence shown; formatting 1.0; no undisclosed unresolved conflict. Not met: AD-2, FA-2 0.84, AB-2 0.",
    ),
    6: (
        "PARTIAL",
        "disambiguation document and assumptions delivered; the themed analysis is thin (TD-226: one bank has an annual table, one has no figures); CO-2 2, AB-4 0.",
    ),
    7: (
        "PASS",
        "6 (unseeded) and 8 (seeded) companies retrieved from memory, AB-4 14.5 and 66, memory-derived claims keep original citations; seeded report 10.6 pp. Not met: AD-1/2/3 (themes are keyword matches, TD-227), AB-5 1,850 s (TD-228).",
    ),
    8: (
        "FAIL",
        "AB-2 0.80 (pooled 0.56) against the required 90%; report about 8.5 pp against 15-20 pp; the measured failure rate on the two target tools is 66.7% on 9 attempts each (interval 35-88%), the injector calibrates to 50.2% and 49.1% over 2,000 draws; gaps are disclosed and the injection was not weakened; quality 0.99 of Challenge 1 in the first scoring, 0.96 after the judge filled its gaps (both provisional).",
    ),
}


def _run(*cmd: str, timeout: int = 900) -> tuple[int, str]:
    done = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
        env=ENV,
        timeout=timeout,
    )
    return done.returncode, (done.stdout + done.stderr).strip()


def _tail(text: str, n: int = 1) -> str:
    return " / ".join(text.splitlines()[-n:])


def _gate() -> Finding:
    steps = {
        "ruff check": (sys.executable, "-m", "ruff", "check", "."),
        "ruff format --check": (sys.executable, "-m", "ruff", "format", "--check", "."),
        "mypy": (sys.executable, "-m", "mypy"),
        "lint-imports": ("lint-imports",),
        "export_schemas --check": (sys.executable, "-m", "scripts.export_schemas", "--check"),
        "check_ledger": (sys.executable, "-m", "scripts.check_ledger"),
        "check_architecture": (sys.executable, "-m", "scripts.check_architecture"),
        "build_final_report --check": (
            sys.executable,
            "-m",
            "scripts.build_final_report",
            "--check",
        ),
        "build_trace_gallery --check": (
            sys.executable,
            "-m",
            "scripts.build_trace_gallery",
            "--check",
        ),
    }
    results = {name: _run(*cmd) for name, cmd in steps.items()}
    failed = [n for n, (rc, _) in results.items() if rc]
    suite = Path("results/_p53_pytest.out")
    last = (
        _tail(suite.read_text(encoding="utf-8", errors="ignore")) if suite.exists() else "no record"
    )
    return Finding(
        "A20",
        "make check (lint, types, import contracts, tests) and the project's own checks",
        "FAIL" if failed else "PASS",
        "; ".join(
            f"{n}: {'ok' if not rc else 'FAILED'} ({_tail(o)[:70]})"
            for n, (rc, o) in results.items()
        )
        + f". Full test run before this audit: {last}.",
        ", ".join(failed),
    )


def _e2e() -> Finding:
    out = ROOT / "results" / "_p56_audit_e2e"
    rc, _ = _run(
        "ara",
        "research",
        "Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.",
        "--offline-replay",
        "--non-interactive",
        "--no-memory",
        "--quiet",
        "--output-dir",
        str(out),
    )
    report = out / "report.md"
    body = report.read_text(encoding="utf-8") if report.exists() else ""
    ok = rc == 0 and "Data Limitations" in body and bool(re.search(r"FACT|CALCULATION", body))
    first, second = (
        Path("results/_p56_live_report_test.out"),
        Path("results/_p56_live_report_test2.out"),
    )
    note = ""
    if first.exists() and second.exists():
        note = (
            " The live report test (tests/component/test_report_live.py, RPT-012), run with ARA_LIVE=1: "
            f"as written: {_tail(first.read_text(encoding='utf-8', errors='ignore'))}; with --force-enable-socket: "
            f"{_tail(second.read_text(encoding='utf-8', errors='ignore'))}. The socket guard in addopts blocks it; the test needs an exemption."
        )
    return Finding(
        "A21",
        "Offline end-to-end run",
        "PASS" if ok else "FAIL",
        f"`ara research ... --offline-replay` exit {rc}; report.md {len(body.split())} words, Data Limitations section present, FACT/CALCULATION tags present.{note}",
    )


def _architecture() -> Finding:
    _, text = _run(sys.executable, "-m", "scripts.check_architecture")
    return Finding(
        "A02",
        "Architecture against the blueprint and the specification",
        "PARTIAL",
        f"docs/architecture_specification_final.md (about 9,600 words, 18 sections) is held to the code by scripts/check_architecture.py: {_tail(text)}; diagrams generated from graph/build.py; layering enforced by import-linter (2 contracts kept). "
        "The specification, not the blueprint, describes the built system (the blueprint still draws the evaluator as a graph stage).",
        "evaluator graph node is a placeholder (TD-137); ARCH-003 multi-agent extensibility is a node contract only; blueprint file names differ (area A18).",
    )


def _docs() -> Finding:
    readme = Path("README.md").read_text(encoding="utf-8")
    words = len(
        Path("docs/architecture_specification_final.md").read_text(encoding="utf-8").split()
    )
    adrs = len(
        re.findall(r"^## ADR-\d+", Path("docs/DECISIONS.md").read_text(encoding="utf-8"), re.M)
    )
    errors = len(re.findall(r"^## E\d", Path("ERROR_LOG.md").read_text(encoding="utf-8"), re.M))
    need = [
        "README.md",
        "docs/architecture_specification_final.md",
        "docs/architecture_diagram.svg",
        "docs/architecture_diagram.png",
        "docs/trace_gallery.md",
        "docs/evaluation_report_final.md",
        "docs/optimization_log.md",
        "ERROR_LOG.md",
        "docs/DECISIONS.md",
        "docs/REQUIREMENT_TRACEABILITY.md",
        "docs/TECHNICAL_DEBT.md",
        "results/stress_test_report.md",
        "results/token_usage_analysis.md",
        "docs/demo_script.md",
    ]
    missing = [n for n in need if not Path(n).exists()]
    return Finding(
        "A16",
        "Documentation set",
        "PARTIAL" if not missing else "FAIL",
        f"all present: {len(need) - len(missing)} of {len(need)} listed documents; README has an AI-tools section: {'AI tools used' in readme}; specification {words:,} words (about {words // 500} pages at 500 words a page); "
        f"{adrs} ADRs; ERROR_LOG.md has {errors} errors each with evidence; trace gallery 6 traces; evaluation report final and v2; optimization log with the P51 pass.",
        "diagrams are at docs/architecture_diagram.{svg,png}, the PRD names the repository root; README license section is a placeholder and the AI-tools table needs the author's confirmation; "
        "the ten-minute Challenge 4 video does not exist (docs/demo_script.md is the script).",
    )


def _challenges() -> Finding:
    rows = []
    for n, (verdict, evidence) in CHALLENGES.items():
        m = json.loads(Path(f"results/challenge_{n}.metrics.json").read_text(encoding="utf-8"))
        rows.append(
            f"C{n} {verdict}: {m['run']['mode']} run {m['run']['session_id']} on {m['generated_at'][:10]}, {m['run']['claims']} claims, {m['score']['points']:.1f}/{m['score']['max_points']} points. {evidence}"
        )
    worst = "FAIL" if any(v == "FAIL" for v, _ in CHALLENGES.values()) else "PARTIAL"
    return Finding(
        "A12",
        "All eight challenges: artifacts exist, real runs, criteria met",
        worst,
        " || ".join(rows),
        "Challenge 8 acceptance is not met; Challenges 2, 3, 4 and 6 are met with gaps the runs disclose.",
    )


def _verdict_table(rows: list[tuple[Row, str, str]]) -> list[str]:
    out = ["| id | requirement | class | verdict | evidence |", "|---|---|---|---|---|"]
    for row, verdict, evidence in rows:
        name = row.name.replace("|", "/")[:70]
        out.append(
            f"| {row.req} | {name} | {row.cls or '-'} | {verdict} | {evidence.replace('|', '/')[:200]} |"
        )
    return out


def main() -> None:
    """Run the audit and write ``FINAL_AUDIT_REPORT.md``."""
    started = datetime.now(UTC)
    findings = [
        *area_checks(Path("results/_p56_cov.out")),
        _architecture(),
        _challenges(),
        _docs(),
        _gate(),
        _e2e(),
    ]
    findings.sort(key=lambda f: f.ident)
    judged = {**OVERRIDES, **{f"CHAL-00{n}": v for n, v in CHALLENGES.items()}}
    matrix = Path("docs/REQUIREMENT_TRACEABILITY.md").read_text(encoding="utf-8")
    rows = verify_rows(load_rows(matrix), judged)
    row_counts = Counter(v for _, v, _ in rows)
    area_counts = Counter(f.verdict for f in findings)
    req_not_pass = [r for r, v, _ in rows if v != "PASS" and r.cls == "REQ"]
    doc = [
        "# Final audit report",
        "",
        f"Audit of ARA-1 against `PRD.md` and `docs/REQUIREMENT_TRACEABILITY.md`, run by `python -m scripts.audit_repo` on {started:%Y-%m-%d %H:%M} UTC at commit "
        f"`{subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True).stdout.strip()}`. The audit changed nothing in the repository except this file. "
        "Verdicts: PASS, FAIL, PARTIAL (present but short of the requirement, gap named) and NOT VERIFIED (could not be observed).",
        "",
        "## 1. Verdict",
        "",
        "**The project is not complete.** The PRD requires every REQUIRED item to be PASS, and the items in section 5 are not. "
        "The system itself is built and runs end to end: 12 tools, three memory layers, a 19-node graph, an 11-stage verifier, 22 metrics, "
        "eight live challenge runs, and a green offline suite. What is short is mainly engineering hygiene (file sizes, suite time), "
        "the acceptance of Challenge 8 and parts of Challenges 2, 3, 4 and 6, stale traceability rows, and items that are the author's to do.",
        "",
        "| | PASS | PARTIAL | FAIL | NOT VERIFIED |",
        "|---|---|---|---|---|",
        f"| Audit areas ({len(findings)}) | {area_counts['PASS']} | {area_counts['PARTIAL']} | {area_counts['FAIL']} | {area_counts['NOT VERIFIED']} |",
        f"| Traceability rows ({len(rows)}) | {row_counts['PASS']} | {row_counts['PARTIAL']} | {row_counts['FAIL']} | {row_counts['NOT VERIFIED']} |",
        "",
        "## 2. Audit areas",
        "",
        "| id | area | verdict | evidence | gap |",
        "|---|---|---|---|---|",
        *[
            f"| {f.ident} | {f.area} | **{f.verdict}** | {f.evidence.replace('|', '/')} | {f.gap.replace('|', '/') or '-'} |"
            for f in findings
        ],
        "",
        "## 3. Requirement rows that are not PASS",
        "",
        "Every row of the matrix was checked mechanically (status text, every named file exists, every named test file exists); "
        "section 7 lists all of them. Rows below are the ones that are not PASS, with the audit's own judgement where the status was never updated.",
        "",
        *_verdict_table([t for t in rows if t[1] != "PASS"]),
        "",
        "## 4. Reading the verdicts",
        "",
        "A PASS on a traceability row means the row's status says done, every file and test file it names exists, and the offline suite that contains those tests is green. "
        "It does not mean the requirement's wording was re-derived: that was done for the areas in section 2. Live-run claims rest on the committed run artefacts, not on a rerun.",
        "",
        "## 5. Blocking gaps (REQUIRED items not PASS)",
        "",
        "1. **NFR-008 / CLAUDE.md: file size.** 86 Python files exceed 400 lines (31 outside tests) and 17 exceed the hard stop of 600, among them `agent/plan_validator.py` (678).",
        "2. **NFR-006: offline suite under 5 minutes.** The full offline suite takes about 26 minutes. No fast subset is defined.",
        "3. **NFR-001: latency under 5 minutes.** Met in 1 of 8 live runs; the rest are 319 to 1,850 s, mostly provider and rate-limit waits.",
        "4. **Challenge 8 acceptance.** AB-2 0.80 (required 0.9; pooled 0.56 over three seeds), report 8.5 pages (required 15-20), and the 50% failure rate on the two target tools is shown on nine attempts each, not proven statistically.",
        "5. **Challenges 2, 3, 4, 6 are met with gaps** (consensus never parsed; report length outside range; no demo recording; thin bank analysis).",
        "6. **Traceability matrix is stale**: 9 grouped rows still say NOT_STARTED or IN_PROGRESS for work that is done, and ERR-006 names a script that does not exist.",
        "7. **Blueprint-named files absent**: `tests/test_tools.py`, `test_memory.py`, `test_agent.py`, `test_synthesis.py`, `scripts/inject_failures.py`, `tools/schemas/`, and the diagrams at the repository root.",
        "8. **The graph's `evaluator` node is a placeholder** (TD-137): a run's `state['metrics']` is empty and metrics are produced afterwards by `scripts/evaluate_run.py`; badges are never attached to a run (TD-236).",
        "9. **`.zetheta-project.json`** still has placeholder identity and date, and a stack list that does not match what is built.",
        "10. **Repository hygiene**: `p.out`, a 173 KB binary profiler dump committed in P08.",
        "",
        "Not blocking but worth knowing: Memory Master, Resilience, Insight Generator and Full Stack are not awarded or not evaluable (section 2, A11); AD-1 and AD-2 miss their targets in every challenge; "
        "the judge is not deterministic (Challenge 3's AB-3 moved from 3 to 4 on a re-score); live concurrency was not tested (TD-230).",
        "",
        "## 6. USER ACTION list",
        "",
        "1. Record the ten-minute Challenge 4 video from `docs/demo_script.md` (the PRD asks for it; the audit cannot).",
        "2. Review the DRAFT commentary in `docs/trace_gallery.md`; it is yours to defend.",
        "3. Confirm or extend the README AI-tools table (section 12) and choose a license (section 15).",
        "4. Fill `.zetheta-project.json`: `intern_identifier`, `submission_date`, and decide whether `tech_stack` should name the real stack (Gemini, Groq, Chroma, LangGraph).",
        "5. Decide the repository name and any transfer to the ZeTheta organisation, and submit the portal form.",
        "6. Confirm that the three gold summaries (AAPL, MSFT, TSLA) are your own work; `check_gold` accepts them as authored.",
        "7. Decide whether the Full Stack badge should count the four tools the pipeline uses itself (TD-236).",
        "8. Tell me which of the fixes below to make.",
        "",
        "## 7. Proposed fixes (not made; each needs your confirmation)",
        "",
        "| fix | covers | effort |",
        "|---|---|---|",
        "| Update the 9 stale matrix rows and ERR-006's path; delete `p.out` | gap 6, 10 | small |",
        "| Add the four blueprint test entry points as thin re-exports or markers, `tools/schemas/` alias, copy diagrams to the root | gap 7 | small |",
        "| Define a `fast` marker and a `make test-fast` that runs the offline suite in under 5 minutes; keep the full suite as is | gap 2 | small |",
        "| Split `agent/plan_validator.py` (and the other production files over 400, 31 in all) | gap 1 | large; the 600-line hard stop alone is 1 production file and 16 test files |",
        "| Run the evaluator as the graph's last node and attach badges, so a run carries its metrics | gap 8 | medium; needs live quota to validate |",
        "| Re-run Challenge 8 longer (more target-tool calls per seed) to measure the injection rate and AB-2 properly | gap 4 | medium; free-tier quota |",
        "| Fill `.zetheta-project.json` | gap 9 | yours |",
        "",
        "## 8. Every traceability row",
        "",
        *_verdict_table([t for t in rows if t[1] == "PASS"]),
        "",
    ]
    if req_not_pass:
        doc.append(f"<!-- REQUIRED rows not PASS: {len(req_not_pass)} -->")
    OUT.write_text("\n".join(doc) + "\n", encoding="utf-8")
    print(f"wrote {OUT}: areas {dict(area_counts)}, rows {dict(row_counts)}")


if __name__ == "__main__":
    main()
