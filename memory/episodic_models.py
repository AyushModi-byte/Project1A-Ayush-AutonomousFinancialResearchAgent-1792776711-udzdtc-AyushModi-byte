"""Models of the episodic store: lessons, notable events, ranked hints (PRD §25)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel
from ara.models.memory import Hint, QuerySignature

__all__ = [
    "ANY_TYPE",
    "EventKind",
    "Lesson",
    "LessonAction",
    "NotableEvent",
    "RankedHint",
    "signature_text",
]

#: ``query_type`` of a derived (generalised) lesson.
ANY_TYPE = "*"

LessonAction = Literal["prefer_early", "avoid_first", "raise_budget"]
EventKind = Literal["breaker_trip", "fallback_success", "budget_exhausted"]


def signature_text(sig: QuerySignature) -> str:
    """Return the deterministic text a signature is embedded as."""
    kinds = ", ".join(sorted(sig.entity_kinds)) or "none"
    window = "with a time window" if sig.has_time_window else "without a time window"
    return (
        f"{sig.query_type} research request; entity kinds: {kinds}; "
        f"{sig.entity_count} entities; complexity {sig.complexity} of 5; {window}"
    )


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware (ISO-8601 UTC)")
    return value.astimezone(UTC)


class NotableEvent(AraModel):
    """Something worth remembering the moment it happened (Blueprint §7: "on notable events")."""

    session_id: str = Field(min_length=1, max_length=80)
    tool: str = Field(min_length=1, max_length=64)
    kind: EventKind
    detail: str = Field(default="", max_length=500)
    at: datetime

    @field_validator("at")
    @classmethod
    def _at_utc(cls, value: datetime) -> datetime:
        return _utc(value)


class Lesson(AraModel):
    """A rule-derived lesson with the facts that justify it.

    ``facts`` holds the numbers the rule used (rates, means, positions); ``episode_ids`` are the
    episodes that support it. A derived lesson generalises per-type lessons and lists the types.
    """

    lesson_id: str = Field(min_length=2, max_length=40)
    rule: LessonAction
    tool: str | None = Field(default=None, max_length=64)
    query_type: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=500)
    facts: dict[str, float | int | str] = Field(default_factory=dict)
    support_count: int = Field(ge=1)
    episode_ids: tuple[str, ...] = Field(min_length=1)
    derived: bool = False
    last_episode_at: datetime
    compacted_into: str | None = None

    @field_validator("last_episode_at")
    @classmethod
    def _last_utc(cls, value: datetime) -> datetime:
        return _utc(value)

    @model_validator(mode="after")
    def _check(self) -> Lesson:
        if self.rule != "raise_budget" and not self.tool:
            raise ValueError(f"a {self.rule} lesson must name its tool")
        if self.support_count > len(self.episode_ids) and not self.derived:
            raise ValueError("support cannot exceed the number of supporting episodes")
        if self.derived != (self.query_type == ANY_TYPE):
            raise ValueError("only a derived lesson has query_type '*'")
        return self

    def as_hint(self) -> Hint:
        """Return the plain :class:`~ara.models.memory.Hint` the state carries."""
        return Hint(
            hint_id=self.lesson_id,
            text=self.text,
            derived=self.derived,
            support_count=self.support_count,
            source_episode_ids=self.episode_ids,
        )


class RankedHint(AraModel):
    """A hint with what the planner needs to act on it and why it ranked where it did."""

    hint: Hint
    action: LessonAction
    tool: str | None = None
    query_type: str
    score: float = Field(ge=0.0, le=1.0)
    similarity: float = Field(ge=0.0, le=1.0)
    recency_days: float = Field(ge=0.0)
    support_count: int = Field(ge=1)
