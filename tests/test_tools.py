"""Entry point for the tool layer (the blueprint names ``tests/test_tools.py``; P57).

The detailed tool tests live beside the code they test (``tests/unit``, ``component``,
``integration``). This module checks the tool layer as a whole: the registry holds the twelve tools
the project requires, each has its own tests, each has a fallback plan or a stated reason for none,
and the provider schema adapters are reachable under the blueprint's path.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from ara.config import project_root
from tools import schemas
from tools.manifest import load_manifest

ROOT = project_root()
TESTS = [p for p in (ROOT / "tests").rglob("test_*.py") if p.name != Path(__file__).name]
LOCAL_TOOLS = {
    "calculation_engine"
}  # deterministic and local: there is no source to fall back from


def test_the_registry_manifest_holds_the_twelve_required_tools() -> None:
    scoring = yaml.safe_load((ROOT / "evaluation" / "scoring.yaml").read_text(encoding="utf-8"))
    assert sorted(load_manifest().tools) == sorted(scoring["tools"])
    assert len(load_manifest().tools) == 12


def test_every_tool_has_tests_that_name_it() -> None:
    texts = [p.read_text(encoding="utf-8") for p in TESTS]
    for name in load_manifest().tools:
        assert sum(name in t for t in texts) >= 3, name


def test_every_tool_that_reads_a_source_has_at_least_two_fallback_steps() -> None:
    plan = yaml.safe_load((ROOT / "config" / "fallbacks.yaml").read_text(encoding="utf-8"))
    for name in load_manifest().tools:
        steps = [
            s
            for s in plan["tool_chains"].get(name, {}).get("steps", [])
            if s["kind"] != "unimplemented"
        ]
        assert len(steps) >= 2 or name in LOCAL_TOOLS, name


def test_the_schema_adapters_are_reachable_under_the_blueprints_path() -> None:
    assert {"OPENAI_CHAT_FORMAT", "ANTHROPIC_FORMAT", "publish"} <= set(schemas.__all__)
    assert schemas.publish.__module__ == "tools.adapters"
