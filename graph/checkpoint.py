"""The SQLite checkpointer: crash-safe resume keyed by ``thread_id = session_id`` (P25).

LangGraph writes the whole state to the checkpoint after every superstep. A run that dies - a closed
terminal, a power cut, an unhandled bug - is resumed by invoking the same graph with the same
``thread_id`` and no input: it continues at the first node whose superstep did not complete.

**What a resume does and does not give you.** Completed nodes are not re-run, so completed steps are
neither repeated nor re-billed. A node interrupted mid-way *is* re-run from its start: for the
executor that means the in-flight step repeats, and its tool calls are served from the result cache
(``ara.cache``) rather than the network, so the cost is the model's tokens, not the quota.

**Deserialisation is allow-listed.** The checkpoint is a file on disk; LangGraph's default
deserialiser will rebuild any importable type it finds there. :func:`msgpack_allowlist` names the
state's own types (every Pydantic model and enum the project defines) and nothing else, so a
tampered checkpoint cannot instantiate arbitrary classes (LangGraph's own security note).
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from enum import Enum
from pathlib import Path
from typing import Final

import aiosqlite
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from pydantic import BaseModel

from ara.errors import ConfigError

__all__ = ["checkpoint_config", "msgpack_allowlist", "open_checkpointer"]

#: Packages whose own models and enums may appear in the state.
_OWN_PACKAGES: Final[tuple[str, ...]] = (
    "ara",
    "agent",
    "memory",
    "tools",
    "synthesis",
    "verification",
    "graph",
)

#: Modules imported before scanning, so the allow-list is complete before anything has used them.
_STATE_MODULES: Final[tuple[str, ...]] = (
    "ara.models.enums",
    "ara.models.planning",
    "ara.models.evidence",
    "ara.models.report",
    "ara.models.memory",
    "ara.models.recall",
    "ara.models.runtime",
    "ara.models.synthesis",
    "ara.models.primitives",
    "ara.usage",
    "agent.disambig_models",
    "agent.query_models",
    "agent.plan_models",
    "agent.exec_models",
    "agent.guards",
    "memory.episodic_models",
    "verification.models",
    "tools.report_config",
)


def msgpack_allowlist() -> list[tuple[str, str]]:
    """Return ``(module, class)`` for every project model and enum the state can hold."""
    for name in _STATE_MODULES:
        importlib.import_module(name)
    found: set[tuple[str, str]] = set()
    for module_name, module in list(sys.modules.items()):
        if module is None or module_name.split(".")[0] not in _OWN_PACKAGES:
            continue
        for attr, value in vars(module).items():
            if (
                isinstance(value, type)
                and value.__module__ == module_name
                and (issubclass(value, BaseModel) or issubclass(value, Enum))
                and not attr.startswith("_")
            ):
                found.add((module_name, value.__qualname__))
    return sorted(found)


def checkpoint_config(session_id: str, recursion_limit: int = 400) -> RunnableConfig:
    """Return the LangGraph run config for ``session_id``: the thread id is the session id."""
    if not session_id:
        raise ConfigError("a checkpoint thread needs a non-empty session id")
    return {"configurable": {"thread_id": session_id}, "recursion_limit": recursion_limit}


@asynccontextmanager
async def open_checkpointer(path: Path) -> AsyncIterator[AsyncSqliteSaver]:
    """Open (creating if needed) the SQLite checkpoint at ``path`` with an allow-listed codec."""
    path.parent.mkdir(parents=True, exist_ok=True)
    serde = JsonPlusSerializer(allowed_msgpack_modules=msgpack_allowlist())
    async with aiosqlite.connect(str(path)) as conn:
        saver = AsyncSqliteSaver(conn, serde=serde)
        await saver.setup()
        yield saver
