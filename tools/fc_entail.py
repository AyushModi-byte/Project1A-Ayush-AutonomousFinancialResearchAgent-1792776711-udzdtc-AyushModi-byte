"""Qualitative claims: does a passage support, contradict or ignore the claim? (T11).

Entailment is the one place a model's judgement enters a verdict, so it is boxed in. The model must
quote the words it relied on, and the quote must appear **verbatim** in the passage it was shown; a
verdict whose quote is not found is discarded as neutral. A model that has misread the passage - or
imagined it - therefore cannot move a verdict, and every supporting or contradicting item carries
the exact words a reader can check. Numeric claims never come here (PRD §43: deterministic first).
"""

from __future__ import annotations

import asyncio
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from ara.errors import LLMError
from tools.fc_models import EvidenceItem
from tools.fc_resolve import Passage
from tools.sentiment_text import find_quote

__all__ = ["Entailer", "LlmEntailer", "Stance", "entail_passages"]

CONCURRENCY: Final = 3
MAX_PASSAGE_CHARS: Final = 3000


class Stance(BaseModel):
    """A model's judgement of one passage (untrusted until the quote is verified)."""

    model_config = ConfigDict(extra="forbid")

    stance: Literal["supports", "contradicts", "neutral"]
    quote: str | None = Field(default=None, description="Exact words from the passage.")


class Entailer(Protocol):
    """Anything that can judge a passage against a claim."""

    async def judge(self, claim: str, passage: str) -> Stance:
        """Return the stance of ``passage`` towards ``claim``."""
        ...


_SYSTEM: Final = (
    "You decide whether a passage supports a claim, contradicts it, or does neither. `supports` "
    "only if the passage states the claim's content outright; `contradicts` only if it states the "
    "opposite or a different fact; otherwise `neutral`. A different company, period or figure is "
    "not support. For supports/contradicts copy the deciding words EXACTLY from the passage into "
    "`quote`. Judge only the passage; use no outside knowledge."
)


class LlmEntailer:
    """Judges passages with a model routed for the ``judge`` task.

    Args:
        router: An :class:`agent.llm.router.LLMRouter` (or anything with its ``generate_model``).
    """

    def __init__(self, router: object) -> None:
        self._router = router

    async def judge(self, claim: str, passage: str) -> Stance:
        """Ask the model; :func:`entail_passages` verifies the quote before trusting the answer."""
        prompt = f"CLAIM:\n{claim}\n\nPASSAGE:\n{passage[:MAX_PASSAGE_CHARS]}"
        result = await self._router.generate_model(  # type: ignore[attr-defined]
            "judge", prompt, Stance, system=_SYSTEM, max_output_tokens=300
        )
        stance: Stance = result.value
        return stance


def _item(passage: Passage, relation: str, detail: str, quote: str | None) -> EvidenceItem:
    return EvidenceItem(
        origin_id=passage.origin.id,
        origin_label=passage.origin.label,
        origin_kind=passage.origin.kind,
        tier=passage.origin.tier,
        source=passage.source,
        relation=relation,  # type: ignore[arg-type]
        detail=detail,
        evidence_id=passage.evidence_id,
        url=passage.url,
        quote=quote[:600] if quote else None,
        retrieved_at=passage.retrieved_at,
    )


async def entail_passages(
    claim: str, passages: list[Passage], entailer: Entailer
) -> tuple[list[EvidenceItem], list[str]]:
    """Judge each passage; return the evidence items and notes on any that could not be judged."""
    gate = asyncio.Semaphore(CONCURRENCY)
    notes: list[str] = []

    async def one(passage: Passage) -> EvidenceItem:
        async with gate:
            try:
                stance = await entailer.judge(claim, passage.text)
            except LLMError as exc:
                notes.append(
                    f"a passage from {passage.origin.label} could not be judged: {exc.message}"
                )
                return _item(passage, "neutral", "not judged: the model was unavailable", None)
        if stance.stance == "neutral":
            return _item(passage, "neutral", "the passage does not address the claim", None)
        if not stance.quote or find_quote(passage.text, stance.quote) is None:
            return _item(
                passage,
                "neutral",
                "the model's quote was not found in the passage, so its judgement was discarded",
                None,
            )
        verb = "states" if stance.stance == "supports" else "contradicts"
        return _item(passage, stance.stance, f"the passage {verb} the claim", stance.quote)

    return list(await asyncio.gather(*(one(p) for p in passages))), notes
