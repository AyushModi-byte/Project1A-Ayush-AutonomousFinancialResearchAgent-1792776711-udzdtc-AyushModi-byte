"""The production composition root: build a :class:`~graph.runtime.GraphRuntime` (P25).

Everything the graph needs is constructed here, once, from settings - and nowhere else. The pieces
are the same ones the tests assemble by hand (that is the point of dependency injection); this
module is the only place that decides *which concrete implementations* a real run uses.

**Modes.** :class:`WiringSpec` takes the language models as arguments, so the mode is chosen by the
caller, not discovered here:

* *live* - a router over the configured provider keys serves the analyzer, planner and executor;
* *offline replay* - no model: the analyzer and planner use their deterministic paths and the
  executor is driven by :class:`~agent.rule_reasoner.RuleReasoner`; the caller has already routed
  HTTP to recorded cassettes (``scripts/offline_replay.py``). The mode is stored in the run options
  and printed on the summary, so a replayed run cannot be mistaken for a live one.

**Lifetime.** :func:`open_runtime` is an async context manager: the HTTP client, SQLite stores and
memory handles it opens are closed when the block ends, including on error.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from agent.breaker_config import load_breaker_config
from agent.circuit_breaker import CircuitBreakerRegistry
from agent.core import StepExecutor
from agent.disambig_config import load_defaults, load_disambiguation_config, load_reference_facts
from agent.disambiguation import Disambiguator
from agent.draft_config import load_drafter_config
from agent.drafter import Drafter
from agent.entity_resolver import TickerTable
from agent.error_handler import ErrorHandler
from agent.exec_config import load_executor_config
from agent.exec_recall import RecallScript
from agent.fallback_chains import ChainFallbackHook, ChainWalker
from agent.fault_injection import FaultInjector, load_fault_config
from agent.llm import build_default_clients
from agent.llm.router import LLMRouter
from agent.plan_config import load_planning_config
from agent.planner import Planner
from agent.query_analyzer import QueryAnalyzer, StructuredLLM
from agent.query_config import load_query_analysis_config
from agent.sector_scope import SectorScoper, load_sector_config
from agent.synth_calc import ToolCalculationProvider
from ara.budget import BudgetGovernor, TaskBudget
from ara.cache import SqliteCache
from ara.clock import Clock, SystemClock
from ara.config import Settings, load_budgets_config, load_ttl_config
from ara.errors import ConfigError
from ara.fallbacks import load_fallbacks
from ara.http import build_async_client, default_user_agent
from ara.ids import IdFactory
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from ara.resilience import RetryPolicy
from ara.retry import ExponentialBackoffRetry
from ara.tracing import JsonlSpanExporter, Tracer
from graph.config import load_graph_config
from graph.gap_config import load_gap_config
from graph.gap_signals import table_resolver
from graph.runtime import GraphRuntime, RunOptions
from graph.sic import sic_lookup
from graph.wiring_evidence import (
    build_collector,
    build_composer,
    build_conflict_engine,
    build_settler,
)
from graph.wiring_memory import MemoryServices, open_memory
from graph.wiring_tools import ToolServices, build_registry
from graph.wiring_verify import build_verifier
from memory.context_manager import ContextManager
from memory.recall_policy import load_recall_policy
from tools.calculation_engine import CalculationEngineTool
from tools.executor import ToolExecutor, ToolRunner
from tools.sec_client import EdgarClient

__all__ = ["WiringSpec", "build_router", "open_runtime"]

#: The report type used for the provisional budget before the query type is known; the analyzer
#: node replaces it with the depth-scaled one (``graph.nodes_front``).
_PROVISIONAL_REPORT_TYPE = "single_company_full"


@dataclass(frozen=True, slots=True)
class WiringSpec:
    """What :func:`open_runtime` needs to know about this run."""

    settings: Settings
    options: RunOptions
    query: str
    session_id: str
    trace_id: str
    output_dir: Path
    data_dir: Path
    chroma_dir: Path
    reasoner: StructuredLLM
    """The executor's model (a router, or the rules-only driver)."""
    llm: StructuredLLM | None = None
    """The analyzer's and planner's model; ``None`` selects their deterministic paths."""
    router: object | None = None
    """The raw router handed to tools that use a model (news summaries, peer suggestions)."""
    use_memory: bool = True
    http: httpx.AsyncClient | None = None
    clock: Clock = field(default_factory=SystemClock)


def build_router(
    settings: Settings, http: httpx.AsyncClient, *, retry: RetryPolicy | None = None
) -> LLMRouter:
    """Build the live LLM router over every configured provider.

    Every adapter retries transient failures with the same exponential-backoff policy the tool
    executor uses (P33, ERR-001); ``retry`` replaces it, which is how a test injects a fake sleeper.

    Raises:
        ara.errors.ConfigError: No provider key is configured, so no task could run.
    """
    policy = retry if retry is not None else ExponentialBackoffRetry()
    return LLMRouter.from_settings(
        settings, clients=build_default_clients(settings, http_client=http, retry_policy=policy)
    )


@asynccontextmanager
async def open_runtime(spec: WiringSpec) -> AsyncIterator[GraphRuntime]:
    """Open every service for one run and yield the runtime; close them on exit."""
    settings, options, clock = spec.settings, spec.options, spec.clock
    async with AsyncExitStack() as stack:
        budgets_cfg = load_budgets_config(settings.config_dir)
        ttl = load_ttl_config(settings.config_dir)
        ids = IdFactory()

        http = spec.http
        if http is None:
            http = build_async_client(settings=settings, user_agent=default_user_agent(settings))
            await stack.enter_async_context(http)

        spec.data_dir.mkdir(parents=True, exist_ok=True)
        quota = QuotaStore(spec.data_dir / "quota.sqlite", clock=clock)
        stack.callback(quota.close)
        cache = SqliteCache(spec.data_dir / "cache.sqlite", ttl_config=ttl, clock=clock)
        stack.callback(cache.close)
        limiter = ProviderRateLimiter(budgets_cfg, clock=clock)
        governor = BudgetGovernor(budgets=budgets_cfg, store=quota, clock=clock)
        edgar = EdgarClient(settings, http=http, limiter=limiter, cache=cache, clock=clock)

        memory = MemoryServices()
        if spec.use_memory:
            memory = await open_memory(
                settings,
                data_dir=spec.data_dir,
                chroma_dir=spec.chroma_dir,
                session_id=spec.session_id,
                clock=clock,
            )
            stack.callback(memory.close)
        else:
            memory.unavailable = "memory was disabled for this run (--no-memory)"

        registry = build_registry(
            ToolServices(
                settings=settings,
                limiter=limiter,
                governor=governor,
                cache=cache,
                clock=clock,
                http=http,
                edgar=edgar,
                ids=ids,
                assets_dir=spec.output_dir / "assets",
                router=spec.router,
                semantic=memory.semantic,
                session_id=spec.session_id,
                challenges_completed=options.challenges_completed,
            )
        )

        analysis_cfg = load_query_analysis_config(settings.config_dir)
        planning_cfg = load_planning_config(settings.config_dir)
        budget = TaskBudget.for_report(
            _PROVISIONAL_REPORT_TYPE, options.urgency.value, config=budgets_cfg, clock=clock
        )
        exporter = JsonlSpanExporter(spec.output_dir / "traces")
        stack.callback(exporter.close)
        tracer = Tracer(trace_id=spec.trace_id, exporter=exporter, clock=clock, ids=ids)

        breaker = CircuitBreakerRegistry(
            load_breaker_config(settings.config_dir),
            clock=clock,
            tracer=tracer,
            store_path=spec.data_dir / f"breaker_{spec.session_id}.json",
        )
        # The injector is a gate inside the executor's attempt, not a wrapper around it: an injected
        # fault is then retried with backoff, counted by the breaker and walked down the fallback
        # chain exactly like a provider's (ADR-136). A cache hit never reaches it, as in production.
        injector: FaultInjector | None = None
        if options.fault_profile != "off":
            faults = load_fault_config(options.fault_profile)
            if options.seed is not None:
                faults = faults.model_copy(update={"seed": options.seed})
            injector = FaultInjector(config=faults, tracer=tracer, clock=clock)
        runner: ToolRunner = ToolExecutor(
            registry,
            breaker=breaker,
            cache=cache,
            governor=governor,
            limiter=limiter,
            tracer=tracer,
            task_budget=budget,
            retry=ExponentialBackoffRetry(clock=clock, tracer=tracer),
            clock=clock,
            faults=injector,
        )
        # Outermost: the walker sees every failure, injected or real, once retries are spent.
        fallbacks = load_fallbacks(settings.config_dir / "fallbacks.yaml")
        runner = ChainWalker(runner, registry, config=fallbacks, tracer=tracer, clock=clock)

        context = ContextManager(spec.query, clock=clock, ids=ids, session_id=spec.session_id)
        if memory.long_term is not None:
            context.add_write_back("semantic", memory.long_term.write_back)

        tickers = await edgar.tickers()
        table = TickerTable(tickers, analysis_cfg)
        sector_scoper = SectorScoper(
            load_sector_config(settings.config_dir), table, sic_lookup(edgar)
        )
        collector = build_collector(
            tickers,
            config_dir=settings.config_dir,
            ids=ids,
            memory=memory.long_term,
            llm=spec.llm,
        )
        conflict_engine = build_conflict_engine(settings.config_dir, llm=spec.llm)
        settler = build_settler(settings.config_dir)
        composer = build_composer(
            settings.config_dir,
            llm=spec.llm,
            calculator=ToolCalculationProvider(CalculationEngineTool(clock=clock, ids=ids)),
        )
        recall = load_recall_policy(settings.config_dir, ttl)
        executor = StepExecutor(
            llm=spec.reasoner,
            runner=runner,
            registry=registry,
            config=load_executor_config(settings.config_dir),
            budget=budget,
            memory=memory.long_term,
            context=context,
            sink=collector,
            tracer=tracer,
            clock=clock,
            ids=ids,
            errors=ErrorHandler(ids, clock, fallback=ChainFallbackHook(fallbacks)),
            recall=RecallScript(recall.brief.topics, recall.brief.top_k_per_topic)
            if recall.brief.topics
            else None,
        )
        yield GraphRuntime(
            breaker=breaker,
            analyzer=QueryAnalyzer(
                llm=spec.llm, table=table, config=analysis_cfg, clock=clock, budget=budget
            ),
            disambiguator=Disambiguator(
                config=load_disambiguation_config(settings.config_dir),
                defaults=load_defaults(settings.config_dir),
                facts=load_reference_facts(settings.config_dir),
                table=table,
                clock=clock,
            ),
            planner=Planner(
                llm=spec.llm,
                config=planning_cfg,
                recall_policy=recall.substitution,
                clock=clock,
                budget=budget,
            ),
            executor=executor,
            registry=registry,
            context=context,
            budget=budget,
            tracer=tracer,
            analysis_config=analysis_cfg,
            budgets_config=budgets_cfg,
            planning_config=planning_cfg,
            graph_config=load_graph_config(settings.config_dir),
            gap_config=load_gap_config(settings.config_dir),
            reflection_llm=spec.llm,
            name_resolver=table_resolver(table),
            sector_scoper=sector_scoper,
            options=options,
            memory=memory.long_term,
            episodic=memory.episodic,
            clock=clock,
            ids=ids,
            memory_unavailable=memory.unavailable,
            collector=collector,
            verifier=build_verifier(
                settings.config_dir,
                calculator=CalculationEngineTool(clock=clock, ids=IdFactory()),
                router=spec.router,
                table=table,
            ),
            conflict_engine=conflict_engine,
            settler=settler,
            composer=composer,
            drafter=Drafter(load_drafter_config(settings.config_dir)),
            trace_ref=str(exporter.path_for(spec.trace_id)),
        )


def require_live_model(settings: Settings) -> None:
    """Raise a clear error when a live run has no model key (rather than failing mid-run)."""
    if not settings.configured_llm_providers():
        raise ConfigError(
            "A live run needs at least one LLM provider key (GOOGLE_API_KEY or GROQ_API_KEY). "
            "Set one in .env, or use --offline-replay to run the rules-only skeleton on "
            "recorded data.",
            context={"configured": "none"},
        )
