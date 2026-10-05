"""Parse an earnings-call transcript: speakers, prepared remarks, Q&A, and retrievable chunks (P10).

The parser is built from two real layouts observed on 2026-10-05 (nothing here is stored from
them - see ``docs/tools/earnings_transcript.md``): Microsoft's investor-relations page, whose labels
sit on a line of their own (``SATYA NADELLA:`` then paragraphs) and whose analysts carry a firm
(``KARL KEIRSTEAD, UBS:``) only on their first turn; and a public transcript page whose labels are
inline (``Amit Daryanani: Yep. Thanks...``) and whose analysts' firms appear only in the operator's
introduction. Both arrive wrapped in navigation menus, glossaries and "read next" lists, and one
contains a paragraph that *begins* ``Amy, two related questions:`` inside an answer - a colon that
is not a speaker label.

**Rules that follow from that, and why:**

* **A label is a speaker only when confirmed.** A candidate (``Name:`` at the start of a line,
  one to five name tokens, an optional organisation after a comma) is accepted if it is the
  operator, if the name labels at least two lines, or if the operator's introduction names it.
  A glossary entry (``Advanced Nodes: ...``) or ``Amy, two related questions:`` is neither, so it
  is not a turn.
* **The transcript starts at the first confirmed speaker and ends where prose ends.** Lines after
  the last label are kept only while they read as prose; two consecutive menu-like lines end the
  last turn. An operator turn takes no continuation lines at all.
* **Analysts are those the operator introduces.** In the Q&A, a speaker who first appears right
  after an operator turn and never spoke in the prepared remarks is an analyst. The call's first
  speaker, when their turn opens the call (welcome, safe harbour, "turn the call over"), is
  investor relations; their later short moderator turns do not belong to any answer.
* **A Q&A chunk is one analyst question plus the management answer** (PRD §28). A new analyst turn
  after management has answered starts a new chunk, so an analyst's follow-up is its own pair;
  operator and moderator turns separate pairs and are in no chunk. An analyst's firm is carried
  forward from wherever it was first given.
* **Nothing is attributed that the page did not attribute.** If no speaker can be confirmed,
  the text is not a transcript and :class:`~ara.errors.DataQualityError` says so; the caller
  never receives an invented structure.

Every span is an offset into :attr:`ParsedTranscript.text` (the normalised transcript body), and
every chunk's text is the verbatim slice at its span.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Final, Literal

from ara.errors import DataQualityError
from tools.transcript_models import SpeakerRole, TranscriptChunk, TranscriptTurn

__all__ = ["ParsedTranscript", "RawTranscript", "parse_transcript", "words_in"]

MAX_CHUNK_WORDS: Final[int] = 700
_PARTICLES: Final[frozenset[str]] = frozenset({"de", "van", "von", "der", "la", "di", "del", "da"})
_ORG_JOINERS: Final[frozenset[str]] = frozenset({"of", "and", "&", "the", "for", "at", "de"})
_OPERATORS: Final[frozenset[str]] = frozenset({"operator", "conference operator"})
_LABEL = re.compile(r"^(?P<head>[^:]{1,110}?)\s*:\s*(?P<text>.*)$")
_TOKEN = re.compile(r"^[A-Za-z][A-Za-z.'\u2019\-]*$")
_IR_CUES = re.compile(
    r"(?i)\b(welcome|thank you for joining|forward-looking|safe harbor|safe harbour|"
    r"turn the call over)\b"
)
_QA_CUE = re.compile(r"(?i)\bquestion")
_INTRO = re.compile(
    r"(?i)(?:line of|from|go to|goes to|comes from|is from)\s+"
    r"(?P<name>[A-Z][\w.'\u2019\-]*(?:\s+[A-Z][\w.'\u2019\-]*){0,3})\s+"
    r"(?:with|from|of|at)\s+(?P<org>[A-Z][\w&.'\u2019\- ]{1,60}?)(?=[.,]|\s+Please\b|\s+Your\b|$)"
)
_PROSE_END = re.compile(r"""[.!?"\u201d'\u2019]$""")
_WORD = re.compile(r"\S+")


def words_in(text: str) -> int:
    """Return the number of whitespace-separated words in ``text``."""
    return len(_WORD.findall(text))


@dataclass(slots=True)
class _Line:
    text: str
    start: int


@dataclass(slots=True)
class _Draft:
    """A turn while it is being assembled."""

    name: str
    key: str
    affiliation: str | None
    first: int
    lines: list[_Line] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ParsedTranscript:
    """A transcript as structure: the text, its speaker turns and its chunks."""

    text: str
    turns: tuple[TranscriptTurn, ...]
    chunks: tuple[TranscriptChunk, ...]
    qa_start: int | None
    notes: tuple[str, ...]


def _clean(raw: str) -> list[str]:
    lines = [
        re.sub(r"[ \t\r\f\v]+", " ", ln.replace("\xa0", " ")).strip() for ln in raw.split("\n")
    ]
    return [ln for ln in lines if ln]


def _name_ok(tokens: list[str]) -> bool:
    if not 1 <= len(tokens) <= 5:
        return False
    for i, token in enumerate(tokens):
        if not _TOKEN.match(token):
            return False
        if not (token[0].isupper() or (i > 0 and token.lower() in _PARTICLES)):
            return False
    return True


def _org_ok(org: str) -> bool:
    tokens = org.split()
    if not 1 <= len(tokens) <= 7:
        return False
    return all(t[0].isupper() or t[0].isdigit() or t.lower() in _ORG_JOINERS for t in tokens)


def _split_label(line: str) -> tuple[str, str | None, str] | None:
    """Return ``(name, organisation, rest)`` when ``line`` could open a turn, else None."""
    match = _LABEL.match(line)
    if match is None:
        return None
    head, rest = match.group("head"), match.group("text")
    name, _, org = head.partition(",")
    org_clean = org.strip() or None
    if org_clean is not None and not _org_ok(org_clean):
        return None
    if not _name_ok(name.split()):
        return None
    return name.strip(), org_clean, rest.strip()


def _key(name: str) -> str:
    return " ".join(name.lower().replace(".", "").split())


def parse_transcript(raw: str) -> ParsedTranscript:
    """Parse ``raw`` text into turns and chunks.

    Raises:
        ara.errors.DataQualityError: No speaker label could be confirmed, so the text is not
            recognisably a transcript.
    """
    lines = _clean(raw)
    candidates: dict[int, tuple[str, str | None, str]] = {}
    for index, line in enumerate(lines):
        split = _split_label(line)
        if split is not None:
            candidates[index] = split
    counts = Counter(_key(c[0]) for c in candidates.values())
    operator_text = " ".join(f"{c[2]}" for c in candidates.values() if _key(c[0]) in _OPERATORS)
    confirmed = {
        index
        for index, (name, _org, _rest) in candidates.items()
        if _key(name) in _OPERATORS
        or counts[_key(name)] >= 2
        or (len(name.split()) >= 2 and name.lower() in operator_text.lower())
    }
    if not confirmed:
        raise DataQualityError(
            "no speaker label could be confirmed in the text, so it is not recognisably a "
            "transcript; no structure is invented"
        )
    first = min(confirmed)
    drafts = _assemble(lines, candidates, confirmed, first)
    text, spans = _render(drafts)
    turns, qa_start, ir_keys, notes = _classify(drafts, spans, text)
    chunks = _chunk(turns, text, qa_start, ir_keys)
    return ParsedTranscript(text, tuple(turns), tuple(chunks), qa_start, tuple(notes))


def _assemble(
    lines: list[str],
    candidates: dict[int, tuple[str, str | None, str]],
    confirmed: set[int],
    first: int,
) -> list[_Draft]:
    drafts: list[_Draft] = []
    menu_run = 0
    for index in range(first, len(lines)):
        line = lines[index]
        if index in confirmed:
            name, org, rest = candidates[index]
            draft = _Draft(name, _key(name), org, index)
            if rest:
                draft.lines.append(_Line(rest, 0))
            drafts.append(draft)
            menu_run = 0
            continue
        current = drafts[-1]
        if current.key in _OPERATORS:
            continue  # an operator speaks one paragraph; whatever follows is not theirs
        prose = len(line) >= 25 or bool(_PROSE_END.search(line))
        menu_run = 0 if prose else menu_run + 1
        if menu_run >= 2:
            break
        if prose or menu_run == 1:
            current.lines.append(_Line(line, 0))
    for draft in drafts:  # drop a trailing run of non-prose lines the loop admitted before stopping
        while len(draft.lines) > 1 and not (
            len(draft.lines[-1].text) >= 25 or _PROSE_END.search(draft.lines[-1].text)
        ):
            draft.lines.pop()
    return [d for d in drafts if d.lines]


def _render(drafts: list[_Draft]) -> tuple[str, list[tuple[int, int, list[tuple[int, int]]]]]:
    """Join the turns into the normalised text; return per-turn (start, end, line spans)."""
    parts: list[str] = []
    spans: list[tuple[int, int, list[tuple[int, int]]]] = []
    cursor = 0
    for draft in drafts:
        label = f"{draft.name}{', ' + draft.affiliation if draft.affiliation else ''}:"
        pieces = [f"{label} {draft.lines[0].text}"] + [ln.text for ln in draft.lines[1:]]
        start = cursor
        line_spans: list[tuple[int, int]] = []
        for i, piece in enumerate(pieces):
            line_spans.append((cursor, cursor + len(piece)))
            cursor += len(piece) + (1 if i < len(pieces) - 1 else 0)
        parts.append("\n".join(pieces))
        spans.append((start, cursor, line_spans))
        cursor += 1  # the newline between turns
    return "\n".join(parts), spans


def _classify(
    drafts: list[_Draft],
    spans: list[tuple[int, int, list[tuple[int, int]]]],
    text: str,
) -> tuple[list[TranscriptTurn], int | None, set[str], list[str]]:
    notes: list[str] = []
    qa_start = _find_qa_start(drafts)
    prepared_keys = {d.key for d in drafts[: qa_start if qa_start is not None else len(drafts)]}
    prepared_keys -= _OPERATORS
    ir_keys: set[str] = set()
    for draft in drafts:
        if draft.key in _OPERATORS:
            continue
        body = " ".join(ln.text for ln in draft.lines)
        if _IR_CUES.search(body[:2500]):
            ir_keys.add(draft.key)
        break
    affiliations = _affiliations(drafts)
    turns: list[TranscriptTurn] = []
    for index, draft in enumerate(drafts):
        in_qa = qa_start is not None and index >= qa_start
        role: SpeakerRole
        if draft.key in _OPERATORS:
            role = "operator"
        elif draft.key in ir_keys:
            role = "ir"
        elif in_qa and draft.key not in prepared_keys:
            role = "analyst"
        else:
            role = "management"
        section: Literal["prepared_remarks", "qa", "operator"] = (
            "operator" if role == "operator" else ("qa" if in_qa else "prepared_remarks")
        )
        start, end, _ = spans[index]
        label_len = len(draft.name) + (len(draft.affiliation) + 2 if draft.affiliation else 0) + 2
        body_text = text[start + label_len : end].strip()
        turns.append(
            TranscriptTurn(
                index=index,
                speaker=draft.name,
                role=role,
                affiliation=affiliations.get(draft.key) if role == "analyst" else draft.affiliation,
                section=section,
                text=body_text,
                char_span=(start, end),
            )
        )
    if qa_start is None:
        notes.append("no Q&A section was detected; the text is prepared remarks only")
    if not any(t.role == "analyst" for t in turns) and qa_start is not None:
        notes.append("a Q&A section was detected but no analyst could be identified")
    return turns, qa_start, ir_keys, notes


def _find_qa_start(drafts: list[_Draft]) -> int | None:
    """The first operator turn that follows speech and invites questions."""
    spoken = False
    for index, draft in enumerate(drafts):
        if draft.key in _OPERATORS:
            body = " ".join(ln.text for ln in draft.lines)
            if spoken and _QA_CUE.search(body):
                return index
        else:
            spoken = True
    return None


def _affiliations(drafts: list[_Draft]) -> dict[str, str]:
    """Each analyst's firm: from their own label, else from the operator's introduction."""
    found: dict[str, str] = {}
    for draft in drafts:
        if draft.affiliation and draft.key not in found:
            found[draft.key] = draft.affiliation
    for draft in drafts:
        if draft.key not in _OPERATORS:
            continue
        for match in _INTRO.finditer(" ".join(ln.text for ln in draft.lines)):
            found.setdefault(_key(match.group("name")), match.group("org").strip())
    return found


def _chunk(
    turns: list[TranscriptTurn], text: str, qa_start: int | None, ir_keys: set[str]
) -> list[TranscriptChunk]:
    chunks: list[TranscriptChunk] = []
    counter = {"prepared": 0, "qa": 0}

    def add(kind: str, group: list[TranscriptTurn], q: TranscriptTurn | None = None) -> None:
        start, end = group[0].char_span[0], group[-1].char_span[1]
        counter["qa" if kind == "qa_pair" else "prepared"] += 1
        n = counter["qa" if kind == "qa_pair" else "prepared"]
        body = text[start:end]
        chunks.append(
            TranscriptChunk(
                chunk_id=f"{'qa' if kind == 'qa_pair' else 'pr'}-{n:03d}",
                kind=kind,  # type: ignore[arg-type]
                speakers=tuple(dict.fromkeys(t.speaker for t in group)),
                question_speaker=q.speaker if q else None,
                question_affiliation=q.affiliation if q else None,
                text=body,
                char_span=(start, end),
                words=words_in(body),
            )
        )

    for turn in turns:
        if turn.section == "prepared_remarks" and turn.role in {"management", "ir"}:
            chunks.extend(_split_long(turn, text, len(chunks)))
    pair: list[TranscriptTurn] = []
    asker: TranscriptTurn | None = None
    answered = False

    def close() -> None:
        nonlocal pair, asker, answered
        while pair and pair[-1].role not in {"analyst", "management"}:
            pair.pop()
        # An analyst turn nobody answered ("Great, thank you.") is a courtesy, not a question.
        if pair and asker is not None and answered:
            add("qa_pair", pair, asker)
        pair, asker, answered = [], None, False

    if qa_start is None:
        return _renumber(chunks)
    for turn in turns[qa_start:]:
        if turn.role == "operator":
            close()
        elif turn.role == "analyst":
            if answered:
                close()
            if asker is None:
                asker = turn
            pair.append(turn)
        elif turn.role == "ir":
            continue  # a moderator between answers and the operator belongs to no pair
        elif asker is not None:
            pair.append(turn)
            answered = True
    close()
    return _renumber(chunks)


def _split_long(turn: TranscriptTurn, text: str, offset: int) -> list[TranscriptChunk]:
    """One chunk per prepared-remarks turn; a very long turn is cut at paragraph boundaries."""
    start, end = turn.char_span
    body = text[start:end]
    if words_in(body) <= MAX_CHUNK_WORDS:
        return [_prepared(turn, start, end, body, 0)]
    pieces: list[TranscriptChunk] = []
    cursor, piece_start = start, start
    for number, line in enumerate(body.split("\n")):
        line_end = cursor + len(line)
        if number and words_in(text[piece_start:line_end]) > MAX_CHUNK_WORDS:
            piece_end = cursor - 1
            pieces.append(
                _prepared(turn, piece_start, piece_end, text[piece_start:piece_end], len(pieces))
            )
            piece_start = cursor
        cursor = line_end + 1
    pieces.append(_prepared(turn, piece_start, end, text[piece_start:end], len(pieces)))
    return pieces


def _prepared(turn: TranscriptTurn, start: int, end: int, body: str, cont: int) -> TranscriptChunk:
    return TranscriptChunk(
        chunk_id="pr-000",
        kind="prepared_remarks",
        speakers=(turn.speaker,),
        text=body,
        char_span=(start, end),
        words=words_in(body),
        continuation=cont,
    )


def _renumber(chunks: list[TranscriptChunk]) -> list[TranscriptChunk]:
    """Give prepared-remarks chunks stable ids in text order (``pr-001``...)."""
    out: list[TranscriptChunk] = []
    number = 0
    for chunk in chunks:
        if chunk.kind == "prepared_remarks":
            number += 1
            out.append(chunk.model_copy(update={"chunk_id": f"pr-{number:03d}"}))
        else:
            out.append(chunk)
    return out


@dataclass(frozen=True, slots=True)
class RawTranscript:
    """Transcript text as a source delivered it, before parsing.

    Args:
        text: The text, which may include page furniture the parser will trim.
        call_date: The call's date, when the source stated one.
        url: Where it came from (never carries a credential).
        label: Human name of the source.
        title: The page title, when the source was a web page.
        note: Anything the reader must know, e.g. that the page text was cut at a size cap.
    """

    text: str
    call_date: date | None
    url: str
    label: str
    title: str = ""
    note: str | None = None
