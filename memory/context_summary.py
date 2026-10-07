"""Progressive summarisation that provably keeps the figures (PRD §23; Blueprint §7; MEM-001).

The rule: **a summary may be shorter, never less sourced.** Every figure in the material being
summarised is recorded as a :class:`~memory.context_models.FactRef` (the figure, its value in base
units, and the evidence or calculation ids stated beside it). A candidate summary is accepted only
if each required fact reappears in it - a figure of the same value *with all of its ids in the same
sentence* (:func:`missing_facts`). That check is deterministic, so a model's summary is a proposal,
not a trusted result: if it rounds ``$281.7 billion`` to ``$282 billion`` or drops ``[E4]``, it is
retried once with the missing facts named and then replaced by the extractive summary, which is
built from the original sentences and retains every fact by construction.

A figure with no id in its sentence and none on its item is refused at the door (``ContextError``):
a number without a source cannot be kept honestly, so it is not admitted to working memory.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict

from ara.errors import ContextError, LLMError
from ara.figures import extract_figures, split_sentences
from memory.context_models import FactRef
from memory.context_tokens import TokenCounter

__all__ = [
    "ExtractiveSummarizer",
    "LlmSummarizer",
    "Summarizer",
    "SummarySource",
    "fact_line",
    "facts_from",
    "missing_facts",
    "summarize_verified",
    "with_inline_ids",
]

ID_RE: Final = re.compile(r"\b[EC]\d+\b")
_SENTENCE_BREAK: Final = re.compile(r"[.!?]\s+(?=[A-Z0-9\"'(])")
_WINDOW_BEFORE: Final = 80
_WINDOW_AFTER: Final = 40


@dataclass(frozen=True, slots=True)
class SummarySource:
    """One piece of material to be folded into a summary."""

    label: str
    text: str
    facts: tuple[FactRef, ...]


def _ids(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(ID_RE.findall(text)))


def facts_from(text: str, origin: str, default_ids: Sequence[str] = ()) -> tuple[FactRef, ...]:
    """Return the figures of ``text`` with the ids that source them.

    A sentence's own ids win; where it has none, ``default_ids`` (those of the whole item) apply.

    Raises:
        ara.errors.ContextError: A sentence states a figure and no id sources it.
    """
    facts: list[FactRef] = []
    for sentence in split_sentences(text):
        figures = extract_figures(sentence)
        if not figures:
            continue
        refs = _ids(sentence) or tuple(default_ids)
        if not refs:
            raise ContextError(
                f"{origin}: the figure {figures[0].text!r} has no evidence or calculation id; an "
                "unsourced number is not admitted to working memory",
                context={"origin": origin},
            )
        facts.extend(
            FactRef(
                figure=f.text[:80],
                value=f.base_value,
                is_percent=f.is_percent,
                ref_ids=refs,
                origin=origin,
                sentence=sentence[:2000],
            )
            for f in figures
        )
    return tuple(facts)


def with_inline_ids(text: str, default_ids: Sequence[str]) -> str:
    """Put ``default_ids`` inside every figure-bearing sentence that states none.

    The markers go before the sentence's closing punctuation, so a figure and its sources always
    share a sentence - the property :func:`missing_facts` relies on. Text that already complies is
    returned untouched.
    """
    if not default_ids:
        return text
    markers = "".join(f"[{i}]" for i in default_ids)
    changed = False
    out: list[str] = []
    for sentence in split_sentences(text):
        if extract_figures(sentence) and not _ids(sentence):
            body = sentence.rstrip()
            core = body.rstrip(".!?")
            sentence = f"{core} {markers}{body[len(core) :]}"
            changed = True
        out.append(sentence)
    return " ".join(out) if changed else text


def missing_facts(summary: str, required: Sequence[FactRef]) -> list[FactRef]:
    """Return the required facts the summary does not keep.

    A fact is kept when some sentence of ``summary`` states a figure of the same value (and the same
    percentage-ness) **and** every one of the fact's ids.
    """
    segments = [(extract_figures(s), set(_ids(s))) for s in split_sentences(summary)]
    lost: list[FactRef] = []
    for fact in required:
        kept = any(
            fact.is_percent == fig.is_percent
            and fact.value == fig.base_value
            and set(fact.ref_ids) <= ids
            for figures, ids in segments
            for fig in figures
        )
        if not kept:
            lost.append(fact)
    return lost


def _flatten(text: str) -> str:
    """Keep ``text`` one sentence: later pieces of a line must not split a figure from its ids."""
    return _SENTENCE_BREAK.sub("; ", " ".join(text.split()))


def fact_line(fact: FactRef) -> str:
    """Return the shortest line that keeps ``fact``: a window of its sentence, then its ids."""
    sentence = _flatten(fact.sentence)
    at = sentence.find(fact.figure)
    window = (
        sentence[max(0, at - _WINDOW_BEFORE) : at + len(fact.figure) + _WINDOW_AFTER]
        if at >= 0
        else fact.figure
    )
    present = set(ID_RE.findall(window))
    absent = "".join(f"[{i}]" for i in fact.ref_ids if i not in present)
    return f"- {fact.origin}: {window.strip()} {absent}".rstrip()


class Summarizer(Protocol):
    """Anything that can propose a summary of some sources."""

    async def summarize(
        self, sources: Sequence[SummarySource], *, target_tokens: int, missing: Sequence[FactRef]
    ) -> str:
        """Return a summary of ``sources``; ``missing`` names facts a previous try lost."""
        ...


class ExtractiveSummarizer:
    """Keeps the sentences that carry figures or ids, then falls back to one line per fact.

    Deterministic and loss-free for the facts: it never rewrites a sentence.
    """

    def __init__(self, counter: TokenCounter) -> None:
        self._counter = counter

    async def summarize(
        self, sources: Sequence[SummarySource], *, target_tokens: int, missing: Sequence[FactRef]
    ) -> str:
        """Return the extractive summary of ``sources`` (``missing`` unused: nothing is lost)."""
        del missing
        kept = [
            f"- {src.label}: {segment}"
            for src in sources
            for segment in split_sentences(src.text)
            if extract_figures(segment) or ID_RE.search(segment)
        ]
        text = "\n".join(kept)
        if text and self._counter.count(text) <= target_tokens:
            return text
        lines = dict.fromkeys(fact_line(f) for src in sources for f in src.facts)
        return "\n".join(lines)


class _WireSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str


_SYSTEM: Final = (
    "You compress research notes. Keep EVERY figure exactly as written (do not round, convert or "
    "restate it) in the same sentence as every evidence id ([E12], [C3]) that was beside it. "
    "Drop only background and repetition. Add nothing that is not in the notes."
)


class LlmSummarizer:
    """Proposes summaries with a model routed for the ``extract`` task.

    Args:
        router: An :class:`agent.llm.router.LLMRouter` (or anything with its ``generate_model``).
    """

    def __init__(self, router: object) -> None:
        self._router = router

    async def summarize(
        self, sources: Sequence[SummarySource], *, target_tokens: int, missing: Sequence[FactRef]
    ) -> str:
        """Ask the model; :func:`summarize_verified` checks the answer before it is used."""
        notes = "\n".join(f"[{s.label}]\n{s.text}" for s in sources)
        prompt = f"Summarise in at most about {target_tokens} tokens.\n\nNOTES:\n{notes}"
        if missing:
            lost = "\n".join(fact_line(f) for f in missing)
            prompt += f"\n\nYour previous summary lost these. Keep each exactly:\n{lost}"
        result = await self._router.generate_model(  # type: ignore[attr-defined]
            "extract", prompt, _WireSummary, system=_SYSTEM, max_output_tokens=target_tokens * 2
        )
        wire: _WireSummary = result.value
        return wire.summary


async def summarize_verified(
    sources: Sequence[SummarySource],
    *,
    summarizer: Summarizer | None,
    fallback: ExtractiveSummarizer,
    target_tokens: int,
    attempts: int,
) -> tuple[str, Literal["llm", "extractive"], tuple[FactRef, ...]]:
    """Summarise ``sources`` and return text that is verified to keep every fact.

    Returns the text, the method that produced it, and the facts it keeps. A model summary that
    loses a fact is retried (up to ``attempts``) with the loss named, then replaced by the
    extractive summary; a model that errors is treated the same way.

    Raises:
        ara.errors.ContextError: Even the extractive summary lost a fact (a bug, never expected).
    """
    required = tuple(dict.fromkeys(f for src in sources for f in src.facts))
    lost: Sequence[FactRef] = ()
    if summarizer is not None:
        for _ in range(attempts):
            try:
                text = await summarizer.summarize(
                    sources, target_tokens=target_tokens, missing=lost
                )
            except LLMError:
                break
            lost = missing_facts(text, required)
            if text.strip() and not lost:
                return text.strip(), "llm", required
    text = await fallback.summarize(sources, target_tokens=target_tokens, missing=())
    if missing_facts(text, required):
        raise ContextError("the extractive summary lost a fact; this is a defect in the manager")
    return text, "extractive", required
