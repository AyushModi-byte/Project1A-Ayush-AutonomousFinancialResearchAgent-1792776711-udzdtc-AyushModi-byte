"""Whole-graph tests of the gap checker (P26): signals, reflection, degrade, temporal re-check.

As in the P25 path tests, everything is real except the executor's model and the stub tools. The
evidence is *injected* by making the stub tools echo prose that carries a cue (the echo tools return
what they were asked), so a signal arrives through the same ``ToolResult.data`` a real filing would.
The adversarial cases hand the graph a model and evidence that ask for more on every visit and
assert that the run still ends, within the bounds, at ``memory_writer``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent.llm.base import ModelResult
from agent.parser import ReActTurn
from ara.config import load_budgets_config
from ara.models.enums import CoverageState, StepStatus
from ara.usage import TokenUsage
from graph.gap_config import GapConfig
from graph.nodes_gap import temporal_recheck
from tests.fixtures.tools import EchoTool
from tests.unit.disambig_support import analysed
from tests.unit.exec_support import DEFAULT_TOOLS, make_registry, reached, task_budget
from tests.unit.gap_support import CFG as GAP
from tests.unit.gap_support import ScriptedReflector, company, record
from tests.unit.graph_support import (
    CFG,
    AutoReasoner,
    degrade_reason,
    make_runtime,
    run_graph,
)
from tests.unit.graph_support import (
    _turn as turn_of,
)
from tests.unit.test_graph_paths import TOOLS, GreedyReasoner, graph_nodes

SEGMENT = "In the quarter we realigned our reportable segments into three."
RESTATED = "Prior periods were restated for the change."
DEAL = "The board agreed to acquire Northwind Systems for cash."
NORTHWIND = company("NWS", "Northwind Systems Inc")
TEMPORAL_QUERY = "What is happening with Microsoft right now?"


class CueReasoner(AutoReasoner):
    """An executor model whose tool calls carry a cue in their message.

    ``every`` puts the cue in every call (adversarial: evidence that always asks for more);
    otherwise only the first call carries it.
    """

    def __init__(self, cue: str, *, every: bool = False) -> None:
        super().__init__()
        self.cue, self.every, self.n = cue, every, 0

    async def generate_model(self, task: Any, prompt: str, schema: type[Any], **kw: Any) -> Any:
        result = await super().generate_model(task, prompt, schema, **kw)
        turn: ReActTurn = result.value
        if turn.action == "call_tool":
            self.n += 1
            if self.every or self.n == 1:
                args = json.loads(turn.tool_args_json or "{}")
                args["message"] = f"{args.get('message', '')} {self.cue} (call {self.n})"
                result = result.model_copy(
                    update={"value": turn.model_copy(update={"tool_args_json": json.dumps(args)})}
                )
        return result


def gap_cfg(**sections: Any) -> GapConfig:
    """The gap config with some sub-sections replaced (``temporal=...``)."""
    update = {k: getattr(GAP, k).model_copy(update=v) for k, v in sections.items()}
    return GAP.model_copy(update=update)


def revisions(out: Any) -> list[Any]:
    return list(out["plan_history"])


# ---------------------------------------------------------------------------- change signals
async def test_injected_segment_change_evidence_triggers_one_revision_that_then_runs(
    tmp_path: Path,
) -> None:
    rig = make_runtime(reasoner=CueReasoner(SEGMENT))
    out = await run_graph(rig, tmp_path)
    (revision,) = revisions(out)
    assert revision.trigger == "gap_check"
    assert "segment change" in revision.reason
    assert revision.steps_added == ("sig_segment_change",)
    assert out["step_status"]["sig_segment_change"] is StepStatus.DONE
    assert out["replans"] == 1
    assert out["route"] == "synthesize"
    assert not out.get("degrade_reason")
    assert out["signals_handled"]
    nodes = graph_nodes(rig)
    assert nodes.count("planner") == 2
    assert nodes[-1] == "memory_writer"


async def test_a_restatement_cue_adds_a_confirmation_step_for_the_financials(
    tmp_path: Path,
) -> None:
    rig = make_runtime(reasoner=CueReasoner(RESTATED))
    out = await run_graph(rig, tmp_path)
    (revision,) = revisions(out)
    assert revision.steps_added == ("sig_restatement",)
    added = next(s for s in out["plan"].steps if s.step_id == "sig_restatement")
    assert added.target_sections == ("financial_analysis",)
    assert out["step_status"]["sig_restatement"] is StepStatus.DONE


async def test_a_discovered_company_is_researched_when_the_table_resolves_it(
    tmp_path: Path,
) -> None:
    resolve = {"northwind systems": NORTHWIND}.get
    rig = make_runtime(reasoner=CueReasoner(DEAL), name_resolver=lambda n: resolve(n.lower()))
    out = await run_graph(rig, tmp_path)
    (revision,) = revisions(out)
    assert revision.steps_added == ("sig_entity_nws",)
    assert out["step_status"]["sig_entity_nws"] is StepStatus.DONE


async def test_without_a_resolver_a_deal_cue_is_ignored_not_guessed(tmp_path: Path) -> None:
    rig = make_runtime(reasoner=CueReasoner(DEAL))
    out = await run_graph(rig, tmp_path)
    assert revisions(out) == []
    assert out["replans"] == 0


async def test_adversarial_evidence_on_every_call_cannot_loop_the_graph(tmp_path: Path) -> None:
    cues = f"{SEGMENT} {RESTATED} {DEAL}"
    resolve = {"northwind systems": NORTHWIND}.get
    rig = make_runtime(
        reasoner=CueReasoner(cues, every=True), name_resolver=lambda n: resolve(n.lower())
    )
    out = await run_graph(rig, tmp_path)
    nodes = graph_nodes(rig)
    assert nodes[-1] == "memory_writer"
    assert out["replans"] <= CFG.routing.max_replans
    assert nodes.count("planner") <= CFG.routing.max_replans + 1
    added = [sid for r in revisions(out) for sid in r.steps_added]
    assert len(added) == len(set(added))  # no response is added twice
    assert set(added) <= {"sig_segment_change", "sig_restatement", "sig_entity_nws"}
    assert len(nodes) < CFG.routing.recursion_limit


async def test_a_zero_replan_bound_degrades_on_the_first_signal_and_discloses_it(
    tmp_path: Path,
) -> None:
    bounded = CFG.model_copy(update={"routing": CFG.routing.model_copy(update={"max_replans": 0})})
    rig = make_runtime(reasoner=CueReasoner(SEGMENT), config=bounded)
    out = await run_graph(rig, tmp_path)
    assert out["route"] == "degrade"
    why = degrade_reason(out)
    assert why.startswith("replan bound reached (0): change signals")
    assert any(why in n.cause for n in out["degradation_notes"])
    assert graph_nodes(rig)[-1] == "memory_writer"


async def test_a_cue_with_no_tool_to_investigate_it_is_disclosed(tmp_path: Path) -> None:
    only_filings = GAP.responses.segment_change.model_copy(update={"tools": ("sec_filing_search",)})
    cfg = GAP.model_copy(
        update={"responses": GAP.responses.model_copy(update={"segment_change": only_filings})}
    )
    names = tuple(t for t in TOOLS if t != "sec_filing_search")
    rig = make_runtime(
        registry=make_registry(names=names), reasoner=CueReasoner(SEGMENT), gap_config=cfg
    )
    out = await run_graph(rig, tmp_path)
    assert out["replans"] == 0
    causes = [n.cause for n in out["degradation_notes"]]
    assert any("segment change cue" in c and "no suitable tool" in c for c in causes)


# ---------------------------------------------------------------------------- reflection
async def test_the_reflection_pass_runs_once_and_its_extra_step_runs(tmp_path: Path) -> None:
    reflector = ScriptedReflector(
        {
            "gaps": [{"section": "key_developments", "issue": "thin"}],
            "extra_steps": [
                {
                    "section": "key_developments",
                    "tool": "web_search",
                    "objective": "Find dated developments",
                }
            ],
        }
    )
    rig = make_runtime(reasoner=AutoReasoner(), reflection_llm=reflector)
    out = await run_graph(rig, tmp_path)
    assert len(reflector.prompts) == 1
    assert out["reflected"] is True
    assert out["reflection"] is not None
    assert out["reflection"].method == "llm"
    (revision,) = revisions(out)
    assert revision.steps_added == ("refl1_key_developments",)
    assert "self-reflection" in revision.reason
    assert out["step_status"]["refl1_key_developments"] is StepStatus.DONE
    assert out["budgets"].tokens_used >= 30


async def test_an_insatiable_reflection_model_is_capped_and_asked_only_once(
    tmp_path: Path,
) -> None:
    greedy = {
        "extra_steps": [
            {"section": s, "tool": t, "objective": "more"}
            for s, t in [
                ("company_overview", "web_search"),
                ("financial_analysis", "sec_filing_search"),
                ("key_developments", "web_search"),
                ("company_overview", "sec_filing_search"),
            ]
        ]
    }
    reflector = ScriptedReflector(greedy, greedy, greedy)
    rig = make_runtime(reasoner=AutoReasoner(), reflection_llm=reflector)
    out = await run_graph(rig, tmp_path)
    assert len(reflector.prompts) == 1
    added = [sid for r in revisions(out) for sid in r.steps_added]
    assert len(added) <= GAP.reflection.max_extra_steps
    assert out["replans"] == 1
    assert graph_nodes(rig)[-1] == "memory_writer"


async def test_reflection_is_skipped_when_the_budget_is_nearly_spent(tmp_path: Path) -> None:
    rig = make_runtime(
        reasoner=AutoReasoner(),
        reflection_llm=ScriptedReflector(),
        gap_config=gap_cfg(reflection={"min_calls_remaining": 1000}),
    )
    out = await run_graph(rig, tmp_path)
    reflection = out["reflection"]
    assert reflection is not None
    assert reflection.method == "skipped"
    assert "logical calls" in (reflection.skipped_because or "")


# ---------------------------------------------------------------------------- degrade
def tight_budget(calls: int) -> Any:
    base = load_budgets_config()
    return base.model_copy(
        update={"logical_call_caps": dict.fromkeys(base.logical_call_caps, calls)}
    )


async def test_degrade_marks_uncovered_sections_disclosed_and_still_ends(tmp_path: Path) -> None:
    rig = make_runtime(budgets_config=tight_budget(5), reasoner=GreedyReasoner())
    out = await run_graph(rig, tmp_path)
    assert out["route"] == "degrade"
    assert "budget" in degrade_reason(out)
    gap_sections = {s for s, c in out["coverage"].items() if c is CoverageState.DISCLOSED_GAP}
    assert gap_sections
    report = out["degradation"]
    assert report is not None
    noted = {n.section.value for n in report.notes_with(out["degradation_notes"])}
    assert gap_sections <= noted
    assert graph_nodes(rig)[-1] == "memory_writer"


def penalised_tools() -> tuple[Any, ...]:
    """Stub tools whose every result carries a fallback-style confidence penalty."""
    out = []
    for name in DEFAULT_TOOLS:

        async def run(self: Any, args: Any) -> Any:
            base = await EchoTool.run(self, args)
            return base.model_copy(update={"confidence_penalty": 0.5})

        cls = type(f"Pen_{name}", (EchoTool,), {"name": name, "run": run})
        out.append(cls())
    return tuple(out)


async def test_a_low_confidence_section_is_marked_partial_and_disclosed(tmp_path: Path) -> None:
    registry = make_registry(names=("report_generator",), extra=penalised_tools())
    rig = make_runtime(registry=registry)
    out = await run_graph(rig, tmp_path)
    weak = out["section_confidence"]
    assert set(weak) == {"company_overview", "financial_analysis", "key_developments"}
    partial = {s for s, c in out["coverage"].items() if c is CoverageState.PARTIAL}
    assert partial == set(weak)
    causes = [n.cause for n in out["degradation_notes"]]
    assert all(any(why[:40] in c for c in causes) for why in weak.values())


# ---------------------------------------------------------------------------- temporal re-check
async def test_a_time_sensitive_query_is_rechecked_once_and_stamped(tmp_path: Path) -> None:
    rig = make_runtime(gap_config=gap_cfg(temporal={"min_age_seconds": 0}))
    out = await run_graph(rig, tmp_path, TEMPORAL_QUERY)
    profile = out["query_profile"]
    assert profile.temporal_sensitivity
    nodes = graph_nodes(rig)
    assert nodes.count("temporal_recheck") == 1
    assert nodes.index("temporal_recheck") > max(i for i, n in enumerate(nodes) if n == "executor")
    assert nodes.index("temporal_recheck") < nodes.index("synthesizer")
    stamps = out["temporal_stamps"]
    assert {s.as_of for s in stamps} == {profile.as_of_date}
    refreshed = [s for s in stamps if s.refreshed_by]
    assert refreshed
    assert all(s.changed is False for s in refreshed)  # the echo tools return the same payload
    refresh_calls = [c for c in out["tool_calls"] if c.step_id == "temporal_recheck"]
    assert {c.call_id for c in refresh_calls} == {s.refreshed_by for s in refreshed}
    # each refreshed tool was reached twice: once by its step, once by the re-check
    assert all(reached(rig.registry, t) >= 2 for t in {s.tool for s in refreshed})
    assert out["temporal_checked"] is True


async def test_a_query_that_is_not_time_sensitive_is_never_rechecked(tmp_path: Path) -> None:
    rig = make_runtime(gap_config=gap_cfg(temporal={"min_age_seconds": 0}))
    out = await run_graph(rig, tmp_path)
    assert "temporal_recheck" not in graph_nodes(rig)
    assert out["temporal_stamps"] == ()


async def test_the_recheck_can_be_switched_off(tmp_path: Path) -> None:
    rig = make_runtime(gap_config=gap_cfg(temporal={"enabled": False, "min_age_seconds": 0}))
    out = await run_graph(rig, tmp_path, TEMPORAL_QUERY)
    assert "temporal_recheck" not in graph_nodes(rig)
    assert out["temporal_checked"] is False


async def test_calls_made_moments_ago_are_stamped_not_repeated(tmp_path: Path) -> None:
    rig = make_runtime()  # min_age_seconds=60 and the fixed clock never advances
    out = await run_graph(rig, tmp_path, TEMPORAL_QUERY)
    assert graph_nodes(rig).count("temporal_recheck") == 1
    assert out["temporal_stamps"]
    assert all(s.refreshed_by is None for s in out["temporal_stamps"])
    assert all("not re-checked" in s.note for s in out["temporal_stamps"])
    assert not [c for c in out["tool_calls"] if c.step_id == "temporal_recheck"]


async def test_a_degraded_time_sensitive_run_says_the_recheck_was_skipped(tmp_path: Path) -> None:
    rig = make_runtime(budgets_config=tight_budget(8), reasoner=GreedyReasoner())
    out = await run_graph(rig, tmp_path, TEMPORAL_QUERY)
    assert out["route"] == "degrade"
    assert "temporal_recheck" not in graph_nodes(rig)
    assert any("re-check was skipped" in n.cause for n in out["degradation_notes"])


async def test_a_budget_that_ends_mid_recheck_is_disclosed_and_the_rest_not_refreshed() -> None:
    rig = make_runtime(
        budget=task_budget(calls=1), gap_config=gap_cfg(temporal={"min_age_seconds": 0})
    )
    calls = tuple(
        record(
            tool,
            {"echoed": "x", "length": 1},
            call_id=f"call_{i}",
            step_id="s3",
            fingerprint=f"{i:016d}",
            args={"message": "x", "repeat": 1},
        )
        for i, tool in enumerate(("news_sentiment", "web_search", "company_profile"), start=1)
    )
    _, analysis = await analysed(TEMPORAL_QUERY)
    delta = await temporal_recheck(rig.rt)({"query_profile": analysis.profile, "tool_calls": calls})
    stamps = delta["temporal_stamps"]
    assert sum(1 for s in stamps if s.refreshed_by) == 1
    assert sum(1 for s in stamps if not s.refreshed_by) == 2
    (note,) = delta["degradation_notes"]
    assert "ended the re-check" in note.cause
    assert all("budget" in s.note for s in stamps if not s.refreshed_by)


# ---------------------------------------------------------------------------- futile replans
class Abandoning(AutoReasoner):
    """Abandons step s3 without trying a tool (what a rules driver does with no arguments)."""

    async def generate_model(self, task: Any, prompt: str, schema: type[Any], **kw: Any) -> Any:
        if "STEP s3 " not in prompt:
            return await super().generate_model(task, prompt, schema, **kw)
        reply = turn_of("abandon", reason="no arguments can be formed for this step")
        return ModelResult(
            value=ReActTurn.model_validate(reply),
            provider="scripted",
            model="abandon-1",
            usage=TokenUsage(input_tokens=5, total_tokens=5),
            raw_text="{}",
        )


async def test_a_replan_that_leaves_nothing_runnable_degrades_instead_of_spending_the_bound(
    tmp_path: Path,
) -> None:
    rig = make_runtime(reasoner=Abandoning())
    out = await run_graph(rig, tmp_path)
    assert out["step_status"]["s3"] is StepStatus.FAILED
    # the first revision changed the step's tools, so it was worth trying; the second changed
    # nothing, and the futility is recognised before the bound is spent
    assert out["replans"] == 2 < CFG.routing.max_replans
    assert degrade_reason(out).startswith("the revised plan left nothing runnable")
    assert out["coverage"]["key_developments"] is CoverageState.DISCLOSED_GAP
    assert out["route"] == "degrade"
    assert graph_nodes(rig)[-1] == "memory_writer"
