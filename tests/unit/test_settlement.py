"""Settlement and the synthesizer node: every resolution reaches state and trace (P29)."""

from __future__ import annotations

from typing import Any

from ara.models.enums import ResolutionMethod, SpanKind
from graph.nodes_synth import synthesizer
from synthesis.confidence import combine
from synthesis.engine import ConflictEngine
from tests.unit.graph_support import make_runtime
from tests.unit.resolution_support import NOW, Rig, calc, rec

RIG = Rig.build()


def _world() -> list[Any]:
    return [
        rec("E1", "100000000", "sec"),
        rec("E2", "100300000", "fmp"),
        rec("E3", "60000000", "yahoo"),
        rec("E4", "5000000", "sec", metric="Goodwill"),
    ]


# ============================================================================== the settlement
def test_settle_resolves_triangulates_and_scores() -> None:
    evidence = _world()
    conflicts = RIG.conflicts(*evidence)
    got = RIG.settler.settle(evidence, conflicts, now=NOW)
    assert [r.conflict_id for r in got.resolutions] == [c.conflict_id for c in conflicts]
    assert [t.metric for t in got.triangulations] == ["Revenue"]  # lone Goodwill is not critical
    assert set(got.confidence) == {"E1", "E2", "E3", "E4"}
    assert got.notes == ()


def test_the_sec_figure_corroborated_by_a_second_origin_outscores_a_lone_one() -> None:
    got = RIG.settler.settle(_world(), (), now=NOW)
    assert got.confidence["E1"] > got.confidence["E4"]  # E1 has FMP behind it, E4 is alone
    assert got.confidence["E3"] <= RIG.config.confidence.single_other_cap


def test_a_calculation_is_scored_as_its_weakest_input() -> None:
    evidence = _world()
    record = calc("C1", ["E1", "E3"])
    got = RIG.settler.settle(evidence, (), [record], now=NOW)
    assert got.confidence["C1"] == combine([got.confidence["E1"], got.confidence["E3"]])
    assert got.confidence["C1"] <= min(got.confidence["E1"], got.confidence["E3"])


def test_a_calculation_on_unscored_evidence_is_zero_and_says_so() -> None:
    got = RIG.settler.settle(_world(), (), [calc("C2", ["E1", "E99"])], now=NOW)
    assert got.confidence["C2"] == 0.0
    assert any("E99" in n and "C2" in n for n in got.notes)


def test_settling_nothing_is_empty() -> None:
    got = RIG.settler.settle([], (), now=NOW)
    assert (got.resolutions, got.triangulations, got.confidence, got.notes) == ((), (), {}, ())


# ============================================================================ the graph node
async def test_the_node_puts_every_resolution_in_state_and_in_the_trace_with_its_rationale() -> (
    None
):
    rig = make_runtime(conflict_engine=ConflictEngine(), settler=RIG.settler)
    state: Any = {"evidence": _world()}
    delta = await synthesizer(rig.rt)(state)

    (resolution,) = delta["resolutions"]
    assert resolution.method is ResolutionMethod.HIGHEST_TIER
    assert [c.conflict_id for c in delta["conflicts"]] == [resolution.conflict_id]
    assert [t.metric for t in delta["triangulations"]] == ["Revenue"]
    assert set(delta["confidence"]) == {"E1", "E2", "E3", "E4"}

    spans = {
        s.kind: s for s in rig.tracer.spans if s.kind in {SpanKind.CONFLICT, SpanKind.RESOLUTION}
    }
    assert spans[SpanKind.RESOLUTION].attrs["rationale"] == resolution.rationale
    assert spans[SpanKind.RESOLUTION].attrs["disclosure"] == resolution.disclosure_text
    assert spans[SpanKind.RESOLUTION].attrs["method"] == "highest_tier"
    assert spans[SpanKind.RESOLUTION].attrs["chosen"] == ["E1", "E2"]
    assert spans[SpanKind.CONFLICT].attrs["conflict_id"] == resolution.conflict_id
    assert spans[SpanKind.CONFLICT].attrs["causes"] == ["true_disagreement"]


async def test_the_node_still_discloses_only_what_remains_unbuilt() -> None:
    rig = make_runtime(conflict_engine=ConflictEngine(), settler=RIG.settler)
    delta = await synthesizer(rig.rt)({"evidence": _world()})  # type: ignore[typeddict-item]
    (note,) = delta["degradation_notes"]
    assert "not_yet_implemented" in note.cause
    assert "sentiment" in note.impact
    assert "resolve" not in note.impact


async def test_without_a_settler_detection_still_runs_and_nothing_is_resolved() -> None:
    rig = make_runtime(conflict_engine=ConflictEngine())
    delta = await synthesizer(rig.rt)({"evidence": _world()})  # type: ignore[typeddict-item]
    assert delta["conflicts"]
    assert "resolutions" not in delta


async def test_an_unscored_calculation_input_becomes_a_degradation_note() -> None:
    rig = make_runtime(conflict_engine=ConflictEngine(), settler=RIG.settler)
    state: Any = {"evidence": _world(), "calculations": (calc("C9", ["E1", "E77"]),)}
    delta = await synthesizer(rig.rt)(state)
    assert any("E77" in line for n in delta["degradation_notes"] for line in n.tried)
    assert delta["confidence"]["C9"] == 0.0
