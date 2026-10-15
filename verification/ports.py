"""What the pipeline needs from outside, as protocols (P31; Blueprint §13).

``verification`` may import ``ara`` and nothing else, so everything that lives in ``tools`` or
needs the network is a protocol here and a concrete class in ``graph.wiring_verify``:

* :class:`Recomputer` reruns a stored calculation through the calculation engine;
* :class:`Entailer` judges whether a passage supports a qualitative claim;
* :class:`LinkChecker` is the optional cached HEAD check (PRD §45);
* :class:`EntityDirectory` answers "is this a real registrant" and "which entities does this text
  name".

:class:`RunEntityDirectory` is the default directory: the entities the run itself gathered, plus an
optional predicate over the SEC table.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord

__all__ = [
    "Entailer",
    "EntityDirectory",
    "LinkChecker",
    "Recomputer",
    "RunEntityDirectory",
    "Stance",
    "find_quote",
]


class Stance(BaseModel):
    """A model's judgement of one passage; untrusted until its quote is found in the passage."""

    model_config = ConfigDict(extra="forbid")

    stance: Literal["supports", "contradicts", "neutral"]
    quote: str | None = Field(default=None, description="Exact words from the passage.")


class Recomputer(Protocol):
    """Reruns a stored calculation from the current evidence."""

    async def recompute(
        self, record: CalcRecord, operands: Mapping[str, Evidence]
    ) -> CalcRecord | None:
        """Return the engine's rerun of ``record``, or ``None`` if it cannot be reproduced.

        A calculation cannot be reproduced when a parameter it was run with is not kept on the
        record (for example, the years of a CAGR).

        Raises:
            ara.errors.CalcError: The engine refused the operands.
        """
        ...


class Entailer(Protocol):
    """Judges a passage against a claim."""

    async def judge(self, claim: str, passage: str) -> Stance:
        """Return the stance of ``passage`` towards ``claim``.

        Raises:
            ara.errors.LLMError: The model was unavailable.
        """
        ...


class LinkChecker(Protocol):
    """Optional reachability check for a cited URL (PRD §45)."""

    async def reachable(self, url: str) -> bool | None:
        """Return True/False, or ``None`` when the check could not be made."""
        ...


class EntityDirectory(Protocol):
    """The entities a report may talk about."""

    def is_known(self, entity_id: str) -> bool:
        """Return True when ``entity_id`` is a real, resolvable entity."""
        ...

    def mentioned(self, text: str) -> frozenset[str]:
        """Return the ids of the entities ``text`` names."""
        ...


def find_quote(text: str, quote: str) -> tuple[int, int] | None:
    """Locate ``quote`` in ``text`` verbatim, tolerating only differences in whitespace runs."""
    words = quote.split()
    if not words:
        return None
    match = re.search(r"\s+".join(re.escape(w) for w in words), text)
    return (match.start(), match.end()) if match else None


class RunEntityDirectory:
    """The entities of this run: those the evidence names, plus an optional registry predicate.

    Args:
        entity_ids: Entities the run gathered evidence for.
        names: Entity id to the names it is called in text (``AAPL`` -> ``("Apple",)``).
        registry: Optional predicate over the SEC company table; an id the run never saw is known
            only if the registry says so.
    """

    def __init__(
        self,
        entity_ids: set[str] | frozenset[str],
        names: Mapping[str, tuple[str, ...]] | None = None,
        registry: Callable[[str], bool] | None = None,
    ) -> None:
        self._ids = frozenset(entity_ids)
        self._registry = registry
        patterns: dict[str, re.Pattern[str]] = {}
        for entity_id in self._ids | frozenset(names or {}):
            terms = [entity_id, *((names or {}).get(entity_id, ()))]
            alternation = "|".join(re.escape(t) for t in terms if t)
            patterns[entity_id] = re.compile(rf"(?<![A-Za-z0-9])(?:{alternation})(?![A-Za-z0-9])")
        self._patterns = patterns

    def is_known(self, entity_id: str) -> bool:
        """Return True when the run gathered it or the registry knows it."""
        if entity_id in self._ids:
            return True
        return self._registry is not None and self._registry(entity_id)

    def mentioned(self, text: str) -> frozenset[str]:
        """Return the entities whose id or name appears in ``text`` as a whole word."""
        return frozenset(i for i, pattern in self._patterns.items() if pattern.search(text))
