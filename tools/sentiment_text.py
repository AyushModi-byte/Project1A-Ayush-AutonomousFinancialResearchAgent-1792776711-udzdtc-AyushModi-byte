"""Text rules for ``news_sentiment`` (T05): language, syndicated duplicates, lead paragraph.

Everything here is deterministic and dependency-free. The language test is a **stop-word
heuristic**,
not a classifier: it answers "is this clearly not English?" and says *unknown* when the text is too
short to tell - a six-word headline carries almost no stop-words, and dropping it would be a guess.
Only text that is confidently non-English is removed; unknown is kept and scored.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

__all__ = [
    "Candidate",
    "dedupe",
    "detect_language",
    "find_quote",
    "lead_paragraph",
    "title_key",
]

Language = Literal["english", "non_english", "unknown"]

_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)
_MIN_TOKENS: Final[int] = 8
_ENGLISH: Final[frozenset[str]] = frozenset(
    [
        "the",
        "of",
        "and",
        "to",
        "in",
        "is",
        "that",
        "for",
        "it",
        "as",
        "with",
        "was",
        "on",
        "are",
        "by",
        "this",
        "be",
        "at",
        "from",
        "or",
        "an",
        "has",
        "have",
        "had",
        "will",
        "its",
        "but",
        "not",
        "their",
        "which",
        "after",
        "said",
        "they",
        "more",
        "also",
        "than",
        "over",
        "about",
        "into",
        "new",
        "been",
        "were",
        "up",
        "out",
        "who",
        "would",
        "could",
        "may",
        "can",
        "his",
        "her",
        "we",
        "our",
        "us",
        "shares",
    ]
)
#: Distinctive function words of the languages most likely to appear in a finance feed. Words
#: shared with English (``die``, ``was``, ``in``, ``on``) are left out so they cannot vote.
_FOREIGN: Final[dict[str, frozenset[str]]] = {
    "fr": frozenset(
        [
            "le",
            "la",
            "les",
            "des",
            "du",
            "une",
            "est",
            "et",
            "que",
            "pour",
            "dans",
            "sur",
            "au",
            "aux",
            "avec",
            "ses",
            "sont",
            "par",
        ]
    ),
    "de": frozenset(
        [
            "der",
            "das",
            "und",
            "ist",
            "nicht",
            "mit",
            "für",
            "auf",
            "ein",
            "eine",
            "von",
            "zu",
            "den",
            "im",
            "sich",
            "auch",
            "dem",
        ]
    ),
    "es": frozenset(
        [
            "el",
            "los",
            "las",
            "del",
            "una",
            "que",
            "por",
            "con",
            "para",
            "es",
            "en",
            "un",
            "se",
            "su",
            "al",
            "como",
            "más",
        ]
    ),
    "it": frozenset(
        [
            "il",
            "lo",
            "gli",
            "che",
            "per",
            "con",
            "non",
            "una",
            "del",
            "della",
            "di",
            "sono",
            "nel",
            "anche",
            "più",
        ]
    ),
    "pt": frozenset(
        [
            "os",
            "as",
            "dos",
            "uma",
            "não",
            "com",
            "para",
            "em",
            "um",
            "se",
            "seu",
            "mais",
            "foi",
            "pela",
            "pelo",
            "são",
        ]
    ),
}
_NON_LATIN_SHARE: Final[float] = 0.30
_ENGLISH_FLOOR: Final[float] = 0.08
_FOREIGN_SHARE: Final[float] = 0.15


def detect_language(text: str) -> Language:
    """Return ``non_english`` only when confident, ``english`` when plainly so, else ``unknown``."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return "unknown"
    if sum(1 for c in letters if ord(c) > 0x24F) / len(letters) >= _NON_LATIN_SHARE:
        return "non_english"
    tokens = [t.lower() for t in _TOKEN.findall(text)]
    if len(tokens) < _MIN_TOKENS:
        return "unknown"
    english = sum(1 for t in tokens if t in _ENGLISH) / len(tokens)
    foreign = max(sum(1 for t in tokens if t in words) / len(tokens) for words in _FOREIGN.values())
    if english < _ENGLISH_FLOOR or (foreign >= _FOREIGN_SHARE and foreign > english):
        return "non_english"
    return "english"


# ================================================================================ duplicates
_DASHES = "-|" + chr(0x2013) + chr(0x2014)  # hyphen, pipe, en dash, em dash
_SUFFIX = re.compile(rf"\s+[{_DASHES}]\s+[^{_DASHES}]{{1,40}}$")
_WORD = re.compile(r"[a-z0-9]+")
_TITLE_JACCARD: Final[float] = 0.8
_SNIPPET_JACCARD: Final[float] = 0.8
_SHINGLE: Final[int] = 5
_MIN_TITLE_TOKENS: Final[int] = 4
_MIN_SNIPPET_TOKENS: Final[int] = 20


@dataclass(frozen=True, slots=True)
class Candidate:
    """What the de-duplicator needs of an article."""

    index: int
    title: str
    snippet: str
    tier: int
    publisher: str


def title_key(title: str) -> tuple[str, ...]:
    """Normalise a headline: drop a trailing ``- Publisher``, case and punctuation."""
    stripped = _SUFFIX.sub("", title.strip())
    return tuple(_WORD.findall(stripped.lower()))


def _jaccard(a: frozenset[object], b: frozenset[object]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _shingles(text: str) -> frozenset[object]:
    words = _WORD.findall(text.lower())
    if len(words) < _MIN_SNIPPET_TOKENS:
        return frozenset()
    return frozenset(tuple(words[i : i + _SHINGLE]) for i in range(len(words) - _SHINGLE + 1))


def _same_story(a: Candidate, b: Candidate) -> bool:
    ka, kb = title_key(a.title), title_key(b.title)
    long_enough = len(ka) >= _MIN_TITLE_TOKENS and len(kb) >= _MIN_TITLE_TOKENS
    if long_enough and (ka == kb or _jaccard(frozenset(ka), frozenset(kb)) >= _TITLE_JACCARD):
        return True
    return _jaccard(_shingles(a.snippet), _shingles(b.snippet)) >= _SNIPPET_JACCARD


def dedupe(candidates: Sequence[Candidate]) -> tuple[list[int], dict[int, int]]:
    """Collapse syndicated copies of one story into one article.

    A wire story runs on many sites under near-identical headlines; counting each as an
    independent article would weight one opinion many times. Stories are matched on the
    normalised headline (equal, or token-set Jaccard >= 0.8) or on 5-word-shingle overlap of the
    snippet (>= 0.8, only for snippets of 20+ words). The copy kept is the best source tier, then
    the earliest in search order.

    Returns:
        ``(kept, copies)``: indices of the survivors in their original order, and for each
        survivor how many duplicates it absorbed.
    """
    order = sorted(candidates, key=lambda c: (c.tier, c.index))
    groups: list[list[Candidate]] = []
    for candidate in order:
        for group in groups:
            if _same_story(group[0], candidate):
                group.append(candidate)
                break
        else:
            groups.append([candidate])
    kept = sorted(group[0].index for group in groups)
    copies = {group[0].index: len(group) - 1 for group in groups}
    return kept, copies


# ===================================================================================== lead
_BOILERPLATE = re.compile(
    r"^(by|published|updated|posted|photo|image|advertisement|share|listen|read more|sign up|"
    r"subscribe|related|click|follow|this post may|\(photo|\(reuters\)|\(ap\))\b",
    re.IGNORECASE,
)
_LEAD_MIN_WORDS: Final[int] = 12
_LEAD_MAX_CHARS: Final[int] = 500


def lead_paragraph(text: str, *, title: str | None = None) -> tuple[str, tuple[int, int]] | None:
    """Return the first real paragraph of an article and its offsets in ``text``.

    A paragraph is a non-empty line (the page extractor puts block elements on their own lines).
    Skipped: bylines, datelines, photo credits and calls to action, anything under 12 words, and
    (given ``title``) a line that merely repeats the headline - pages often open with their H1.
    A long paragraph is cut at the last sentence end inside 500 characters, or at 500.
    """
    headline = frozenset(title_key(title)) if title else frozenset()
    position = 0
    for raw in text.splitlines(keepends=True):
        start = position + len(raw) - len(raw.lstrip())
        position += len(raw)
        line = raw.strip()
        if not line or _BOILERPLATE.match(line) or len(line.split()) < _LEAD_MIN_WORDS:
            continue
        if headline and _jaccard(frozenset(title_key(line)), headline) >= _TITLE_JACCARD:
            continue
        end = start + len(line)
        if len(line) > _LEAD_MAX_CHARS:
            window = line[:_LEAD_MAX_CHARS]
            cut = max(window.rfind(". "), window.rfind("? "), window.rfind("! "))
            end = start + (cut + 1 if cut > _LEAD_MAX_CHARS // 3 else _LEAD_MAX_CHARS)
        return text[start:end], (start, end)
    return None


# ==================================================================================== quotes
def find_quote(text: str, quote: str) -> tuple[int, int] | None:
    """Locate ``quote`` in ``text`` verbatim, tolerating only differences in whitespace runs."""
    words = quote.split()
    if not words:
        return None
    match = re.search(r"\s+".join(re.escape(w) for w in words), text)
    return (match.start(), match.end()) if match else None
