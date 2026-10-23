"""Entry point for the memory system (the blueprint names ``tests/test_memory.py``; P57).

Checks the three layers as a set: short-term context, semantic (vector) memory and episodic memory
each exist and have tests, and a recalled record carries the provenance Challenge 7 needs.
"""

from __future__ import annotations

import importlib

import pytest

from ara.config import project_root
from ara.models.memory import MemoryHit

ROOT = project_root()
LAYERS = {
    "short-term": ("memory.context_manager", "test_context_manager.py"),
    "semantic": ("memory.semantic", "test_semantic_memory.py"),
    "episodic": ("memory.episodic", "test_episodic_memory.py"),
}


@pytest.mark.parametrize("layer", sorted(LAYERS))
def test_each_layer_is_importable_and_has_its_own_test_module(layer: str) -> None:
    module, test_file = LAYERS[layer]
    assert importlib.import_module(module)
    assert (ROOT / "tests" / "unit" / test_file).exists()


def test_a_recalled_record_keeps_the_original_source_for_citation() -> None:
    fields = set(MemoryHit.model_fields)
    assert {"source_url", "accession", "source_type", "researcher_session", "verified"} <= fields
    assert {"record_id", "rerank_score", "tier", "age_days", "stale", "satisfied_step"} <= fields


def test_the_memory_configuration_files_exist() -> None:
    for name in ("memory.yaml", "recall.yaml", "episodic.yaml", "context.yaml"):
        assert (ROOT / "config" / name).exists(), name
