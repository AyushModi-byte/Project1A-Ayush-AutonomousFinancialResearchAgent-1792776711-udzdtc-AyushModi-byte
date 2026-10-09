"""Shared helpers for the query-analysis tests (P21).

The SEC table is the REAL company-tickers file recorded in P07
(``tests/fixtures/sec_filing_search/registry.json``), so name resolution is tested against ten
thousand real registrants, not a hand-built dictionary. The language model is the only double:
:class:`ScriptedLLM` replies from a queue of raw JSON strings and parses them with the same
``parse_json_payload`` the real adapters use, so a malformed reply fails exactly as it would live.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel

from agent.entity_resolver import TickerTable
from agent.llm.base import ModelResult, parse_json_payload
from agent.query_analyzer import QueryAnalyzer
from agent.query_config import QueryAnalysisConfig, load_query_analysis_config
from ara.config import TaskClass
from ara.errors import LLMError
from ara.models.planning import Request
from ara.usage import TokenUsage
from tools.sec_index import CompanyRef, parse_tickers

_ModelT = TypeVar("_ModelT", bound=BaseModel)
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOW = datetime(2026, 10, 9, 12, 0, tzinfo=UTC)

_STATE: dict[str, Any] = {}


def sec_tickers() -> dict[str, CompanyRef]:
    """Return the recorded real SEC company-tickers table (cached for the test session)."""
    if "tickers" not in _STATE:
        recording = json.loads(
            (FIXTURES / "sec_filing_search" / "registry.json").read_text("utf-8")
        )
        body = next(
            i["response_body"]
            for i in recording["interactions"]
            if i["response_body"].startswith('{"0":')
        )
        _STATE["tickers"] = parse_tickers(json.loads(body))
    tickers: dict[str, CompanyRef] = _STATE["tickers"]
    return tickers


def config() -> QueryAnalysisConfig:
    """Return the production query-analysis config."""
    if "config" not in _STATE:
        _STATE["config"] = load_query_analysis_config()
    cfg: QueryAnalysisConfig = _STATE["config"]
    return cfg


def table() -> TickerTable:
    """Return a :class:`TickerTable` over the real SEC table."""
    if "table" not in _STATE:
        _STATE["table"] = TickerTable(sec_tickers(), config())
    resolved: TickerTable = _STATE["table"]
    return resolved


class FixedClock:
    """A clock frozen at :data:`NOW`."""

    def now(self) -> datetime:
        return NOW

    def monotonic(self) -> float:
        return 0.0


def request(query: str, **overrides: Any) -> Request:
    """Build a :class:`Request` received at :data:`NOW`."""
    return Request(query=query, received_at=NOW, **overrides)


def load_cases() -> list[dict[str, Any]]:
    """Return the query table."""
    raw = yaml.safe_load((FIXTURES / "query_analysis" / "cases.yaml").read_text("utf-8"))
    cases: list[dict[str, Any]] = raw["cases"]
    return cases


def load_llm_outputs() -> dict[str, dict[str, Any]]:
    """Return the scripted structured outputs, keyed by case id."""
    path = FIXTURES / "query_analysis" / "llm_outputs.json"
    outputs: dict[str, dict[str, Any]] = json.loads(path.read_text("utf-8"))["outputs"]
    return outputs


class ScriptedLLM:
    """A structured-output client that replies from a queue.

    Each reply is raw text (parsed like a provider payload) or an exception to raise.
    """

    def __init__(
        self, *replies: str | dict[str, Any] | Exception, tokens: int = 100, task: str = "classify"
    ) -> None:
        self.task = task
        self.replies = list(replies)
        self.prompts: list[str] = []
        self.systems: list[str | None] = []
        self.tokens = tokens

    async def generate_model(
        self,
        task: TaskClass,
        prompt: str,
        schema: type[_ModelT],
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
    ) -> ModelResult[_ModelT]:
        assert task == self.task
        self.prompts.append(prompt)
        self.systems.append(system)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else json.dumps(reply)
        value = parse_json_payload(text, schema, provider="scripted", model="scripted-1")
        return ModelResult(
            value=value,
            provider="scripted",
            model="scripted-1",
            usage=TokenUsage(input_tokens=self.tokens, total_tokens=self.tokens),
            raw_text=text,
        )


def analyzer(llm: ScriptedLLM | None = None, **kwargs: Any) -> QueryAnalyzer:
    """Build an analyzer over the real table with a fixed clock."""
    return QueryAnalyzer(llm=llm, table=table(), config=config(), clock=FixedClock(), **kwargs)


def draft(**fields: Any) -> dict[str, Any]:
    """Return a valid model reply with ``fields`` overriding sensible defaults."""
    base: dict[str, Any] = {
        "query_type": "company_profile",
        "complexity": 1,
        "entities": [],
        "timeframe_text": None,
        "fiscal_convention_hint": None,
        "metrics_of_interest": [],
        "ambiguity_score": 0.1,
        "missing_dimensions": [],
        "requested_sections": [],
    }
    base.update(fields)
    return base


def company(name: str, ticker: str | None = None, hint: str = "unknown") -> dict[str, Any]:
    """Return a proposed company entity."""
    return {"name": name, "kind": "company", "ticker": ticker, "listing_hint": hint}


def tickers_of(result_entities: Any) -> set[str]:
    """Return the tickers among a profile's entities."""
    return {e.ticker for e in result_entities if e.ticker}


__all__ = [
    "NOW",
    "FixedClock",
    "LLMError",
    "ScriptedLLM",
    "analyzer",
    "company",
    "config",
    "draft",
    "load_cases",
    "load_llm_outputs",
    "request",
    "sec_tickers",
    "table",
    "tickers_of",
]
