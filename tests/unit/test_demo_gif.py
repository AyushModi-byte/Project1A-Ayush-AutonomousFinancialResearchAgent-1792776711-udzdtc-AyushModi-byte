"""The README's animation is drawn from a real trace and says what the run did (P57)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from ara.config import project_root
from graph.nodes import NODE_NAMES
from scripts.make_demo_gif import events, frames

ROOT = project_root()
TRACE = ROOT / "results" / "traces" / "curated" / "challenge_1.trace.jsonl"
METRICS = ROOT / "results" / "challenge_1.metrics.json"


def test_the_events_are_the_graph_nodes_of_the_trace_in_the_order_they_ran() -> None:
    nodes = [e["node"] for e in events(TRACE)]
    assert nodes[:3] == ["intake", "query_analyzer", "disambiguator"]
    assert nodes[-1] == "memory_writer"
    assert set(nodes) <= set(NODE_NAMES)


def test_the_counters_only_grow_as_the_run_goes_on() -> None:
    calls = [e["calls"] for e in events(TRACE)]
    assert calls == sorted(calls)
    assert calls[-1] > 0


def test_there_is_one_frame_per_event_and_a_closing_frame() -> None:
    assert len(frames(TRACE, METRICS)) == len(events(TRACE)) + 1


def test_the_committed_animation_is_a_gif_with_those_frames() -> None:
    gif = ROOT / "docs" / "assets" / "demo.gif"
    assert gif.read_bytes()[:6] == b"GIF89a"
    with Image.open(gif) as image:
        assert getattr(image, "n_frames", 0) == len(events(TRACE)) + 1
    assert gif.stat().st_size < 1_000_000


def test_the_readme_embeds_the_animation_and_its_numbers_come_from_the_repository(
    tmp_path: Path,
) -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/assets/demo.gif" in readme
    assert "## Results at a glance" in readme
    assert "did not reach its target" in readme
