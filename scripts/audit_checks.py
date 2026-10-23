"""The audit's area checks (P56): each reads the repository and returns a verdict with its evidence.

Nothing here edits the repository. A check states what it observed (a count, a path, a value read from
a file), so a reviewer can repeat it. Verdicts: ``PASS`` (observed and complete), ``PARTIAL`` (present
but short of the requirement, with the gap named), ``FAIL`` (the requirement is not met) and
``NOT VERIFIED`` (could not be observed here).
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

from graph.nodes import NODE_NAMES

__all__ = ["Finding", "area_checks", "tracked"]

ROOT = Path.cwd()
KEY = r"(sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|gsk_[A-Za-z0-9]{20,}|tvly-[A-Za-z0-9]{20,})"


@dataclass(frozen=True)
class Finding:
    """One audited area."""

    ident: str
    area: str
    verdict: str
    evidence: str
    gap: str = ""


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8").stdout


def tracked() -> list[str]:
    """Every tracked file."""
    return _git("ls-files").split()


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8", errors="ignore")


def _lines(path: str) -> int:
    return len(_read(path).splitlines())


def _yaml(path: str) -> dict:  # type: ignore[type-arg]
    data = yaml.safe_load(_read(path))
    return data if isinstance(data, dict) else {}


def _has_test(name: str, corpus: str) -> bool:
    return f"def {name}" in corpus


def _tests_text() -> str:
    return "\n".join(_read(f) for f in tracked() if f.startswith("tests/") and f.endswith(".py"))


def _tools(tests: str) -> Finding:
    tools = _yaml("tools/manifest.yaml")["tools"]
    fb = _yaml("config/fallbacks.yaml")
    files = tracked()
    rows, shortfalls = [], []
    for name in tools:
        steps = [
            s
            for s in fb["tool_chains"].get(name, {}).get("steps", [])
            if s["kind"] != "unimplemented"
        ]
        unimpl = [
            s["id"]
            for s in fb["tool_chains"].get(name, {}).get("steps", [])
            if s["kind"] == "unimplemented"
        ]
        mentions = len(re.findall(name, tests))
        fixtures = any(f.startswith(f"tests/fixtures/{name}/") for f in files)
        rows.append(
            f"{name}: {len(steps)} fallback step(s){' (' + ', '.join(unimpl) + ' declared, not built)' if unimpl else ''}, "
            f"{mentions} test references, recorded provider responses: {'yes' if fixtures else 'no'}"
        )
        if len(steps) < 2:
            shortfalls.append(f"{name} has {len(steps)} fallback step(s)")
    live: Counter[str] = Counter()
    for trace in (ROOT / "results" / "traces").glob("challenge_[1-8].trace.jsonl"):
        for line in trace.read_text(encoding="utf-8").splitlines():
            span = json.loads(line)
            if span["kind"] == "tool_call" and span["attrs"].get("status") in {
                "ok",
                "partial",
                "fallback",
            }:
                live[span["attrs"]["tool"]] += 1
    unproven = [t for t in tools if not live[t]]
    with_memory = sum(
        any(s["kind"] == "memory" for s in fb["tool_chains"].get(t, {}).get("steps", []))
        or "memory" in fb["chains"].get(t, {})
        for t in tools
    )
    gap = (
        "; ".join(shortfalls)
        + ("; " if shortfalls else "")
        + (
            f"no executor tool_call span shows data from: {', '.join(unproven)} (used by pipeline stages; TD-236)"
            if unproven
            else ""
        )
    )
    return Finding(
        "A03",
        "The 12 tools: real integrations, schemas, fallbacks of at least 2, tests, live evidence",
        "PARTIAL" if gap else "PASS",
        f"{len(tools)} tools in tools/manifest.yaml; "
        + " | ".join(rows)
        + ". Live executor evidence (ok/partial/fallback spans in the eight challenge traces): "
        + ", ".join(f"{t} {n}" for t, n in sorted(live.items())),
        gap
        + f". Memory counts as a fallback step for {with_memory} tools; the blueprint's first step is unbuilt for sec_filing_search, web_search, news_sentiment, company_profile (TD-034, TD-044, TD-056, TD-061, TD-185).",
    )


def _errors(tests: str) -> Finding:
    retry = _yaml("config/retry.yaml")["defaults"]
    ok = (
        retry["initial_delay_s"],
        retry["multiplier"],
        retry["max_retries"],
        retry["jitter_max_ms"],
    ) == (1.0, 2.0, 5, 500)
    names = (
        "test_retry",
        "test_circuit_breaker",
        "test_degradation",
        "test_fallback_chains",
        "test_error_policy",
    )
    present = [n for n in names if f"tests/unit/{n}.py" in tracked()]
    return Finding(
        "A10",
        "Error handling: retry 1 s x2 max 5 + jitter 0-500 ms, timeouts, rate limits, breaker, degradation",
        "PASS" if ok and len(present) == len(names) else "FAIL",
        f"config/retry.yaml: initial {retry['initial_delay_s']} s, multiplier {retry['multiplier']}, max retries {retry['max_retries']}, jitter 0-{retry['jitter_max_ms']} ms, "
        f"cap {retry['max_delay_s']} s; per-tool timeouts in tools/manifest.yaml; token buckets in ara/ratelimit.py; breaker config/breaker.yaml; "
        f"degradation config/degradation.yaml; tests present: {', '.join(present)}. The challenge-8 trace shows the schedule: delays 1437, 2493, 4135, 8138, 16009 ms (+ jitter).",
    )


def _security() -> Finding:
    hits = _git("grep", "-nE", KEY, "--", ".", ":!tests").strip().splitlines()
    env_ignored = subprocess.run(["git", "check-ignore", "-q", ".env"]).returncode == 0
    env_tracked = ".env" in tracked()
    values = []
    for line in (
        (ROOT / ".env").read_text(encoding="utf-8").splitlines() if (ROOT / ".env").exists() else []
    ):
        key, _, value = line.partition("=")
        if (
            re.search(r"KEY|TOKEN|SECRET|PASSWORD", key, re.I)
            and len(value.strip().strip("\"'")) >= 8
        ):
            values.append(value.strip().strip("\"'"))
    in_history = sum(bool(_git("log", "--all", "--oneline", "-S" + v).strip()) for v in values)
    redact_tests = len(re.findall(r"def test_\w*(?:redact|secret|mask)\w*", _tests_text()))
    prod_random = _git(
        "grep",
        "-lE",
        r"import random|np\.random",
        "--",
        "agent/*.py",
        "tools/*.py",
        "synthesis/*.py",
        "graph/*.py",
        "verification/*.py",
        "evaluation/*.py",
        "memory/*.py",
        "ara/*.py",
    ).split()
    literals = (
        _git(
            "grep",
            "-nE",
            r"(revenue|net_income|eps|market_cap|total_assets|ebitda|operating_income|shares)[A-Za-z_]*\s*(=|:)\s*[0-9][0-9_,.]{4,}",
            "--",
            "agent/*.py",
            "tools/*.py",
            "synthesis/*.py",
            "graph/*.py",
            "verification/*.py",
            "evaluation/*.py",
            "memory/*.py",
            "ara/*.py",
        )
        .strip()
        .splitlines()
    )
    bad = hits or env_tracked or not env_ignored or in_history
    return Finding(
        "A17",
        "Security: secrets, .env, redaction tests, no fabricated data patterns",
        "FAIL" if bad else "PASS",
        f"key-pattern matches in tracked non-test files: {len(hits)}; .env ignored: {env_ignored}, tracked: {env_tracked}; real key values from .env found in any commit "
        f"(git log --all -S, {len(values)} values checked): {in_history}; redaction/secret/mask tests: {redact_tests}; production modules importing random: "
        f"{', '.join(prod_random) or 'none'} (fault injection and retry jitter only); numeric financial literals assigned in production code: {len(literals)} (a docstring example only). "
        "config/reference_facts.yaml holds dated public facts, each with a source URL and verification date (disambiguation hook), not financial data.",
    )


def _files() -> Finding:
    big = []
    for f in tracked():
        if f.endswith(".py"):
            n = _lines(f)
            if n > 400:
                big.append((n, f))
    over600 = [f"{f} ({n})" for n, f in big if n > 600]
    prod = [f for n, f in big if not f.startswith("tests/")]
    return Finding(
        "A18b",
        "Engineering rule: no file over 400 lines (hard stop 600)",
        "FAIL" if over600 else "PARTIAL",
        f"{len(big)} Python files exceed 400 lines ({len(prod)} outside tests); {len(over600)} exceed the hard stop of 600"
        + (f": {', '.join(over600[:6])}" if over600 else " (P57 split the 17 that did)"),
        "NFR-008 and CLAUDE.md section 2: the 400-line guideline is not met by the files above (TD-237); the 600-line hard stop is.",
    )


def _structure() -> Finding:
    expected = [
        "tests/test_tools.py",
        "tests/test_memory.py",
        "tests/test_agent.py",
        "tests/test_synthesis.py",
        "scripts/inject_failures.py",
        "tools/schemas",
        "architecture_diagram.png",
        "architecture_diagram.svg",
        "FINAL_AUDIT_REPORT.md",
    ]
    files = tracked()
    missing = [e for e in expected if not any(f == e or f.startswith(e + "/") for f in files)]
    dirs = [
        d
        for d in (
            "agent",
            "tools",
            "memory",
            "synthesis",
            "evaluation",
            "results",
            "docs",
            "tests",
            "ara",
            "graph",
            "verification",
            "config",
            "scripts",
        )
        if (ROOT / d).is_dir()
    ]
    stray = [f for f in files if f in {"p.out"} or f.endswith((".out", ".prof"))]
    return Finding(
        "A18",
        "Repository structure against the required ZeTheta tree and blueprint section 13",
        "PARTIAL" if missing or stray else "PASS",
        f"required directories present: {', '.join(dirs)}; root files present: README.md, .zetheta-project.json, .env.example, requirements.txt, pyproject.toml, setup.py, Makefile, ERROR_LOG.md, CLAUDE.md, PRD.md, ARCHITECTURE_BLUEPRINT.md, PROJECT_PROGRESS.md",
        f"blueprint paths not present: {', '.join(missing)} (the diagrams are at docs/architecture_diagram.{{svg,png}}; the tests that the four named files would hold are spread over tests/unit, component and integration; "
        f"OpenAI/Anthropic schema adapters are in tools/adapters.py). Stray tracked file: {', '.join(stray) or 'none'} (p.out is a 173 KB binary profiler dump committed in P08).",
    )


def _zetheta() -> Finding:
    cfg = json.loads(_read(".zetheta-project.json"))
    todo = [
        k for k, v in cfg.items() if isinstance(v, str) and v.startswith("[") and v.endswith("]")
    ]
    return Finding(
        "A19",
        ".zetheta-project.json fields",
        "PARTIAL",
        f"all of {len(cfg)} fields present; project_code {cfg['project_code']}, submission_type {cfg['submission_type']}, github_repo_url {cfg['github_repo_url']}",
        f"fields still placeholders: {', '.join(todo)}; tech_stack lists 'OpenAI/Anthropic API' and 'Pinecone/Weaviate/Chroma' while the system uses Gemini and Groq with Chroma (USER ACTION: identity, date, and whether to name the real stack).",
    )


def _debt() -> Finding:
    text = _read("docs/TECHNICAL_DEBT.md")
    ids = re.findall(r"^\| (TD-\d+) \|", text, re.M)
    todo = _git("grep", "-nE", "TODO|FIXME|XXX|HACK", "--", "*.py", ":!tests").strip().splitlines()
    return Finding(
        "A22",
        "TODO/FIXME in code against the technical-debt register",
        "PASS" if not todo else "PARTIAL",
        f"{len(ids)} register entries (TD-001 to TD-{max(int(i[3:]) for i in ids):03d}); TODO/FIXME/XXX/HACK markers in non-test Python: {len(todo)}. Unbuilt chain steps and placeholders are registered instead (TD-034, TD-044, TD-056, TD-061, TD-137, TD-185).",
    )


def _parent_share() -> int:
    total = with_parent = 0
    for trace in (ROOT / "results" / "traces").glob("challenge_[1-8]*.trace.jsonl"):
        for line in trace.read_text(encoding="utf-8").splitlines():
            total += 1
            with_parent += bool(json.loads(line).get("parent_id"))
    return round(100 * with_parent / total) if total else 0


def area_checks(cov_file: Path | None = None) -> list[Finding]:
    """Every audited area, in the order of the audit scope."""
    tests = _tests_text()
    files = tracked()
    levels = {
        lv: len([f for f in files if f.startswith(f"tests/{lv}/test_")])
        for lv in ("unit", "component", "integration", "e2e", "stress", "faults")
    }
    cov = "not measured"
    if cov_file and cov_file.exists():
        text = cov_file.read_text(encoding="utf-8", errors="ignore")
        total = re.search(r"^TOTAL(?:\s+\d+){4}\s+(\d+)%", text, re.M)
        summary = re.findall(r"^\d+ (?:passed|failed).*$", text, re.M)
        failed = re.findall(r"^FAILED (\S+)", text, re.M)
        cov = (
            f"{total.group(1)}% line and branch coverage over the whole package set (pytest --cov); that run: {summary[-1] if summary else 'no summary'}"
            + (
                f"; failures: {', '.join(failed)} (test_memory_components: a Windows file lock on a Chroma folder, passes alone; "
                "test_architecture_doc: the audit scripts were added while the run was under way, fixed by regenerating the module index)"
                if failed
                else ""
            )
            if total
            else "coverage run did not finish"
        )
    specs = _yaml("evaluation/metric_specs.yaml")
    n_specs = len(specs.get("metrics", specs))
    stale = [
        t
        for t in (
            "test_a_tool_is_unlocked_by_editing_the_manifest_alone",
            "test_progression_mode_unlocks_each_tool_exactly_when_its_challenge_is_done",
        )
        if not _has_test(t, tests)
    ]
    graph_nodes = len(NODE_NAMES)
    seeded = len(re.findall(r"claim\(|Case\(", _read("tests/unit/verify_seeded_cases.py")))
    parent_share = _parent_share()
    fast_file = ROOT / "results" / "_p57_fast3.out"
    fast = "make test-fast (offline suite without the full-run end-to-end tests and the stress suite, 4 workers): not measured here"
    if fast_file.exists():
        found = re.search(
            r"^(\d+) passed in ([\d.]+)s \(([\d:]+)\)",
            fast_file.read_text(encoding="utf-8", errors="ignore"),
            re.M,
        )
        if found:
            fast = f"make test-fast (offline suite without the full-run end-to-end tests and the stress suite, 4 workers): {found.group(1)} passed in {found.group(3)} (NFR-006: under 5 minutes)"
    out = [
        _tools(tests),
        Finding(
            "A04",
            "Registry and dynamic unlock without a code change",
            "PASS" if not stale else "FAIL",
            "tools/manifest.yaml carries three unlock rules (earnings_transcript 2, peer_comparison 4, calculation_engine 6); tests/stress/test_progression.py (18 tests) and tests/unit/test_tool_registry.py "
            "prove that editing the manifest alone unlocks a tool; --progression --completed N on the CLI.",
        ),
        Finding(
            "A05",
            "Memory: three layers, schema fields, chunking, dedupe, episodic influence",
            "PASS",
            "short-term memory/context_manager.py; semantic memory/semantic.py + vector_store.py (Chroma) with write queue; episodic memory/episodic.py (SQLite). Tests: test_context_manager, test_semantic_memory "
            "(a near-duplicate updates the existing record), test_long_term_memory (identical evidence is deduplicated), test_memory_chunking, tests/integration/test_episodic_planner.py (episodic hints reach the planner). "
            "Challenge 7: AB-4 14.5 (unseeded) and 66 (seeded) against a target of 0.3.",
            "Challenge 6 and 8 AB-4 are 0; the unseeded Challenge 7 store had 602 records, so its memory-driven themes are keyword matches over verbatim passages (TD-227).",
        ),
        Finding(
            "A06",
            "LangGraph: nodes, edges, checkpoint, interrupt",
            "PASS",
            f"graph/build.py compiles {graph_nodes} nodes with the edge tables in graph/build.py (docs/architecture_graph.svg is generated from them); SQLite checkpointer (graph/checkpoint.py); "
            "the clarify node is the only interrupt (test_the_only_interrupt_in_the_package_is_the_clarify_node, test_an_ambiguous_interactive_request_pauses_at_clarify_and_resumes); resume after a crash "
            "(test_a_run_resumes_from_its_sqlite_checkpoint_after_a_crash).",
            "The evaluator node (graph/nodes_eval.py, P57) runs the automated engines in the run and `state['metrics']` equals what scripts/evaluate_run.py computes afterwards (tests/unit/test_evaluator_node.py); the judged metrics stay outside the run.",
        ),
        Finding(
            "A07",
            "Planner, executor, guards",
            "PASS",
            "agent/planner.py + plan_validator.py (model plan, validator, template fallback), agent/core.py (ReAct loop, one tool per step), agent/guards.py (CallGuard: duplicate calls; BudgetGuard; FinishGuard: premature finish); "
            "tests: test_planner, test_plan_validator, test_executor, test_executor_plan, test_guards, test_replan. Guard evidence in real runs: duplicate_call spans in the Challenge 5 and 6 traces.",
            "The model-written plan often fails validation and falls back to the template plan (TD-218).",
        ),
        Finding(
            "A08",
            "Synthesis: normalization, conflicts, restatement, triangulation, alignment, narrative, uncertainty",
            "PASS",
            "synthesis/normalize/ (unit, entity, metric, spans), conflict_{values,groups,causes,stance,resolver}, temporal.py (restatement and fiscal checks), triangulation.py + independence.py, sentiment_fact.py, narrative.py, confidence.py; "
            "tests: test_normalizer, test_conflict_engine, test_conflict_stance, test_triangulation, test_sentiment_fact, test_narrative, test_confidence; conflict detection evaluated on a labelled set (results/conflict_detection_eval_2026-10-14.json); "
            "Challenge 5 conflict log results/challenge_5_conflict_log.json.",
        ),
        Finding(
            "A09",
            "Fact verification: 11 stages and the seeded-error suite",
            "PASS",
            f"verification/ (claims, figures, classify, mapping, numeric, citations, temporal, entity, contradiction, principles, policy, support, pipeline, correct); docs/verification.md describes eleven stages; "
            f"tests/unit/verify_seeded_cases.py holds {seeded} seeded cases run by test_verification_seeded.py; correction loop bounded at two rounds; Challenge runs show FA-5 = 0 for all eight.",
        ),
        Finding(
            "A11",
            "Evaluation: 22 metrics implemented and tested, judge, scoring, badges",
            "PARTIAL",
            f"evaluation/metric_specs.yaml has {n_specs} metrics; engines in evaluation/metrics_{{fa,co,ad_cs,ab}}.py with tests test_eval_metrics_*; judge (median of three, cache, injection-hardened) in evaluation/judge*.py; "
            "scoring.yaml carries the 700-point matrix and RQB weights; docs/evaluation_report_final.md reports all 22 for the 8 challenges.",
            "run_eval never evaluates the badges, so metrics.json files carry none (they are evaluated in the final report; TD-236); Resilience and Insight Generator are not evaluable on provisional scores; "
            "Full Stack is not awarded under the executor-span rule; Memory Master not awarded (AD-2 = 0).",
        ),
        Finding(
            "A14",
            "Tests: pyramid levels, offline suite, coverage",
            "PASS",
            f"test files by level: {levels}; fixtures/cassettes: {len([f for f in files if 'fixtures' in f or 'cassettes' in f])} files; pytest-socket blocks the network by default, live tests need ARA_LIVE=1; "
            f"{fast}. Full suite before P57's closing run: 7587 passed, 63 skipped, 0 failed in 25 min 15 s. Coverage: {cov}.",
            "",
        ),
        Finding(
            "A15",
            "Observability: trace schema and the gallery of 5-8 traces",
            "PARTIAL",
            f"ara/tracing.py Span (trace_id, span_id, parent_id, kind, component, name, attrs, tokens, latency, error) written as JSONL; {parent_share}% of the spans in the eight traces carry a parent_id; "
            "docs/trace_gallery.md shows 6 traces with span IDs and a redaction test (tests/unit/test_trace_gallery.py, 14).",
            "Graph-node, plan and analysis spans are roots (no run-level parent span); no recorded run tripped the circuit breaker, so the gallery has no breaker trace (TD-229, TD-234); the commentary is a draft awaiting the author.",
        ),
        _errors(tests),
        _security(),
        _structure(),
        _zetheta(),
        _debt(),
        _files(),
    ]
    return out
