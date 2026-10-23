"""The production composition root, opened over recorded data (P25)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr

from agent.circuit_breaker import CircuitBreakerRegistry
from agent.fallback_chains import ChainWalker
from agent.fault_injection import FaultInjector
from agent.rule_reasoner import RuleReasoner
from ara.clock import SystemClock
from ara.config import Settings
from ara.errors import ConfigError
from graph.runtime import OFFLINE_REPLAY, GraphRuntime, RunOptions
from graph.wiring import WiringSpec, build_router, open_runtime, require_live_model
from graph.wiring_memory import MemoryServices, open_memory
from graph.wiring_tools import absent_tools
from scripts.offline_replay import offline_settings, replay_all
from tests.unit.memory_support import HashEmbedder

#: The tools wired from settings alone. ``fact_checker`` is deliberately not (TD-138); the two
#: vector-database tools need an open semantic memory.
WIRED = {
    "sec_filing_search",
    "web_search",
    "earnings_transcript",
    "financial_data_api",
    "news_sentiment",
    "company_profile",
    "peer_comparison",
    "calculation_engine",
    "report_generator",
}


def spec(tmp_path: Path, **overrides: object) -> WiringSpec:
    values: dict[str, object] = {
        "settings": offline_settings(),
        "options": RunOptions(interactive=False, mode=OFFLINE_REPLAY),
        "query": "Create a comprehensive profile of Microsoft Corporation.",
        "session_id": "ses_wiringtest1",
        "trace_id": "tr_wiringtest1",
        "output_dir": tmp_path,
        "data_dir": tmp_path / "data",
        "chroma_dir": tmp_path / "data" / "chroma",
        "reasoner": RuleReasoner(),
        "use_memory": False,
    }
    values.update(overrides)
    return WiringSpec(**values)  # type: ignore[arg-type]


async def test_the_runtime_registers_every_tool_that_can_be_built_and_names_the_rest(
    tmp_path: Path,
) -> None:
    with replay_all():
        async with open_runtime(spec(tmp_path)) as rt:
            registered = set(rt.registry)
            absent = set(absent_tools(rt.registry))
    assert registered == WIRED
    assert absent == {"fact_checker", "vector_db_search", "vector_db_store"}


async def test_the_runtime_is_a_complete_graph_runtime_with_memory_off_and_says_why(
    tmp_path: Path,
) -> None:
    with replay_all():
        async with open_runtime(spec(tmp_path)) as rt:
            assert isinstance(rt, GraphRuntime)
            assert rt.memory is None
            assert rt.episodic is None
            assert rt.memory_unavailable is not None
            assert "--no-memory" in rt.memory_unavailable
            assert rt.options.mode == OFFLINE_REPLAY
            assert rt.trace_ref is not None
            assert rt.trace_ref.endswith("tr_wiringtest1.jsonl")
            assert rt.budget.budgets.max_logical_calls >= 1  # provisional, re-derived by analysis
            assert rt.registry.available("company_profile")


async def test_the_ticker_table_comes_from_the_registry_so_a_real_company_resolves(
    tmp_path: Path,
) -> None:
    from tests.unit.query_support import request

    with replay_all():
        async with open_runtime(spec(tmp_path)) as rt:
            result = await rt.analyzer.analyze(request("Describe Microsoft Corporation."))
    assert [e.ticker for e in result.profile.entities] == ["MSFT"]


async def test_stores_are_created_under_the_data_directory(tmp_path: Path) -> None:
    with replay_all():
        async with open_runtime(spec(tmp_path)):
            pass
    assert (tmp_path / "data" / "quota.sqlite").exists()
    assert (tmp_path / "data" / "cache.sqlite").exists()
    assert (tmp_path / "traces").exists()


async def test_a_fault_profile_gates_each_attempt_inside_the_executor_and_off_does_not(
    tmp_path: Path,
) -> None:
    with replay_all():
        async with open_runtime(spec(tmp_path)) as plain:
            inner = plain.executor._runner
            assert isinstance(inner, ChainWalker)
            assert inner._inner._faults is None  # type: ignore[attr-defined]
        faulty = RunOptions(interactive=False, mode=OFFLINE_REPLAY, fault_profile="challenge_8")
        async with open_runtime(spec(tmp_path / "f", options=faulty)) as rt:
            walker = rt.executor._runner
            assert isinstance(walker, ChainWalker)  # outermost: the chain walks what retry gave up
            gate = walker._inner._faults  # type: ignore[attr-defined]
            assert isinstance(gate, FaultInjector)  # inside the attempt: retry and breaker see it
            assert gate.active


async def test_the_runtime_and_the_tool_executor_share_one_breaker(tmp_path: Path) -> None:
    with replay_all():
        async with open_runtime(spec(tmp_path)) as rt:
            assert isinstance(rt.breaker, CircuitBreakerRegistry)
            walker = rt.executor._runner
            assert isinstance(walker, ChainWalker)
            assert walker._inner.breaker is rt.breaker  # type: ignore[attr-defined]


async def test_an_unknown_fault_profile_is_refused_before_the_run(tmp_path: Path) -> None:
    bad = RunOptions(interactive=False, mode=OFFLINE_REPLAY, fault_profile="chaos")
    with replay_all(), pytest.raises(ConfigError, match="chaos"):
        async with open_runtime(spec(tmp_path, options=bad)):
            pass


# ---------------------------------------------------------------------------- memory
async def test_memory_opens_over_an_injected_embedder(tmp_path: Path) -> None:
    services = await open_memory(
        offline_settings(),
        data_dir=tmp_path,
        chroma_dir=tmp_path / "chroma",
        session_id="ses_wiringtest1",
        clock=SystemClock(),
        embedder=HashEmbedder(),
    )
    try:
        assert services.unavailable is None
        assert services.semantic is not None
        assert services.long_term is not None
        assert services.episodic is not None
    finally:
        services.close()


@pytest.mark.slow  # 3-5 minutes when a pytest-xdist worker retries the blocked hub lookup (P57)
async def test_memory_that_cannot_open_is_reported_not_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    # huggingface_hub reads the variable when first imported; in a worker that already imported it
    # (pytest-xdist) the env change alone left a blocked network call retrying for minutes (P57).
    monkeypatch.setattr("huggingface_hub.constants.HF_HUB_OFFLINE", True, raising=False)
    settings = offline_settings()
    settings = settings.model_copy(update={"embedding_model": "no-such-org/no-such-model-xyz"})
    services = await open_memory(
        settings,
        data_dir=tmp_path,
        chroma_dir=tmp_path / "chroma",
        session_id="ses_wiringtest1",
        clock=SystemClock(),
    )
    try:
        assert services.semantic is None
        assert services.long_term is None
        assert services.unavailable is not None
        assert services.episodic is not None  # the episodic store needs no embedder
    finally:
        services.close()


def test_closing_memory_with_nothing_open_is_harmless() -> None:
    MemoryServices().close()


# ---------------------------------------------------------------------------- live prerequisites
def test_a_live_run_without_a_model_key_is_refused_up_front() -> None:
    with pytest.raises(ConfigError, match="LLM provider key"):
        require_live_model(offline_settings())


def test_a_live_run_with_a_key_passes_the_precheck() -> None:
    keyed = Settings(google_api_key=SecretStr("k"), sec_contact_email="a@example.invalid")
    require_live_model(keyed)


async def test_building_a_router_with_no_configured_provider_is_a_configuration_error() -> None:
    import httpx

    async with httpx.AsyncClient() as http:
        with pytest.raises(ConfigError, match="No usable LLM client"):
            build_router(offline_settings(), http)
