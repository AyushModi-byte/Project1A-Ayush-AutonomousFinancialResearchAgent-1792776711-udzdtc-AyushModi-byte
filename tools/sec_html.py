"""EDGAR filing HTML → text blocks that remember how they were emphasised (T01, Blueprint §6).

A 10-K is megabytes of inline-XBRL HTML whose structure lives in *formatting*, not in tags: a
risk-factor headline is an ordinary ``<div>`` whose ``<span>`` happens to be bold or italic, and
there is no ``<h2>`` anywhere. So the converter does two jobs at once — it flattens the markup into
clean text blocks, and it records for each block what fraction of its characters were emphasised,
because that fraction is the only reliable signal the section parser (:mod:`tools.sec_sections`) has
for telling a headline from the paragraph beneath it.

Deliberately standard library only. ``html.parser`` is slower than ``lxml`` but a 9 MB filing parses
in a few seconds, the parse runs once per filing and is cached, and a new dependency would buy no
capability this module needs (CLAUDE.md §2 "no unnecessary dependencies"; ADR-027).

Everything is deterministic: the same bytes always produce the same text, and the same offsets.
That is what lets a citation's ``char_span`` be re-checked later against a re-fetched filing —
``PARSER_VERSION`` is recorded beside every span, because a change to this module's output *would*
silently shift them (the version is bumped in the same commit as any such change).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Final

__all__ = [
    "PARSER_VERSION",
    "Block",
    "ParsedDocument",
    "decode_html",
    "html_to_document",
]

#: Bumped whenever the output text or its offsets could change for the same input bytes.
PARSER_VERSION: Final[str] = "1"

#: Elements that start and end a paragraph of text.
_BLOCK_TAGS: Final[frozenset[str]] = frozenset(
    [
        "p",
        "div",
        "br",
        "li",
        "ul",
        "ol",
        "table",
        "tr",
        "section",
        "body",
        "hr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "pre",
    ]
)
#: Elements with no end tag, which must never be pushed on the open-element stack.
_VOID_TAGS: Final[frozenset[str]] = frozenset(
    {"br", "hr", "img", "meta", "link", "input", "col", "area", "base", "wbr", "param", "source"}
)
#: Elements whose content is not document text.
_SKIPPED_TAGS: Final[frozenset[str]] = frozenset({"script", "style", "head", "title", "noscript"})
#: Cell separators inside a table row, so a row survives as one readable line.
_CELL_TAGS: Final[frozenset[str]] = frozenset({"td", "th"})

_BOLD_STYLE = re.compile(r"font-weight:(?:bold|bolder|[6-9]00)")
_ITALIC_STYLE = re.compile(r"font-style:italic")
_HIDDEN_STYLE = re.compile(r"display:none")
_WHITESPACE = re.compile(r"\s+")
#: Blocks that are pure page furniture, not content: the "Table of Contents" back-link repeated on
#: every page of many filings, and bare page numbers outside a table.
_NOISE_BLOCK = re.compile(r"^(?:table of contents|\d{1,3}|-\s*\d{1,3}\s*-|page \d{1,3})$", re.I)

_META_CHARSET = re.compile(rb"<meta[^>]+charset=[\"']?\s*([A-Za-z0-9_\-]+)", re.I)
_XML_ENCODING = re.compile(rb"^<\?xml[^>]+encoding=[\"']([A-Za-z0-9_\-]+)", re.I)


@dataclass(frozen=True, slots=True)
class Block:
    """One paragraph (or table row) of document text.

    Args:
        text: Whitespace-normalised text.
        emphasis: Fraction of the block's non-space characters that were bold or italic, 0..1.
        in_table: Whether the block is a table row, which the section parser must not mistake for
            a heading.
        start: Character offset of ``text`` within :attr:`ParsedDocument.text`.
        lead_emphasis: Length of the emphasised run the block *opens* with. Some filings print a
            risk-factor headline as a bold first sentence inside an ordinary paragraph, so the
            block as a whole is barely emphasised while its opening sentence is the headline.
    """

    text: str
    emphasis: float
    in_table: bool
    start: int
    lead_emphasis: int = 0

    @property
    def end(self) -> int:
        """Return the offset one past this block's last character."""
        return self.start + len(self.text)


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """A filing flattened to text, with block boundaries and emphasis retained.

    ``text`` is the blocks joined by single newlines; every ``char_span`` ARA-1 reports is an offset
    into it, so the span and the text it indexes always travel together.
    """

    blocks: tuple[Block, ...]
    text: str


def _normalise(raw: str) -> str:
    """Collapse whitespace and stray cell separators the same way for a block and its lead-in."""
    text = _WHITESPACE.sub(" ", raw.replace("\xa0", " ")).strip(" |")
    return re.sub(r"(?: \| )+", " | ", text)


def _leading_emphasised(runs: list[tuple[str, bool]]) -> list[str]:
    """Return the emphasised runs a block opens with, stopping at the first plain one."""
    lead: list[str] = []
    for text, emphasised in runs:
        if emphasised:
            lead.append(text)
        elif text.strip():
            break
    return lead


def decode_html(raw: bytes, *, declared: str | None = None) -> str:
    """Decode a filing's bytes, trusting declarations over guesses.

    EDGAR documents are not uniformly UTF-8: older and some current filings are Windows-1252 with
    typographic apostrophes as single bytes, and decoding those as UTF-8 with replacement yields
    ``Management�s`` in a heading — which then fails every title match. The order is the HTTP
    ``charset``, then the document's own ``<meta>``/XML declaration, then strict UTF-8, then
    Windows-1252 (which maps all 256 byte values, so it cannot fail).

    Args:
        raw: The response body.
        declared: Charset from the ``Content-Type`` header, when there was one.
    """
    head = raw[:4096]
    candidates: list[str] = []
    if declared:
        candidates.append(declared)
    for pattern in (_META_CHARSET, _XML_ENCODING):
        found = pattern.search(head)
        if found:
            candidates.append(found.group(1).decode("ascii", "replace"))
    candidates.append("utf-8")
    for encoding in candidates:
        try:
            return raw.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("cp1252", errors="replace")


class _Collector(HTMLParser):
    """Streams parser events into :class:`Block` fragments."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        # (tag, hides content, is emphasised) for every currently open element.
        self._stack: list[tuple[str, bool, bool]] = []
        self._skip = 0
        self._table_depth = 0
        self._runs: list[tuple[str, bool]] = []
        self.fragments: list[tuple[str, float, bool, int]] = []

    # --------------------------------------------------------------- parser events
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open an element: flush at block boundaries, track emphasis and hidden content."""
        style = (dict(attrs).get("style") or "").lower().replace(" ", "")
        hidden = bool(_HIDDEN_STYLE.search(style)) or tag == "ix:header"
        emphasised = (
            tag in {"b", "strong", "i", "em"}
            or bool(_BOLD_STYLE.search(style))
            or bool(_ITALIC_STYLE.search(style))
        )
        if tag == "table":
            self._flush()
            self._table_depth += 1
        elif tag == "tr":
            self._flush()
        elif tag in _CELL_TAGS:
            self._runs.append((" | ", False))
        elif tag in _BLOCK_TAGS and self._table_depth == 0:
            self._flush()
        elif tag in _BLOCK_TAGS:
            self._runs.append((" ", False))
        if tag in _VOID_TAGS:
            return
        self._stack.append((tag, hidden or tag in _SKIPPED_TAGS, emphasised))
        if hidden or tag in _SKIPPED_TAGS:
            self._skip += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Handle ``<br/>``-style tags without leaving anything open."""
        self.handle_starttag(tag, attrs)
        if tag not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        """Close an element, tolerating the unbalanced markup real filings contain."""
        if tag in {"table", "tr"} or (tag in _BLOCK_TAGS and self._table_depth == 0):
            self._flush()
        if tag == "table" and self._table_depth:
            self._table_depth -= 1
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                self._skip -= sum(1 for _, hides, _ in self._stack[index:] if hides)
                del self._stack[index:]
                break

    def handle_data(self, data: str) -> None:
        """Record visible text together with whether it sits inside an emphasised element."""
        if self._skip or not data:
            return
        self._runs.append((data, any(emph for _, _, emph in self._stack)))

    # --------------------------------------------------------------- assembly
    def _flush(self) -> None:
        """Turn the buffered runs into one block, discarding blocks with no text."""
        runs, self._runs = self._runs, []
        raw = "".join(text for text, _ in runs)
        text = _normalise(raw)
        if not text:
            return
        total = sum(len(_WHITESPACE.sub("", run)) for run, _ in runs)
        emphasised = sum(len(_WHITESPACE.sub("", run)) for run, emph in runs if emph)
        lead = _normalise("".join(_leading_emphasised(runs)))
        self.fragments.append(
            (
                text,
                emphasised / total if total else 0.0,
                self._table_depth > 0,
                len(lead) if text.startswith(lead) else 0,
            )
        )

    def finish(self) -> None:
        """Flush whatever remains after the last tag."""
        self._flush()


def html_to_document(html: str) -> ParsedDocument:
    """Flatten ``html`` into a :class:`ParsedDocument`.

    Hidden inline-XBRL header content, scripts and styles are dropped; table rows become one block
    with cells joined by `` | ``; page furniture is filtered out. Never raises on malformed markup —
    :class:`html.parser.HTMLParser` is tolerant, and a filing that produces *no* text is reported by
    the caller as a parse failure rather than treated as an empty filing.
    """
    collector = _Collector()
    collector.feed(html)
    collector.close()
    collector.finish()

    blocks: list[Block] = []
    offset = 0
    for text, emphasis, in_table, lead in collector.fragments:
        if not in_table and _NOISE_BLOCK.match(text):
            continue
        blocks.append(
            Block(
                text=text,
                emphasis=round(emphasis, 3),
                in_table=in_table,
                start=offset,
                lead_emphasis=lead,
            )
        )
        offset += len(text) + 1
    return ParsedDocument(blocks=tuple(blocks), text="\n".join(block.text for block in blocks))
