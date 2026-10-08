"""Shared helpers for the disambiguation tests (P22)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import yaml

from agent.disambig_config import (
    DefaultsConfig,
    DisambiguationConfig,
    load_defaults,
    load_disambiguation_config,
    load_reference_facts,
)
from agent.disambiguation import Disambiguator
from agent.query_models import AnalysisResult
from ara.config import project_root
from ara.models.planning import Request
from tests.unit.query_support import (
    FixedClock,
    ScriptedLLM,
    analyzer,
    company,
    draft,
    request,
    table,
)

BANKS = "What's happening with the banks?"
MARKETS = "What's happening in the markets?"
AMAZON = "Analyze Amazon"


def raw_yaml(name: str) -> dict[str, Any]:
    """Return a config file as a mutable dict."""
    loaded = yaml.safe_load((project_root() / "config" / name).read_text("utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def config_with(mutate: Callable[[dict[str, Any]], object]) -> DisambiguationConfig:
    """Return ``disambiguation.yaml`` after ``mutate`` edits it."""
    raw = raw_yaml("disambiguation.yaml")
    mutate(raw)
    return DisambiguationConfig.model_validate(raw)


def defaults_with(mutate: Callable[[dict[str, Any]], object]) -> DefaultsConfig:
    """Return ``disambiguation_defaults.yaml`` after ``mutate`` edits it."""
    raw = raw_yaml("disambiguation_defaults.yaml")
    mutate(raw)
    return DefaultsConfig.model_validate(raw)


def disambiguator(
    config: DisambiguationConfig | None = None, defaults: DefaultsConfig | None = None
) -> Disambiguator:
    """Build a disambiguator over the shipped policy (or the given variants)."""
    return Disambiguator(
        config=config or load_disambiguation_config(),
        defaults=defaults or load_defaults(),
        facts=load_reference_facts(),
        table=table(),
        clock=FixedClock(),
    )


async def analysed(
    query: str, llm: ScriptedLLM | None = None, **overrides: Any
) -> tuple[Request, AnalysisResult]:
    """Return a request and its analysis (rule path unless a scripted model is given)."""
    req = request(query, **overrides)
    return req, await analyzer(llm).analyze(req)


def with_ambiguity(analysis: AnalysisResult, value: float) -> AnalysisResult:
    """Return the analysis with its profile's ambiguity replaced (for threshold-boundary tests)."""
    profile = analysis.profile.model_copy(update={"ambiguity": value})
    return analysis.model_copy(update={"profile": profile})


__all__ = [
    "AMAZON",
    "BANKS",
    "MARKETS",
    "analysed",
    "company",
    "config_with",
    "defaults_with",
    "disambiguator",
    "draft",
    "raw_yaml",
    "with_ambiguity",
]
