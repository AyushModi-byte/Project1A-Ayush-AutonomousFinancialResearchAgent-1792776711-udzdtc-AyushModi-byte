"""End to end: query -> verified, cited report plus metrics-ready artefacts (P37).

The Challenge 1 query runs through the **whole** graph on the recorded cassettes (offline replay: no
network, no model key, no memory) and the artefacts are read back from disk, the way a reader or the
evaluation stage will. A format test then runs the same query in each of the other three formats,
and an all-tools-down run checks that a report with nothing to say says nothing.

Replay data is historical, so no assertion here is about what Microsoft earned; the assertions are
that every sentence in the report traces to a record the run holds, that verification is
accounted for consistently, and that what could not be found is disclosed.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from ara.models.enums import ClaimKind, ReportFormat, Verdict
from ara.models.report import ReportDoc
from ara.models.report_blocks import CalloutBlock, ParagraphBlock, Statement
from ara.tracing import Span
from graph.challenges import load_challenge
from graph.runtime import OFFLINE_REPLAY, RunOptions
from scripts.research_run import RunResult
from scripts.run_challenge import run_challenge
from tools.report_auto import LEGEND
from tools.report_config import load_policy, load_template
from verification.figures import canonical_of_quantity, extract_figures

pytestmark = pytest.mark.slow

C1 = load_challenge(1)
MARKER = re.compile(r"\[(E\d+|C\d+)\]")


def run(tmp: Path, query: str, **options: object) -> RunResult:
    opts = RunOptions(interactive=False, mode=OFFLINE_REPLAY, **options)  # type: ignore[arg-type]
    return asyncio.run(run_challenge(query=query, options=opts, output_dir=tmp, use_memory=False))


@pytest.fixture(scope="module")
def c1(tmp_path_factory: pytest.TempPathFactory) -> RunResult:
    return run(tmp_path_factory.mktemp("challenge_1"), C1.query)


def statements(doc: ReportDoc) -> Iterator[Statement]:
    for node in doc.sections:
        for block in node.blocks:
            if isinstance(block, ParagraphBlock | CalloutBlock):
                yield from block.statements


def c1_spans(result: RunResult) -> list[Span]:
    lines = (result.output_dir / "trace.jsonl").read_text("utf-8").splitlines()
    return [Span.from_line(line) for line in lines]


def _section(md: str, heading: str) -> str:
    """Return the text of the section called ``heading`` (up to the next ``##`` heading)."""
    return md.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0].strip()


def report_of(result: RunResult) -> ReportDoc:
    report = result.state["final_report"]
    assert report is not None
    return report


def template_id(result: RunResult) -> str:
    context = result.state["plan_context"]
    assert context is not None
    return context.template.id


def markdown(result: RunResult) -> str:
    report = report_of(result)
    assert report.markdown is not None
    return report.markdown


# ------------------------------------------------------------------ the artefacts
def test_the_run_writes_the_report_trace_and_state_and_they_agree(c1: RunResult) -> None:
    out = c1.output_dir
    for name in ("report.md", "trace.jsonl", "state.json", "run_summary.md"):
        assert (out / name).stat().st_size > 0, name
    assert (out / "report.md").read_text("utf-8") == markdown(c1)
    state = json.loads((out / "state.json").read_text("utf-8"))
    assert state["final_report"]["markdown"] == markdown(c1)
    assert state["verification_status"] == "passed"
    assert state["mode"] == "offline_replay"
    assert (out / "trace.jsonl").read_text("utf-8") == Path(c1.trace_path or "").read_text("utf-8")


def test_the_report_says_it_replayed_recorded_data(c1: RunResult) -> None:
    md = markdown(c1)
    assert "replayed recorded provider responses" in md
    assert "not investment advice" in md
    assert "**Statement tags.**" in md


# ------------------------------------------------------------------ sections
def test_every_section_of_the_template_is_present_with_content_or_a_reason(c1: RunResult) -> None:
    template = load_template("company_profile")
    md = markdown(c1)
    present = re.findall(r"^## (.+)$", md, re.MULTILINE)
    policy = load_policy()
    for entry in template.sections:
        heading = policy.headings[entry.section]
        if not entry.required:
            continue
        assert heading in present, entry.section
        body = _section(md, heading)
        assert body, entry.section
        # content, or an explicit "Not completed" carrying its cause - never filler
        assert "_Not completed:" in body or MARKER.search(body) or "**" in body, entry.section
    assert present == [
        policy.headings[s.section]
        for s in template.sections
        if policy.headings[s.section] in present
    ]  # the template's order


def test_a_section_the_run_could_not_fill_is_disclosed_with_its_reason(c1: RunResult) -> None:
    md = markdown(c1)
    developments = md.split("## Key Developments\n", 1)[1].split("\n## ", 1)[0]
    assert "_Not completed:" in developments
    assert "Suggested action:" in developments
    limits = md.split("## Data Limitations\n", 1)[1].split("\n## ", 1)[0]
    assert "Key Developments" in limits
    assert "Recorded degradations" in limits
    assert "This report is incomplete." in md  # the executive-summary caveat


def test_the_scope_and_methodology_are_written_from_the_run_s_records(c1: RunResult) -> None:
    md = markdown(c1)
    assert f"**Question asked:** {C1.query}" in md
    method = md.split("## Research Methodology\n", 1)[1].split("\n## ", 1)[0]
    assert "| company_profile |" in method
    assert "| financial_data_api |" in method
    assert "**Memory.**" in method
    assert "disabled" in method
    assert "No call was served by a fallback source." in method or "served by" in method
    calls = [c.tool for c in c1.state["tool_calls"]]
    for tool in set(calls):
        assert f"| {tool} |" in method


# ------------------------------------------------------------------ every claim traced
def test_every_statement_is_a_verified_registered_claim_resolving_to_the_run(c1: RunResult) -> None:
    state = c1.state
    doc = report_of(c1)
    claims = {c.claim_id: c for c in state["verified_claims"]}
    results = {r.claim_id: r for r in state["verification_results"]}
    evidence = {e.evidence_id for e in state["evidence"]}
    calcs = {c.calc_id for c in state["calculations"]}
    listed = list(statements(doc))
    assert listed
    for stmt in listed:
        assert stmt.claim_id in claims, stmt.text
        assert results[stmt.claim_id].verdict is not Verdict.REMOVED
        assert set(stmt.evidence_ids) <= evidence
        assert set(stmt.calc_ids) <= calcs
        assert stmt.evidence_ids or stmt.calc_ids or stmt.kind is ClaimKind.UNCERTAINTY
    # A claim whose block the length control dropped is not in the document, and the report says
    # so; nothing else may be missing.
    missing = set(claims) - {s.claim_id for s in listed}
    assert {s.claim_id for s in listed} <= set(claims)
    if missing:
        assert "Omitted for length" in markdown(c1)


def test_every_marker_in_the_report_points_at_a_listed_source_or_calculation(c1: RunResult) -> None:
    md = markdown(c1)
    sources = md.split("## Sources\n", 1)[1].split("\n## ", 1)[0]
    body = md.split("## Sources\n", 1)[0]
    cited = set(MARKER.findall(body.split("**Statement tags.**", 1)[1].split("\n", 1)[1]))
    assert cited
    for marker in cited:
        assert f"[{marker}]" in sources, marker
    held = {e.evidence_id for e in c1.state["evidence"]} | {
        c.calc_id for c in c1.state["calculations"]
    }
    assert cited <= held


def test_every_figure_a_numeric_claim_states_matches_its_record(c1: RunResult) -> None:
    """Independent of the verifier: re-read each numeric FACT's sentence against its evidence."""
    by_id = {e.evidence_id: e for e in c1.state["evidence"]}
    checked = 0
    for claim in c1.state["verified_claims"]:
        if claim.kind is not ClaimKind.FACT or claim.numeric is None or not claim.evidence_ids:
            continue
        figures = extract_figures(claim.text, bare_floor=1000)
        target = by_id[claim.evidence_ids[0]].quantity
        assert target is not None
        assert claim.numeric == target
        assert any(
            abs(f.canonical - canonical_of_quantity(target)) <= f.halfwidth for f in figures
        ), claim.text
        checked += 1
    assert checked >= 3


def test_no_statement_is_a_recommendation_or_a_prediction(c1: RunResult) -> None:
    banned = re.compile(
        r"\b(we recommend|you should (buy|sell|hold)|price target|will (rise|fall))\b", re.I
    )
    assert not banned.search(markdown(c1).split("**Statement tags.**", 1)[1])


# ------------------------------------------------------------------ verification appendix
def test_the_verification_appendix_and_the_report_account_for_the_same_claims(
    c1: RunResult,
) -> None:
    state = c1.state
    appendix = state["verification_appendix"]
    assert appendix is not None
    notes = _section(markdown(c1), "Confidence & Verification Notes")
    table = {k: int(v) for k, v in re.findall(r"^\| (\w+) \| (\d+) \|$", notes, re.MULTILINE)}
    in_report = {s.claim_id for s in statements(report_of(c1))}
    tally = {v.value: 0 for v in Verdict}
    for result in state["verification_results"]:
        if result.claim_id in in_report:
            tally[result.verdict.value] += 1
    # the report's table counts the claims it contains, plus those removed from the draft
    tally["removed"] = appendix.removed
    assert table == tally
    assert appendix.total == len(state["verification_results"])
    assert appendix.total == (
        appendix.verified
        + appendix.corrected
        + appendix.downgraded
        + appendix.unverifiable
        + appendix.removed
    )
    assert f"**Statements in this report:** {len(in_report)}" in notes
    assert "0 statement(s) carry no verification result." in notes
    # every checked claim is somewhere: in the report, removed, or omitted for length (and said so)
    omitted = {r.claim_id for r in state["verification_results"]} - in_report
    omitted -= {r.claim_id for r in state["verification_results"] if r.verdict is Verdict.REMOVED}
    if omitted:
        assert f"**Omitted for length.** {len(omitted)} checked claim(s)" in notes
        assert "Omitted for length" in markdown(c1)  # the dropped blocks are listed
    assert not any(
        "refer to claims not in this report" in w
        for w in next(s for s in c1_spans(c1) if s.name == "report_render").attrs["warnings"]
    )


# ------------------------------------------------------------------ the trace
def test_the_trace_is_valid_and_covers_drafting_verification_and_rendering(c1: RunResult) -> None:
    lines = (c1.output_dir / "trace.jsonl").read_text("utf-8").splitlines()
    spans = [Span.from_line(line) for line in lines]
    ids = {s.span_id for s in spans}
    assert all(s.ts_end is not None for s in spans)
    assert all(s.parent_id is None or s.parent_id in ids for s in spans)
    names = [s.name for s in spans]
    for needed in ("drafter", "draft", "verifier", "reporter", "report_render", "memory_finalize"):
        assert needed in names, needed
    verdicts = [s for s in spans if s.name == "verification" and "claim_id" in s.attrs]
    assert {s.attrs["claim_id"] for s in verdicts} == {
        r.claim_id for r in c1.state["verification_results"]
    }
    render = next(s for s in spans if s.name == "report_render")
    assert render.attrs["statements"]
    assert names.index("drafter") < names.index("verifier") < names.index("reporter")


# ------------------------------------------------------------------ the other formats
def test_the_data_table_format_renders_its_template_with_traced_figures(
    tmp_path_factory: pytest.TempPathFactory, c1: RunResult
) -> None:
    result = run(
        tmp_path_factory.mktemp("data_table"), C1.query, output_format=ReportFormat.DATA_TABLE
    )
    report = report_of(result)
    md = report.markdown or ""
    template = load_template("data_table")
    assert template_id(result) == "data_table"
    assert md.startswith("# Microsoft Corp: Data table")
    assert list(re.findall(r"^## (.+)$", md, re.MULTILINE)) == [
        load_policy().headings[s.section] for s in template.sections
    ]
    assert "headline annual figures" in md
    claims = {c.claim_id for c in result.state["verified_claims"]}
    assert all(s.claim_id in claims for s in statements(report))
    assert result.state["verification_status"] == "passed"


@pytest.mark.parametrize("output_format", [ReportFormat.EXECUTIVE_BRIEF, ReportFormat.RISK_ALERT])
def test_a_short_format_plans_for_its_own_sections_and_discloses_what_the_replay_lacks(
    tmp_path_factory: pytest.TempPathFactory, output_format: ReportFormat
) -> None:
    """The recordings hold no news, which is all a brief or an alert researches (docs/planner.md).

    The report is therefore the honest one: its required sections are disclosed gaps, not filler.
    """
    result = run(
        tmp_path_factory.mktemp(output_format.value), C1.query, output_format=output_format
    )
    report = result.state["final_report"]
    assert report is not None
    md = report.markdown or ""
    assert template_id(result) == output_format.value
    assert md.startswith(f"# Microsoft Corp: {load_template(output_format.value).title}")
    assert "_Not completed:" in md
    assert not list(statements(report))
    assert "**Statement tags.**" in md
    assert len(md) < len(markdown_of_full_profile(tmp_path_factory))


def markdown_of_full_profile(tmp_path_factory: pytest.TempPathFactory) -> str:
    return markdown(run(tmp_path_factory.mktemp("full_for_size"), C1.query))


# ------------------------------------------------------------------ nothing gathered
def test_a_run_whose_sources_all_failed_produces_a_report_that_states_nothing(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    result = run(tmp_path_factory.mktemp("all_down"), C1.query, fault_profile="all_down")
    md = markdown(result)
    assert not result.state.get("evidence")
    assert not list(statements(report_of(result)))
    assert "No evidence is cited in this report." in md
    assert "_Not completed:" in md
    assert "Suggested action:" in md
    body = md.replace(LEGEND, "")
    assert not re.search(r"\$\s?\d|\d\s?%|\[E\d+\]", body)
    assert result.state["verification_status"] == "not_run"
