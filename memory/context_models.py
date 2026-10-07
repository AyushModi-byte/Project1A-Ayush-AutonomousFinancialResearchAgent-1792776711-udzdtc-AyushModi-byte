"""Models of the short-term context: pinned facts, step summaries, the prompt, the snapshot.

Everything the manager hands out or persists is an immutable :class:`~ara.models.base.AraModel`,
so a snapshot taken at the end of a session is exactly what was in memory, and a write-back hook
cannot alter it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator

from ara.models.base import AraModel
from ara.models.enums import StepStatus
from ara.models.evidence import Evidence
from ara.models.planning import Assumption, ResearchPlan

__all__ = [
    "ContextPrompt",
    "ContextSnapshot",
    "FactRef",
    "HookResult",
    "OutputDigest",
    "PinnedFact",
    "RollingSummary",
    "StepSummary",
    "WriteBackReport",
]


class FactRef(AraModel):
    """One figure and the evidence it rests on: the unit a summary must not lose.

    Args:
        figure: The figure as written (``$281.7 billion``).
        value: Its value in base units (percentages as written, ``12.5``).
        is_percent: Written as a percentage.
        ref_ids: Evidence and calculation ids stated beside it (``E12``, ``C3``); never empty.
        origin: The step or pin that stated it (``S2``, ``P1``).
        sentence: The sentence it came from, kept so an extractive summary can quote it.
    """

    figure: str = Field(min_length=1, max_length=80)
    value: Decimal
    is_percent: bool = False
    ref_ids: tuple[str, ...] = Field(min_length=1)
    origin: str = Field(min_length=1, max_length=40)
    sentence: str = Field(min_length=1, max_length=2000)

    @property
    def key(self) -> str:
        """Return a stable identity: origin, figure and ids."""
        return f"{self.origin}|{self.figure}|{','.join(self.ref_ids)}"


class PinnedFact(AraModel):
    """A finding that must stay in every prompt, verbatim, until it is unpinned."""

    pin_id: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=2000)
    evidence_ids: tuple[str, ...] = ()
    calc_ids: tuple[str, ...] = ()
    facts: tuple[FactRef, ...] = ()


class StepSummary(AraModel):
    """What a completed step established, with the figures and ids it rests on."""

    step_id: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=4000)
    evidence_ids: tuple[str, ...] = ()
    calc_ids: tuple[str, ...] = ()
    facts: tuple[FactRef, ...] = ()
    seq: int = Field(ge=1)


class RollingSummary(AraModel):
    """Older step summaries folded into one text, with the figures it is verified to keep."""

    text: str = Field(min_length=1, max_length=20000)
    facts: tuple[FactRef, ...] = ()
    covers_steps: tuple[str, ...] = ()
    method: Literal["llm", "extractive"] = "extractive"
    version: int = Field(default=1, ge=1)


class OutputDigest(AraModel):
    """What a large tool output became: stored chunks and a short digest for the prompt."""

    group: str
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    digest: str
    chunks: int = Field(ge=1)
    tokens_original: int = Field(ge=0)
    tokens_digest: int = Field(ge=0)


class ContextPrompt(AraModel):
    """The context for the next model call.

    ``omitted_*`` is the disclosure when the budget forced something out of the *prompt*: the
    evidence stays in the store and the facts in the snapshot, but the model did not see them.
    """

    text: str
    tokens: int = Field(ge=0)
    budget: int = Field(ge=1)
    input_budget: int = Field(ge=1)
    sections: dict[str, int]
    counter: str
    summarized: bool = False
    digest_ids: tuple[str, ...] = ()
    omitted_evidence_ids: tuple[str, ...] = ()
    omitted_facts: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class ContextSnapshot(AraModel):
    """The whole short-term state, ready to write back or restore."""

    session_id: str = Field(min_length=1, max_length=40)
    taken_at: datetime
    query: str
    assumptions: tuple[Assumption, ...] = ()
    plan: ResearchPlan | None = None
    step_status: dict[str, StepStatus] = Field(default_factory=dict)
    pinned: tuple[PinnedFact, ...] = ()
    step_summaries: tuple[StepSummary, ...] = ()
    rolling: RollingSummary | None = None
    evidence: tuple[Evidence, ...] = ()
    groups: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    group_lines: dict[str, str] = Field(default_factory=dict)
    omitted_fact_keys: tuple[str, ...] = ()
    summaries_made: int = Field(default=0, ge=0)

    @field_validator("taken_at")
    @classmethod
    def _utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("datetime must be timezone-aware (ISO-8601 UTC)")
        return value.astimezone(UTC)


class HookResult(AraModel):
    """The outcome of one write-back hook."""

    name: str
    ok: bool
    error: str | None = Field(default=None, max_length=500)


class WriteBackReport(AraModel):
    """What happened when the session ended."""

    hooks: tuple[HookResult, ...] = ()
    discarded: bool

    @property
    def all_ok(self) -> bool:
        """Return True when every hook succeeded."""
        return all(h.ok for h in self.hooks)
