"""Entry point for synthesis (the blueprint names ``tests/test_synthesis.py``; P57).

Checks the synthesis layer as a set: the source tiers carry the corrected order (ERROR_LOG E2), each
stage of the pipeline has a module and a test module, and the conflict protocol is configured.
"""

from __future__ import annotations

import yaml

from ara.config import project_root

ROOT = project_root()
STAGES = {
    "normalization": ("synthesis/normalize/normalizer.py", "test_normalizer.py"),
    "conflict detection": ("synthesis/conflict_values.py", "test_conflict_engine.py"),
    "triangulation": ("synthesis/triangulation.py", "test_triangulation.py"),
    "sentiment-fact alignment": ("synthesis/sentiment_fact.py", "test_sentiment_fact.py"),
    "narrative": ("synthesis/narrative.py", "test_narrative.py"),
    "uncertainty": ("synthesis/confidence.py", "test_confidence.py"),
}


def test_every_synthesis_stage_has_a_module_and_a_test_module() -> None:
    for stage, (module, test_file) in STAGES.items():
        assert (ROOT / module).exists(), stage
        assert (ROOT / "tests" / "unit" / test_file).exists(), stage


def test_the_source_tiers_are_the_corrected_five_in_order() -> None:
    tiers = yaml.safe_load((ROOT / "config" / "source_tiers.yaml").read_text(encoding="utf-8"))[
        "tiers"
    ]
    assert [t["tier"] for t in tiers] == [1, 2, 3, 4, 5]
    assert tiers[0]["id"] == "regulatory_filing"
    weights = [t["weight"] for t in tiers]
    assert weights == sorted(weights, reverse=True)
    assert "crowd" in tiers[4]["rationale"].lower() or "crowd" in tiers[3]["rationale"].lower()


def test_the_conflict_protocol_is_configured_not_hardcoded() -> None:
    for name in ("conflict.yaml", "resolution.yaml", "synthesis.yaml", "source_origins.yaml"):
        assert (ROOT / "config" / name).exists(), name
