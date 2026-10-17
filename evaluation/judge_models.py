"""The records of a judgment and the port a model sits behind (P40).

The evaluation package cannot import the LLM layer (Blueprint §13), so the judge talks to a
:class:`JudgeModel`: a small synchronous port that ``scripts/judge_router.py`` implements over the
LLM router and tests implement with recorded replies.
"""

from __future__ import annotations

from typing import Protocol

from pydantic import Field

from ara.models.base import AraModel
from ara.models.enums import MetricID

__all__ = [
    "JudgeCompletion",
    "JudgeItem",
    "JudgeModel",
    "JudgeReply",
    "JudgeVerdict",
    "SampleRecord",
]


class JudgeItem(AraModel):
    """One quoted passage the judge points at (an observation, or a problem found)."""

    quote: str = Field(max_length=600)
    note: str = Field(max_length=400)


class JudgeReply(AraModel):
    """What the model returns for one sample. ``score`` is 0 for a rubric that counts items."""

    score: int = Field(ge=0, le=5)
    items: tuple[JudgeItem, ...] = ()
    rationale: str = Field(max_length=1500)


class JudgeCompletion(AraModel):
    """A reply and the model that gave it (the router may fall through to another model)."""

    model: str = Field(min_length=1, max_length=80)
    reply: JudgeReply


class JudgeModel(Protocol):
    """A judge model for one sample at a time."""

    def identity(self, sample: int) -> str:
        """Return the model sample ``sample`` goes to first (part of the cache key)."""
        ...

    def complete(self, system: str, prompt: str, *, sample: int) -> JudgeCompletion:
        """Return the reply for sample ``sample`` (0-based).

        Raises:
            ara.errors.AraError: The model could not answer; the sample then does not count.
        """
        ...


class SampleRecord(AraModel):
    """One sample of a verdict."""

    sample: int
    model: str
    value: float
    items: tuple[JudgeItem, ...] = ()
    dropped_items: int = 0
    """Items whose quote is not in the text the judge was given (not counted or shown)."""
    rationale: str = ""
    cached: bool = False


class JudgeVerdict(AraModel):
    """The median of the valid samples, with everything needed to audit it."""

    metric: MetricID
    rubric: str
    value: float | None
    reason_if_none: str | None = None
    samples: tuple[SampleRecord, ...] = ()
    failed_samples: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    spread: float = 0.0
    """Highest minus lowest sample value: how far the samples disagree."""
    injection_flags: tuple[str, ...] = ()
    """Patterns found in the text that read as an instruction to the judge."""
    truncated: bool = False
    input_chars: int = 0

    def representative(self) -> SampleRecord | None:
        """Return the valid sample closest to the median (its rationale and items are shown)."""
        if self.value is None or not self.samples:
            return None
        target = self.value
        return min(self.samples, key=lambda s: (abs(s.value - target), s.sample))
