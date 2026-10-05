"""Guidance statements from a parsed transcript: rules first, an LLM only under verification.

**Rules** (:func:`extract_guidance`) read management's turns - prepared remarks and answers, never
an analyst's question or the operator - sentence by sentence and keep those that look forward: a
forward cue (*expect*, *anticipate*, *outlook*, *guidance*, *target* ...) together with a figure
or a period (*third quarter*, *full year*, *second half*). The statement text is the sentence
**exactly as spoken**, with its offsets into the normalised transcript; the figures are the
substrings that appear in it. Safe-harbour boilerplate and "we do not provide guidance" are not
guidance.

**The LLM may help, but cannot cite what is not there** (:func:`verify_proposals`). A model is
shown management's text and proposes statements as ``quote`` + labels. Each proposal is kept only
if

* its quote is a verbatim substring of the transcript (whitespace-collapsed), whose span *we*
  compute - a span the model reports is never trusted;
* the span lies inside a **management** turn;
* every figure the model lists appears in the quote.

A proposal overlapping a rules statement annotates it (``method="rules+llm"``); otherwise it is
added. Anything that fails is counted in ``rejected`` and dropped. The model cannot remove a rules
statement and cannot invent a citation: the worst a bad model can do is be ignored.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final, Protocol

from pydantic import BaseModel, Field, ValidationError

from tools.transcript_models import GuidanceStatement, TranscriptTurn
from tools.transcript_parse import ParsedTranscript

__all__ = [
    "GuidanceProposal",
    "GuidanceProposer",
    "LlmGuidanceProposer",
    "extract_guidance",
    "extract_guidance_document",
    "verify_proposals",
]

_ABBREVIATIONS: Final[frozenset[str]] = frozenset(
    {"u.s", "inc", "corp", "co", "ltd", "mr", "mrs", "ms", "dr", "vs", "etc", "approx", "no", "st"}
)
_SENTENCE_END = re.compile(r"[.!?]+[\"\u201d'\u2019)]*(?=\s+\S)")
#: Verbs that look forward. One is enough.
_STRONG = re.compile(
    r"(?i)\b(?:expect(?:s|ed to)?|anticipat(?:e|es)|project(?:s|ed to)?|forecast(?:s)?|"
    r"guiding|plan(?:s)? to|should be)\b"
)
#: Nouns (and "guide") that *refer* to guidance: "as noted in our guide" looks back, "the outlook
#: for the quarter" is a lead-in. They count only with a figure and no past-tense result verb.
_WEAK = re.compile(r"(?i)\b(?:guide|guides|guidance|outlook|target(?:s|ing)?)\b")
_PAST = re.compile(r"(?i)\b(?:was|were|reported|delivered|grew|increased|declined|totaled)\b")
_EXCLUDE = re.compile(
    r"(?i)forward-looking|no obligation to update|"
    r"(?:do|does|did)\s+not\s+(?:provide|give|offer)\s+(?:any\s+)?(?:specific\s+)?(?:guidance|outlook)|"
    r"(?:was|were)\s+expected\b|\bexpected\s+to\s+(?:be\s+)?(?:report|have)\s+(?:been|reported)\b"
)
_NUMBER = re.compile(
    r"(?<![\w.])(?:\$\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:trillion|billion|million|thousand))?"
    r"|\d[\d,]*(?:\.\d+)?\s?(?:%|percent|basis points|bps|points?|trillion|billion|million))"
)
_PERIOD = re.compile(
    r"(?i)\b(?:(?:first|second|third|fourth)\s+quarter(?:\s+of\s+(?:fiscal\s+)?(?:20)?\d{2})?"
    r"|(?:full[- ]year|fiscal\s+year)(?:\s+(?:fiscal\s+)?(?:20)?\d{2})?|fiscal\s+20\d{2}"
    r"|FY\s?\d{2,4}"
    r"|Q[1-4](?:\s+(?:fiscal\s+)?(?:20)?\d{2})?|(?:first|second)\s+half"
    r"|(?:next|coming)\s+(?:quarter|year)|(?:this|the)\s+(?:fiscal\s+)?year)\b"
)
_METRICS: Final[tuple[tuple[str, str], ...]] = (
    (r"gross margin", "gross margin"),
    (r"operating margin", "operating margin"),
    (r"operating income", "operating income"),
    (r"free cash flow", "free cash flow"),
    (r"capital expenditures?|capex|cap ex", "capital expenditures"),
    (r"effective tax rate|tax rate", "tax rate"),
    (r"earnings per share|\beps\b", "EPS"),
    (r"revenue|sales", "revenue"),
    (r"\bmargins?\b", "margin"),
    (r"foreign exchange|\bfx\b|currency", "foreign exchange"),
    (r"repurchase|buyback|dividend", "capital return"),
    (r"headcount|hiring", "headcount"),
)
_SPACES = re.compile(r"\s+")
_MAX_PROPOSALS: Final[int] = 40


def _sentences(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Return ``(start, end)`` of each sentence in ``text[start:end]``, line breaks included."""
    spans: list[tuple[int, int]] = []
    cursor = start
    for line in text[start:end].split("\n"):
        line_start, line_end = cursor, cursor + len(line)
        begin = line_start
        for match in _SENTENCE_END.finditer(line):
            stop = line_start + match.end()
            previous = text[begin:stop].rstrip(".!?\"\u201d'\u2019)").split()
            if previous and previous[-1].lower().rstrip(".") in _ABBREVIATIONS:
                continue
            spans.append((begin, stop))
            begin = stop
            while begin < line_end and text[begin].isspace():
                begin += 1
        if begin < line_end:
            spans.append((begin, line_end))
        cursor = line_end + 1
    return [(s, e) for s, e in spans if text[s:e].strip()]


def _hint(patterns: Sequence[tuple[str, str]], sentence: str) -> str | None:
    lowered = sentence.lower()
    for pattern, label in patterns:
        if re.search(pattern, lowered):
            return label
    return None


def _statement(
    index: int, text: str, span: tuple[int, int], speaker: str | None, chunk_id: str
) -> GuidanceStatement | None:
    sentence = text[span[0] : span[1]]
    if _EXCLUDE.search(sentence):
        return None
    strong, weak = _STRONG.search(sentence), _WEAK.search(sentence)
    if not (strong or weak):
        return None
    numbers = tuple(m.group(0).strip() for m in _NUMBER.finditer(sentence))
    if not strong and (not numbers or _PAST.search(sentence)):
        return None
    period = _PERIOD.search(sentence)
    if not numbers and period is None:
        return None
    return GuidanceStatement(
        statement_id=f"g-{index:03d}",
        text=sentence,
        char_span=span,
        speaker=speaker,
        chunk_id=chunk_id,
        quantitative=bool(numbers),
        numbers=numbers,
        metric_hint=_hint(_METRICS, sentence),
        period_hint=period.group(0) if period else None,
    )


def _chunk_for(parsed: ParsedTranscript, turn: TranscriptTurn, offset: int) -> str:
    for chunk in parsed.chunks:
        if chunk.char_span[0] <= offset < chunk.char_span[1] and chunk.char_span[0] >= 0:
            return chunk.chunk_id
    return "unchunked"


def _body_start(parsed: ParsedTranscript, turn: TranscriptTurn) -> int:
    """Offset of the turn's text after its ``Name:`` label."""
    found = parsed.text.find(turn.text[:40], turn.char_span[0])
    return found if found != -1 else turn.char_span[0]


def extract_guidance(parsed: ParsedTranscript) -> tuple[GuidanceStatement, ...]:
    """Return the forward-looking statements management made, quoted verbatim."""
    found: list[GuidanceStatement] = []
    for turn in parsed.turns:
        if turn.role != "management":
            continue
        begin = _body_start(parsed, turn)
        for span in _sentences(parsed.text, begin, turn.char_span[1]):
            statement = _statement(
                len(found) + 1,
                parsed.text,
                span,
                turn.speaker,
                _chunk_for(parsed, turn, span[0]),
            )
            if statement is not None:
                found.append(statement)
    return tuple(found)


def extract_guidance_document(
    pieces: Sequence[tuple[str, int, str]], *, document: int, first_index: int = 1
) -> tuple[GuidanceStatement, ...]:
    """Return forward-looking statements in a non-transcript document (a release, an MD&A).

    Same rules as :func:`extract_guidance`; there is no speaker, and each statement records which
    document its span indexes. Used for the SEC substitute, where "we expect revenue between ..."
    may appear in the release's outlook paragraph.

    Args:
        pieces: ``(text, offset, chunk_id)`` for each chunk of the document, where ``offset`` is the
            chunk's start within the document text, so every reported span indexes the document.
        document: Index of the document in the result's ``document_urls``.
        first_index: Number given to the first statement (``g-001``), so ids stay unique across
            documents.
    """
    found: list[GuidanceStatement] = []
    for text, offset, chunk_id in pieces:
        for start, end in _sentences(text, 0, len(text)):
            statement = _statement(first_index + len(found), text, (start, end), None, chunk_id)
            if statement is not None:
                found.append(
                    statement.model_copy(
                        update={"char_span": (start + offset, end + offset), "document": document}
                    )
                )
    return tuple(found)


# ======================================================================== LLM assistance
class GuidanceProposal(BaseModel):
    """One statement a model proposes. Nothing here is trusted until :func:`verify_proposals`."""

    quote: str = Field(min_length=1, max_length=2000)
    metric: str | None = Field(default=None, max_length=120)
    period: str | None = Field(default=None, max_length=120)
    numbers: list[str] = Field(default_factory=list, max_length=20)


class WireItem(BaseModel):
    """What the model is asked to return per statement: flat, with no length constraints.

    Gemini rejects (HTTP 400) a schema carrying ``maxLength``/``maxItems`` on nested ``$ref``
    objects, and Groq's strict mode wants every property required - found going live on 2026-10-05.
    So the *wire* shape is bare, and the limits live in :class:`GuidanceProposal`, applied after.
    """

    quote: str
    metric: str | None
    period: str | None
    numbers: list[str]


class WireList(BaseModel):
    """The model's whole answer."""

    items: list[WireItem]


class GuidanceProposer(Protocol):
    """Anything that can propose guidance statements for a transcript's management text."""

    async def propose(self, management_text: str) -> Sequence[GuidanceProposal]:
        """Return proposals; raise :class:`~ara.errors.LLMError` on a provider failure."""
        ...


class _Router(Protocol):
    async def generate_model(
        self, task: str, prompt: str, schema: type[WireList], *, system: str | None = ...
    ) -> object:
        """The slice of :class:`agent.llm.router.LLMRouter` this class uses."""
        ...


_SYSTEM = (
    "You extract forward-looking GUIDANCE statements made by company management from an earnings "
    "call. Guidance is management stating what it expects, anticipates or targets for a future "
    "period. Quote each statement EXACTLY as written, character for character. Never paraphrase, "
    "never combine sentences, never add a figure that is not in the quote. Ignore safe-harbour "
    "language, past results and analysts' questions. Return JSON only."
)


class LlmGuidanceProposer:
    """Proposes guidance with a model routed for the ``extract`` task.

    Args:
        router: An :class:`agent.llm.router.LLMRouter` (or anything with its ``generate_model``).
        max_chars: Cap on the management text sent, to respect the free-tier token ceiling; text
            beyond it is not sent, and :attr:`truncated` records that.
    """

    def __init__(self, router: object, *, max_chars: int = 6000) -> None:
        self._router = router
        self._max_chars = max_chars
        self.truncated = False
        self.invalid = 0

    async def propose(self, management_text: str) -> Sequence[GuidanceProposal]:
        """Ask the model; the result is untrusted until verified."""
        self.truncated = len(management_text) > self._max_chars
        prompt = (
            'Management\'s remarks from the call follow. Return {"items": [{"quote": ..., '
            '"metric": ..., "period": ..., "numbers": [...]}]} listing each guidance '
            "statement.\n\n" + management_text[: self._max_chars]
        )
        result = await self._router.generate_model(  # type: ignore[attr-defined]
            "extract", prompt, WireList, system=_SYSTEM, max_output_tokens=1500
        )
        proposals: list[GuidanceProposal] = []
        self.invalid = 0
        for item in result.value.items[:_MAX_PROPOSALS]:
            try:
                proposals.append(GuidanceProposal.model_validate(item.model_dump()))
            except ValidationError:
                self.invalid += 1  # too long, empty, ...: counted as discarded, never repaired
        return proposals


def management_text(parsed: ParsedTranscript) -> str:
    """Management's turns only, in order - what a proposer is shown."""
    return "\n".join(t.text for t in parsed.turns if t.role == "management")


def _normalised_pattern(quote: str) -> re.Pattern[str]:
    words = [re.escape(w) for w in _SPACES.split(quote.strip()) if w]
    return re.compile(r"\s+".join(words))


def verify_proposals(
    parsed: ParsedTranscript,
    rules: Sequence[GuidanceStatement],
    proposals: Sequence[GuidanceProposal],
) -> tuple[tuple[GuidanceStatement, ...], int]:
    """Merge model proposals into the rules statements, keeping only what verifies.

    Returns:
        ``(statements, rejected)``: the rules statements (annotated where a proposal overlapped
        one) plus verified additions in text order, and the number of proposals dropped.
    """
    statements = list(rules)
    rejected = 0
    for proposal in proposals:
        match = (
            _normalised_pattern(proposal.quote).search(parsed.text)
            if proposal.quote.strip()
            else None
        )
        quote_ok = match is not None and 20 <= len(match.group(0)) <= 600
        numbers_ok = all(n in proposal.quote for n in proposal.numbers)
        turn = _turn_at(parsed, match.start()) if match else None
        if (
            match is None
            or turn is None
            or not (quote_ok and numbers_ok and turn.role == "management")
        ):
            rejected += 1
            continue
        span = (match.start(), match.end())
        overlapping = next(
            (s for s in statements if s.char_span[0] < span[1] and span[0] < s.char_span[1]), None
        )
        metric = proposal.metric.strip() if proposal.metric else None
        period = proposal.period.strip() if proposal.period else None
        if overlapping is not None:
            statements[statements.index(overlapping)] = overlapping.model_copy(
                update={
                    "method": "rules+llm",
                    "metric_hint": overlapping.metric_hint or metric,
                    "period_hint": overlapping.period_hint or period,
                }
            )
            continue
        text = parsed.text[span[0] : span[1]]
        statements.append(
            GuidanceStatement(
                statement_id="g-000",
                text=text,
                char_span=span,
                speaker=turn.speaker,
                chunk_id=_chunk_for(parsed, turn, span[0]),
                quantitative=bool(_NUMBER.search(text)),
                numbers=tuple(m.group(0).strip() for m in _NUMBER.finditer(text)),
                metric_hint=metric or _hint(_METRICS, text),
                period_hint=period,
                method="rules+llm",
            )
        )
    statements.sort(key=lambda s: s.char_span[0])
    renumbered = tuple(
        s.model_copy(update={"statement_id": f"g-{i:03d}"}) for i, s in enumerate(statements, 1)
    )
    return renumbered, rejected


def _turn_at(parsed: ParsedTranscript, offset: int) -> TranscriptTurn | None:
    for turn in parsed.turns:
        if turn.char_span[0] <= offset < turn.char_span[1]:
            return turn
    return None
