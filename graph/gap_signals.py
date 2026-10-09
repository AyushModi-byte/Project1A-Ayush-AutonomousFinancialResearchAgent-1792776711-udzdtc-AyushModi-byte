"""Change signals found in what the tools returned (P26; PRD §57).

Three things in a result can mean the plan was drawn up on a wrong picture of the company:

* a **restatement** - a figure the filings disagree about (``restated`` on a T04 data point) or
  prose that says prior figures were revised;
* a **segment change** - prose saying the reportable segments were realigned, so a segment the
  plan names may not exist as such any more;
* a **new entity** - an acquisition, merger or spin-off naming a company the run is not covering.

These are *cues*, not findings: a hit asks the planner to look again, it asserts nothing. They are
read from real tool results only, the phrases come from ``config/gap.yaml``, and a discovered
company counts only if the SEC ticker table resolves its name (a name that does not resolve is
dropped rather than guessed, PRD §14).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any, Literal

from pydantic import Field

from agent.entity_resolver import TickerTable
from agent.text_norm import CURLY_APOSTROPHE
from ara.models.base import AraModel
from ara.models.enums import EntityKind
from ara.models.evidence import ToolCallRecord
from ara.models.primitives import EntityRef
from graph.gap_config import SignalConfig

__all__ = ["ChangeSignal", "NameResolver", "detect_signals", "table_resolver"]

NameResolver = Callable[[str], EntityRef | None]
SignalKind = Literal["restatement", "segment_change", "new_entity"]

_TRAILING = re.compile(rf"[\s.,;:'\"(){CURLY_APOSTROPHE}]+$")
_POSSESSIVE = re.compile(rf"(?:'s|{CURLY_APOSTROPHE}s)$")
_STRICT = ("exact", "alias")


class ChangeSignal(AraModel):
    """One cue found in one tool call's result."""

    kind: SignalKind
    call_id: str
    tool: str
    step_id: str | None = None
    cue: str = Field(max_length=200)
    """The phrase or flag that fired (for a new entity, the phrase before the name)."""
    entity: EntityRef | None = None

    @property
    def key(self) -> str:
        """A stable id, so a signal that was acted on is not acted on again after a resume."""
        who = self.entity.ticker if self.entity else self.cue.lower()
        return f"{self.kind}:{self.call_id}:{who}"


def table_resolver(table: TickerTable) -> NameResolver:
    """Return a resolver that accepts only an exact or aliased match in the SEC table."""

    def resolve(name: str) -> EntityRef | None:
        match = table.match_name(name)
        if match.registrant is None or match.resolution not in _STRICT:
            return None
        reg = match.registrant
        return EntityRef(
            name=reg.name,
            kind=EntityKind.COMPANY,
            ticker=reg.primary_ticker,
            cik=reg.cik,
            confidence=0.9,
        )

    return resolve


def _strings(value: Any, budget: list[int]) -> Iterator[str]:
    """Yield the text in a payload, at most ``budget[0]`` characters in all."""
    if budget[0] <= 0:
        return
    if isinstance(value, str):
        chunk = value[: budget[0]]
        budget[0] -= len(chunk)
        yield chunk
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item, budget)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item, budget)


def _flagged(value: Any) -> bool:
    """Return True when a payload holds a structured ``restated: true``."""
    if isinstance(value, dict):
        return value.get("restated") is True or any(_flagged(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_flagged(v) for v in value)
    return False


def _phrase_hits(text: str, phrases: Iterable[str]) -> list[str]:
    low = text.lower()
    return [p for p in phrases if p.lower() in low]


def _names_after(text: str, cue: str, max_words: int) -> Iterator[str]:
    pattern = re.compile(rf"(?i:{re.escape(cue)})\s+((?:[A-Z][\w&.\-]*\s*){{1,{max_words}}})")
    for found in pattern.finditer(text):
        yield _POSSESSIVE.sub("", _TRAILING.sub("", found.group(1)))


def _discoveries(
    text: str, cue: str, cfg: SignalConfig, resolve: NameResolver
) -> Iterator[EntityRef]:
    for name in _names_after(text, cue, cfg.max_name_words):
        words = name.split()
        for size in range(len(words), 0, -1):
            ref = resolve(" ".join(words[:size]))
            if ref is not None:
                yield ref
                break


def detect_signals(
    calls: Sequence[ToolCallRecord],
    config: SignalConfig,
    *,
    in_scope: frozenset[str],
    resolve: NameResolver | None = None,
) -> tuple[ChangeSignal, ...]:
    """Return the change cues in the successful results of the scanned tools.

    Args:
        calls: Every logical tool call so far.
        config: Phrases and bounds.
        in_scope: Tickers the run already covers; a discovered company among them is not new.
        resolve: Name to :class:`EntityRef` through the SEC table; ``None`` disables new-entity
            discovery (nothing is guessed without a table).
    """
    found: list[ChangeSignal] = []
    seen: set[tuple[str, str, str]] = set()

    def add(call: ToolCallRecord, kind: SignalKind, cue: str, ref: EntityRef | None = None) -> None:
        ident = (call.call_id, kind, ref.ticker or "" if ref else cue)
        if ident not in seen:
            seen.add(ident)
            found.append(
                ChangeSignal(
                    kind=kind,
                    call_id=call.call_id,
                    tool=call.tool,
                    step_id=call.step_id,
                    cue=cue[:200],
                    entity=ref,
                )
            )

    for call in calls:
        result = call.result
        if not result.succeeded or call.tool not in config.scan_tools:
            continue
        if _flagged(result.data):
            add(call, "restatement", "restated=true")
        text = " ".join(_strings(result.data, [config.max_scan_chars]))
        for cue in _phrase_hits(text, config.restatement_phrases)[:1]:
            add(call, "restatement", cue)
        for cue in _phrase_hits(text, config.segment_change_phrases)[:1]:
            add(call, "segment_change", cue)
        if resolve is None:
            continue
        for cue in _phrase_hits(text, config.entity_phrases):
            for ref in _discoveries(text, cue, config, resolve):
                if ref.ticker is not None and ref.ticker not in in_scope:
                    add(call, "new_entity", cue, ref)
    return tuple(found)
