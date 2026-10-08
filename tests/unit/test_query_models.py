"""The model-facing schema and result types of query analysis (P21)."""

from __future__ import annotations

from typing import Any

import pytest

from agent.llm.base import strict_json_schema
from agent.query_models import AnalysisFlag, FlagCode, ProposedEntity, QueryDraft
from tests.unit.query_support import analyzer, request


def objects(node: Any) -> list[dict[str, Any]]:
    """Return every JSON-Schema object node below ``node``."""
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if node.get("type") == "object" or "properties" in node:
            found.append(node)
        for value in node.values():
            found += objects(value)
    elif isinstance(node, list):
        for item in node:
            found += objects(item)
    return found


def test_the_published_schema_satisfies_the_providers_strict_mode() -> None:
    """Groq rejects a strict schema unless every object closes itself and requires every field."""
    nodes = objects(strict_json_schema(QueryDraft))
    assert len(nodes) >= 2  # the draft and ProposedEntity
    for node in nodes:
        assert node["additionalProperties"] is False
        assert set(node["required"]) == set(node["properties"])


def test_the_draft_rejects_unknown_fields_and_out_of_range_values() -> None:
    base = {"query_type": "risk", "complexity": 2, "ambiguity_score": 0.1}
    assert QueryDraft.model_validate(base).entities == ()
    for bad in (
        base | {"extra": 1},
        base | {"complexity": 0},
        base | {"complexity": 6},
        base | {"ambiguity_score": 1.1},
        base | {"query_type": "buy_recommendation"},
        base | {"requested_sections": ["investment_advice"]},
    ):
        with pytest.raises(ValueError, match="validation error"):
            QueryDraft.model_validate(bad)


def test_a_proposed_entity_defaults_to_an_unknown_listing_and_no_ticker() -> None:
    entity = ProposedEntity.model_validate({"name": "X", "kind": "company"})
    assert entity.ticker is None
    assert entity.listing_hint == "unknown"


async def test_has_flag_reports_only_the_flags_present() -> None:
    result = await analyzer(None).analyze(request("What is happening with the banks?"))
    assert result.has_flag(FlagCode.TYPE_DEFAULTED)
    assert not result.has_flag(FlagCode.LLM_REPAIRED)


def test_a_flag_needs_a_non_empty_detail() -> None:
    with pytest.raises(ValueError, match="detail"):
        AnalysisFlag(code=FlagCode.TYPE_DEFAULTED, detail="")
