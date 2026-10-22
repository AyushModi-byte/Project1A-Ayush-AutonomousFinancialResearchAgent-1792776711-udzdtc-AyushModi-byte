"""The architecture specification is held to the code (P54)."""

from __future__ import annotations

from pathlib import Path

import pytest

from ara.config import project_root
from graph.build import CONDITIONAL_EDGES, EDGES
from graph.nodes import NODE_NAMES
from scripts.build_architecture import DOC, adr_index, graph_source, layers_source
from scripts.check_architecture import check

DOC_TEXT = (project_root() / DOC).read_text(encoding="utf-8")


def problems_with(tmp_path: Path, text: str) -> list[str]:
    changed = tmp_path / "doc.md"
    changed.write_text(text, encoding="utf-8")
    return check(doc=changed)


def test_the_specification_matches_the_repository() -> None:
    assert check() == []


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("`agent/run_queue`", "agent run queue", "module not named: agent/run_queue"),
        ("`fact_checker`", "the checker", "tool not named: fact_checker"),
        ("`temporal_recheck`", "the recheck", "graph node not named: temporal_recheck"),
        ("`injected_fault`", "an injected fault", "span kind not named: injected_fault"),
        ("`scheduler.yaml`", "the scheduler file", "config file not named: scheduler.yaml"),
        ("The graph has 19 nodes", "The graph has 18 nodes", "graph node count"),
        ("21 error kinds", "20 error kinds", "error kind count"),
    ],
)
def test_a_missing_or_wrong_statement_is_reported(
    tmp_path: Path, old: str, new: str, expected: str
) -> None:
    assert old in DOC_TEXT
    found = problems_with(tmp_path, DOC_TEXT.replace(old, new))
    assert any(expected in line for line in found), found


def test_a_stale_decision_index_is_reported(tmp_path: Path) -> None:
    last = adr_index(project_root()).splitlines()[-1]
    found = problems_with(tmp_path, DOC_TEXT.replace(last + "\n", ""))
    assert any("ADR-INDEX appendix is out of date" in line for line in found)


def test_a_missing_marker_pair_is_reported(tmp_path: Path) -> None:
    found = problems_with(tmp_path, DOC_TEXT.replace("<!-- CONFIG-INDEX:START -->", ""))
    assert any("CONFIG-INDEX markers are missing" in line for line in found)


def test_a_document_under_ten_pages_is_reported(tmp_path: Path) -> None:
    found = problems_with(tmp_path, " ".join(DOC_TEXT.split()[:3000]))
    assert any("at least 5000" in line for line in found)


def test_the_diagram_sources_are_generated_from_the_code() -> None:
    graph = graph_source()
    for source, target in EDGES:
        assert f"{source} --> {target}" in graph
    for source, router, targets in CONDITIONAL_EDGES:
        assert all(f'{source} -- "{router}" --> {t}' in graph for t in targets)
    assert all(name in graph for name in NODE_NAMES)
    layers = layers_source(project_root())
    assert "fact_checker" in layers
    assert "calculation_engine (unlock 6)" in layers
