"""Shared helpers and fixtures for test_context_manager and its parts (split in P57)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ara.models.enums import DocType, EvidenceKind
from ara.models.evidence import Evidence
from ara.models.primitives import Provenance
from memory.context_manager import ContextManager
from memory.context_policy import load_context_policy
from memory.context_tokens import HeuristicCounter

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)
POLICY = load_context_policy()
CHAR = HeuristicCounter(1.0)  # one token per character: arithmetic a test can follow


class FakeClock:
    def now(self) -> datetime:
        return NOW

    def monotonic(self) -> float:
        return 0.0


def prov(tier: int = 3, host: str = "a.example", tool: str = "web_search") -> Provenance:
    return Provenance(
        tool=tool, doc_type=DocType.WEB_PAGE, tier=tier, url=f"https://{host}/p", retrieved_at=NOW
    )


def text_ev(n: int, text: str, *, tier: int = 3, host: str = "a.example") -> Evidence:
    return Evidence(
        evidence_id=f"E{n}",
        kind=EvidenceKind.TEXTUAL,
        text=text,
        as_of=NOW,
        source=prov(tier, host),
        extraction_confidence=0.9,
    )


def manager(query: str = "Analyse Acme", **kw: Any) -> ContextManager:
    kw.setdefault("clock", FakeClock())
    return ContextManager(query, **kw)


def lean(budget: int, counter: Any = CHAR) -> ContextManager:
    """A manager with no tool-schema reservation and, by default, one token per character."""
    policy = POLICY.model_copy(update={"tool_schema_tokens": 0})
    return manager(budget=budget, counter=counter, policy=policy)


def step_text(i: int) -> str:
    return (
        f"Segment {i} revenue was ${i * 3}.5 billion [E{100 + i}]. Margin was {i}.2% "
        f"[E{100 + i}]. Some background that the summary may drop."
    )


def item(key: str, tier: int, source: str, seq: int, *, referenced: bool = False) -> Any:
    from memory.context_digest import DigestItem

    return DigestItem(key, (key,), f"{key} " + "x" * 20, tier, source, seq, referenced)


__all__ = [
    "CHAR",
    "NOW",
    "POLICY",
    "FakeClock",
    "item",
    "lean",
    "manager",
    "prov",
    "step_text",
    "text_ev",
]
