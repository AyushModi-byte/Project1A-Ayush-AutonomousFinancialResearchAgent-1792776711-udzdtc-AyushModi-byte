"""Run one research request end to end and write its artefacts (P25).

The logic behind ``ara research`` and ``ara resume``, kept free of the command-line library so tests
call it directly. It chooses the mode (live or offline replay), assembles the runtime, drives the
graph (answering the one clarification if asked), and writes these files into the output directory:

* ``run_summary.md`` - what was asked, planned, run and not done (:mod:`graph.summary`);
* ``report.md`` - the final, verified, cited report (P37), written by the reporter node;
* ``state.json`` - the full final state, for audit;
* ``trace.jsonl`` - one span per line (Blueprint §12): a copy of ``traces/<trace_id>.jsonl``, which
  is written as the run proceeds.

A SQLite checkpoint (``checkpoints.sqlite``) is kept beside them so an interrupted run can be
resumed.
"""

from __future__ import annotations

import importlib
import shutil
import sys
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, AsyncExitStack, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import ModuleType
from typing import Any

from agent.rule_reasoner import RuleReasoner
from ara.config import Settings, get_settings, project_root
from ara.errors import ConfigError
from ara.http import build_async_client, default_user_agent
from ara.ids import IdFactory
from ara.logging import configure_logging, routed_to
from graph.build import build_graph
from graph.checkpoint import checkpoint_config, open_checkpointer
from graph.config import load_graph_config
from graph.driver import Answerer, UpdateListener, run_to_completion
from graph.runtime import LIVE, OFFLINE_REPLAY, RunOptions
from graph.state import GraphState
from graph.summary import render_summary, state_to_json
from graph.wiring import WiringSpec, build_router, open_runtime, require_live_model
from graph.wiring_tools import absent_tools

__all__ = ["RunResult", "default_output_dir", "resume_research", "run_research"]


@dataclass(slots=True)
class RunResult:
    """What a finished (or resumed) run produced."""

    state: GraphState
    output_dir: Path
    summary_path: Path
    state_path: Path
    trace_path: str | None
    session_id: str
    replay_misses: list[str] = field(default_factory=list)


def _offline() -> ModuleType:
    """Import the offline-replay module, which needs the repository checkout.

    Replay reads ``tests/fixtures`` through ``tests.cassettes``, neither of which is part of the
    installed package; from a source checkout the repository root is added to the import path.

    Raises:
        ara.errors.ConfigError: Not running from a checkout, so there are no recordings to replay.
    """
    try:
        return importlib.import_module("scripts.offline_replay")
    except ModuleNotFoundError:
        root = str(project_root())
        if root not in sys.path:
            sys.path.insert(0, root)
        try:
            return importlib.import_module("scripts.offline_replay")
        except ModuleNotFoundError as exc:
            raise ConfigError(
                "--offline-replay replays the recordings in tests/fixtures, which exist only in a "
                "source checkout of the repository.",
                context={"missing": exc.name or ""},
            ) from exc


def _replay(mode: str) -> AbstractContextManager[Any]:
    """Intercept HTTP with the recordings in offline mode; do nothing in live mode."""
    return _offline().replay_run() if mode == OFFLINE_REPLAY else nullcontext(None)


@contextmanager
def _file_logging(settings: Settings, out: Path) -> Iterator[None]:
    """Send this run's structured logs to ``<out>/run.log``; the terminal shows progress only.

    The JSON log (with trace and span ids, secrets redacted by the central filter) is the record of
    what happened, kept beside the trace. The destination is routed per task, so runs that overlap
    each keep their own log.
    """
    configure_logging(settings)
    with (out / "run.log").open("a", encoding="utf-8") as stream, routed_to(stream):
        yield


def default_output_dir(settings: Settings, session_id: str) -> Path:
    """Return ``<results_dir>/runs/<session_id>``, resolved against the repository root."""
    base = settings.results_dir
    return (base if base.is_absolute() else project_root() / base) / "runs" / session_id


def _resolve(path: Path) -> Path:
    return path if path.is_absolute() else project_root() / path


async def _execute(
    *,
    settings: Settings,
    options: RunOptions,
    query: str,
    session_id: str,
    trace_id: str,
    output_dir: Path,
    resume: bool,
    use_memory: bool,
    answer: Answerer | None,
    on_update: UpdateListener | None,
) -> tuple[GraphState, str | None, tuple[str, ...]]:
    """Open the runtime and checkpoint, drive the graph, and return its final state."""
    live = options.mode == LIVE
    options = replace(options, output_dir=output_dir)
    async with AsyncExitStack() as stack:
        http = None
        router = None
        if live:
            require_live_model(settings)
            http = build_async_client(settings=settings, user_agent=default_user_agent(settings))
            await stack.enter_async_context(http)
            router = build_router(settings, http)
        data_dir = _resolve(settings.data_dir) if live else output_dir / "data"
        chroma_dir = _resolve(settings.chroma_dir) if live else data_dir / "chroma"
        spec = WiringSpec(
            settings=settings,
            options=options,
            query=query,
            session_id=session_id,
            trace_id=trace_id,
            output_dir=output_dir,
            data_dir=data_dir,
            chroma_dir=chroma_dir,
            reasoner=router if router is not None else RuleReasoner(),
            llm=router,
            router=router,
            use_memory=use_memory,
            http=http,
        )
        rt = await stack.enter_async_context(open_runtime(spec))
        cfg = load_graph_config(settings.config_dir)
        saver = await stack.enter_async_context(
            open_checkpointer(output_dir / cfg.checkpoint.filename)
        )
        graph = build_graph(rt, saver)
        first = (
            None if resume else {"session_id": session_id, "trace_id": trace_id, "query_raw": query}
        )
        config = checkpoint_config(session_id, cfg.routing.recursion_limit)
        state = await run_to_completion(graph, first, config, answer=answer, on_update=on_update)
        return state, rt.trace_ref, absent_tools(rt.registry)


async def run_research(
    query: str,
    *,
    options: RunOptions,
    output_dir: Path | None = None,
    settings: Settings | None = None,
    use_memory: bool = True,
    answer: Answerer | None = None,
    on_update: UpdateListener | None = None,
    ids: IdFactory | None = None,
) -> RunResult:
    """Run ``query`` and write the artefacts.

    Args:
        query: The research request, as typed.
        options: Urgency, format, interactivity, mode and fault profile.
        output_dir: Where artefacts go; defaults to ``results/runs/<session_id>``.
        settings: Overrides the loaded settings (offline replay supplies placeholder credentials).
        use_memory: False disables semantic and episodic memory for this run.
        answer: Asks the user the one clarifying question; ``None`` when non-interactive.
        on_update: Receives each node's name and delta for progress display.
        ids: Id source (tests inject a deterministic one).

    Raises:
        ara.errors.ConfigError: Live mode with no model key, or an unreadable config.
        ara.errors.InvalidRequestError: An empty or oversized query, or an unanswerable pause.
    """
    factory = ids or IdFactory()
    session_id, trace_id = factory.session_id(), factory.trace_id()
    if options.mode == OFFLINE_REPLAY:
        use = _offline().offline_settings(settings.config_dir if settings else None)
    elif options.mode == LIVE:
        use = settings or get_settings()
    else:
        raise ConfigError(f"run mode {options.mode!r} is not runnable from the CLI")
    out = output_dir or default_output_dir(use, session_id)
    out.mkdir(parents=True, exist_ok=True)
    with _file_logging(use, out), _replay(options.mode) as pool:
        state, trace_ref, absent = await _execute(
            settings=use,
            options=options,
            query=query,
            session_id=session_id,
            trace_id=trace_id,
            output_dir=out,
            resume=False,
            use_memory=use_memory,
            answer=answer,
            on_update=on_update,
        )
    return _finish(state, out, session_id, trace_ref, absent, pool.misses if pool else [], use)


async def resume_research(
    session_id: str,
    *,
    output_dir: Path,
    mode: str,
    settings: Settings | None = None,
    use_memory: bool = True,
    answer: Answerer | None = None,
    on_update: UpdateListener | None = None,
) -> RunResult:
    """Resume the run ``session_id`` from the checkpoint in ``output_dir``.

    The query and options are read back from the checkpoint, so the caller only names the session
    and the mode (a resumed offline run must replay again; the recordings are consumed per process).

    Raises:
        ara.errors.ConfigError: There is no checkpoint for ``session_id`` in ``output_dir``.
    """
    use = _offline().offline_settings() if mode == OFFLINE_REPLAY else (settings or get_settings())
    cfg = load_graph_config(use.config_dir)
    path = output_dir / cfg.checkpoint.filename
    if not path.exists():
        raise ConfigError(
            f"No checkpoint at {path}; resume needs the output directory of the original run.",
            context={"session_id": session_id},
        )
    async with open_checkpointer(path) as saver:
        found = await saver.aget_tuple(checkpoint_config(session_id))
    if found is None:
        raise ConfigError(
            f"The checkpoint at {path} has no run {session_id!r}.",
            context={"session_id": session_id},
        )
    values: Mapping[str, Any] = found.checkpoint["channel_values"]
    request = values["request"]
    options = RunOptions(
        urgency=request.urgency,
        output_format=request.output_format,
        stakeholder=request.stakeholder,
        interactive=request.interactive,
        mode=mode,
    )
    with _file_logging(use, output_dir), _replay(mode) as pool:
        state, trace_ref, absent = await _execute(
            settings=use,
            options=options,
            query=values["query_raw"],
            session_id=session_id,
            trace_id=values["trace_id"],
            output_dir=output_dir,
            resume=True,
            use_memory=use_memory,
            answer=answer,
            on_update=on_update,
        )
    return _finish(
        state, output_dir, session_id, trace_ref, absent, pool.misses if pool else [], use
    )


def _finish(
    state: GraphState,
    out: Path,
    session_id: str,
    trace_ref: str | None,
    absent: tuple[str, ...],
    misses: list[str],
    settings: Settings,
) -> RunResult:
    cfg = load_graph_config(settings.config_dir)
    summary = render_summary(state, absent_tools=absent)
    if misses:
        unique = list(dict.fromkeys(misses))
        summary += (
            "\n## Requests with no recording (offline replay)\n\n"
            + "\n".join(f"- {m}" for m in unique)
            + "\n"
        )
    summary_path = out / cfg.output.summary_filename
    state_path = out / cfg.output.state_filename
    summary_path.write_text(summary, encoding="utf-8")
    state_path.write_text(state_to_json(state), encoding="utf-8")
    if trace_ref is not None and Path(trace_ref).exists():
        shutil.copyfile(trace_ref, out / cfg.output.trace_filename)
    return RunResult(state, out, summary_path, state_path, trace_ref, session_id, misses)
