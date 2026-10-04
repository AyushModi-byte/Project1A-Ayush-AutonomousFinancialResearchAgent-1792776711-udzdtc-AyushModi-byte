"""Locate Items, individual risk factors and the segment note inside a parsed filing (T01).

Real filings defeat the obvious approach. A regex over the text for ``Item 1A`` finds the table of
contents first, then the cross-references in the prose, then — in some filings — a running page
header repeating "Item 1A" on every page of the section. What distinguishes the *heading* is not
what it says but what follows it, so this module collects every plausible heading, then lets the
evidence decide:

* A candidate must carry the item's own title ("Item 1A. Risk Factors"). A bare "Item 1A" is a
  running header or a table-of-contents cell, and accepting it would let the table of contents win.
* Of several candidates for one item, the one that governs the **longest span** is the heading; the
  table-of-contents entry governs a single row.
* The survivors must appear in the form's canonical order. The set that is out of order is dropped
  by weighted longest-increasing-subsequence, which keeps the headings that explain the most text.

Risk factors are then split on *formatting*: in every filing checked a risk factor opens with an
emphasised sentence that ends in a full stop, and the group headings above them ("Risks Related to
Our Operations") are emphasised too but never end in one. Where a filing has no usable emphasis the
splitter says so and returns the section whole rather than guess (``split_method``).

None of this invents text: every span is an offset into :attr:`ParsedDocument.text`, so a returned
chunk is always an exact substring of the filing the citation names.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from tools.sec_html import Block, ParsedDocument

__all__ = [
    "RiskFactor",
    "SectionSpan",
    "find_segment_note",
    "locate_sections",
    "split_risk_factors",
]

_ITEM_HEADING = re.compile(
    r"^item\s*(?P<item>\d{1,2}[A-C]?)\b(?P<more>(?:\s*,\s*\d{1,2}[A-C]?)*)[\s.:|\u2014\u2013-]*(?P<title>.*)$",
    re.I,
)
_PART_HEADING = re.compile(r"^part\s+(?P<part>iv|i{1,3})\b", re.I)
_NOTE_HEADING = re.compile(
    r"^note\s*(?P<number>\d{1,2})\b[\s.:|\u2014\u2013-]*(?P<title>.+)$", re.I
)
#: Some filings number notes without the word ("13. Segment and Geographic Information"). Only
#: trusted when the block is emphasised, because a numbered list item looks identical otherwise.
_BARE_NOTE_HEADING = re.compile(r"^(?P<number>\d{1,2})[.:]\s+(?P<title>[A-Z].+)$")

#: A title must contain one of these to be the heading of that item. Union across 10-K and 10-Q,
#: because the check exists to reject noise, not to tell the forms apart.
_TITLE_KEYWORDS: Final[dict[str, tuple[str, ...]]] = {
    "1": ("business", "financial statements", "legal proceedings"),
    "1A": ("risk factor",),
    "1B": ("unresolved",),
    "1C": ("cybersecurity",),
    "2": ("propert", "management", "unregistered"),
    "3": ("legal", "quantitative", "defaults"),
    "4": ("mine safety", "controls"),
    "5": ("market for", "other information"),
    "6": ("reserved", "selected", "exhibit"),
    "7": ("management",),
    "7A": ("quantitative",),
    "8": ("financial statements",),
    "9": ("changes in", "disagreements"),
    "9A": ("controls",),
    "9B": ("other information",),
    "9C": ("disclosure regarding foreign",),
    "10": ("directors",),
    "11": ("executive compensation",),
    "12": ("security ownership",),
    "13": ("certain relationships",),
    "14": ("principal account",),
    "15": ("exhibit",),
    "16": ("form 10-k summary", "summary"),
}

_KEYS_10K: Final[dict[str, str]] = {
    "1": "business",
    "1A": "risk_factors",
    "1B": "unresolved_staff_comments",
    "1C": "cybersecurity",
    "2": "properties",
    "3": "legal_proceedings",
    "4": "mine_safety",
    "5": "market_for_equity",
    "6": "reserved",
    "7": "mdna",
    "7A": "market_risk",
    "8": "financial_statements",
    "9": "accountant_changes",
    "9A": "controls",
    "9B": "other_information",
    "9C": "foreign_jurisdictions",
    "10": "directors",
    "11": "executive_compensation",
    "12": "security_ownership",
    "13": "relationships",
    "14": "accountant_fees",
    "15": "exhibits",
    "16": "form_summary",
}
_KEYS_10Q: Final[dict[tuple[str, str], str]] = {
    ("I", "1"): "financial_statements",
    ("I", "2"): "mdna",
    ("I", "3"): "market_risk",
    ("I", "4"): "controls",
    ("II", "1"): "legal_proceedings",
    ("II", "1A"): "risk_factors",
    ("II", "2"): "unregistered_sales",
    ("II", "3"): "defaults",
    ("II", "4"): "mine_safety",
    ("II", "5"): "other_information",
    ("II", "6"): "exhibits",
}
_PART_RANK: Final[dict[str, int]] = {"": 0, "I": 1, "II": 2, "III": 3, "IV": 4}

#: Phrases that mark the preamble to the risk factors rather than a risk factor.
_RF_PREAMBLE = re.compile(
    r"should carefully consider|following risk factors|described below|risk factors? summary"
    r"|summary of (?:the )?(?:principal )?risk|investing in our .{0,40}involves",
    re.I,
)
_RF_HEADING_ONLY = re.compile(r"^risk factors?(?: summary)?$", re.I)
_CATEGORY_WORD = re.compile(r"\brisks?\b", re.I)
_SENTENCE_END = re.compile(r"[.?!][\"'\u201d\u2019)]?$")

#: How emphasised a block must be to count as a headline.
_EMPHASIS_THRESHOLD: Final[float] = 0.8
_RF_TITLE_LEN: Final[tuple[int, int]] = (20, 700)
_CATEGORY_MAX_LEN: Final[int] = 160
#: A bold opening sentence counts as a headline only if it is long enough to be one.
_LEAD_MIN_LEN: Final[int] = 40
_LEAD_MIN_WORDS: Final[int] = 6


@dataclass(frozen=True, slots=True)
class SectionSpan:
    """A located Item of a filing.

    Args:
        key: Stable semantic name (``risk_factors``, ``mdna``…), or ``item_<id>`` for an Item with
            no semantic name.
        item: The filing's own identifier — ``1A`` for a 10-K, ``II.1A`` for a 10-Q.
        title: The heading as printed, normalised.
        first_block: Index of the heading block in :attr:`ParsedDocument.blocks`.
        end_block: Index one past the section's last block.
        start: Offset of the heading in :attr:`ParsedDocument.text`.
        end: Offset one past the section's last character.
    """

    key: str
    item: str
    title: str
    first_block: int
    end_block: int
    start: int
    end: int

    @property
    def length(self) -> int:
        """Return the section's length in characters."""
        return self.end - self.start


@dataclass(frozen=True, slots=True)
class RiskFactor:
    """One risk factor: its headline, the group it sits under, and where it is in the text."""

    title: str
    category: str | None
    start: int
    end: int
    first_block: int


@dataclass(frozen=True, slots=True)
class _Candidate:
    """A plausible Item heading, before the longest-span rule picks among them."""

    block: int
    part: str
    item: str
    title: str


# =========================================================================== items
def locate_sections(doc: ParsedDocument, form: str) -> tuple[SectionSpan, ...]:
    """Return the Items found in ``doc``, in document order.

    Args:
        doc: The flattened filing.
        form: ``10-K`` or ``10-Q``. A 10-Q numbers Items per Part, so its identifiers carry the Part
            (``II.1A``); for any other form the Items are located but not given semantic names.

    Returns:
        Possibly empty: a filing whose headings cannot be recognised yields no sections, and the
        caller reports that as a parse failure instead of an empty filing.
    """
    candidates = _collect_candidates(doc, per_part=form == "10-Q")
    chosen = _choose(candidates, doc)
    spans: list[SectionSpan] = []
    for position, cand in enumerate(chosen):
        end_block = chosen[position + 1].block if position + 1 < len(chosen) else len(doc.blocks)
        start = doc.blocks[cand.block].start
        end = doc.blocks[end_block - 1].end
        spans.append(
            SectionSpan(
                key=_semantic_key(form, cand),
                item=f"{cand.part}.{cand.item}" if cand.part else cand.item,
                title=cand.title,
                first_block=cand.block,
                end_block=end_block,
                start=start,
                end=end,
            )
        )
    return tuple(spans)


def _collect_candidates(doc: ParsedDocument, *, per_part: bool) -> list[_Candidate]:
    """Gather every block that looks like an Item heading *and* carries that Item's title."""
    candidates: list[_Candidate] = []
    part = ""
    blocks = doc.blocks
    for index, block in enumerate(blocks):
        text = block.text.replace(" | ", " ").strip()
        if len(text) > 220:
            continue
        part_match = _PART_HEADING.match(text)
        if part_match and len(text) < 120:
            part = part_match.group("part").upper()
            continue
        match = _ITEM_HEADING.match(text)
        if not match:
            continue
        item = match.group("item").upper()
        title = match.group("title").strip(" .:-\u2014\u2013")
        # "Item 1A." in one cell and "Risk Factors" in the next: take the next block as the title,
        # but only when it is short and actually names this item.
        if (not title or match.group("more")) and index + 1 < len(blocks):
            following = blocks[index + 1].text.replace(" | ", " ").strip()
            if (
                len(following) < 150
                and not _ITEM_HEADING.match(following)
                and _title_fits(item, following)
            ):
                title = following
        if title and _title_fits(item, title):
            candidates.append(
                _Candidate(block=index, part=part if per_part else "", item=item, title=title)
            )
    return candidates


def _title_fits(item: str, title: str) -> bool:
    """Return True when ``title`` *opens with* a keyword belonging to ``item``.

    Anchored at the start on purpose: a cross-reference sentence that merely mentions "risk factors"
    must not pass for the heading of Item 1A.
    """
    keywords = _TITLE_KEYWORDS.get(item)
    if keywords is None:
        return bool(title)
    lowered = title.lower().lstrip("[( ")
    return any(lowered.startswith(word) for word in keywords)


def _order_key(cand: _Candidate) -> tuple[int, int, str]:
    """Sort key giving the canonical Part → Item order, with ``1A`` after ``1``."""
    digits = re.match(r"\d+", cand.item)
    number = int(digits.group()) if digits else 0
    return (_PART_RANK.get(cand.part, 9), number, cand.item)


def _choose(candidates: list[_Candidate], doc: ParsedDocument) -> list[_Candidate]:
    """Pick one heading per Item by longest governed span, then enforce canonical order."""
    if not candidates:
        return []
    total = len(doc.blocks)
    spans: list[int] = []
    for position, cand in enumerate(candidates):
        following = next(
            (
                other.block
                for other in candidates[position + 1 :]
                if (other.part, other.item) != (cand.part, cand.item)
            ),
            total,
        )
        spans.append(following - cand.block)

    best: dict[tuple[str, str], int] = {}
    for position, cand in enumerate(candidates):
        key = (cand.part, cand.item)
        if key not in best or spans[position] > spans[best[key]]:
            best[key] = position
    survivors = sorted(best.values())

    # Weighted longest increasing subsequence over canonical order: O(n^2) on at most ~25 items.
    count = len(survivors)
    score = [spans[survivors[i]] for i in range(count)]
    previous = [-1] * count
    for i in range(count):
        for j in range(i):
            in_order = _order_key(candidates[survivors[j]]) < _order_key(candidates[survivors[i]])
            if in_order and score[j] + spans[survivors[i]] > score[i]:
                score[i] = score[j] + spans[survivors[i]]
                previous[i] = j
    tail = max(range(count), key=lambda i: score[i])
    ordered: list[int] = []
    while tail != -1:
        ordered.append(survivors[tail])
        tail = previous[tail]
    return [candidates[i] for i in reversed(ordered)]


def _semantic_key(form: str, cand: _Candidate) -> str:
    """Return the stable name for an Item, falling back to ``item_<id>``."""
    if form == "10-K":
        return _KEYS_10K.get(cand.item, f"item_{cand.item.lower()}")
    if form == "10-Q":
        return _KEYS_10Q.get(
            (cand.part, cand.item), f"part{cand.part.lower()}_item_{cand.item.lower()}"
        )
    return f"item_{cand.item.lower()}"


# =========================================================================== risk factors
def split_risk_factors(doc: ParsedDocument, section: SectionSpan) -> tuple[RiskFactor, ...]:
    """Split an Item 1A section into its individual risk factors.

    Returns an empty tuple when the section has no usable emphasis, which the caller must treat as
    "could not split" and say so — an empty tuple is *not* "no risk factors".
    """
    headings: list[tuple[int, str, bool]] = []  # (block index, text, is_category)
    for index in range(section.first_block + 1, section.end_block):
        block = doc.blocks[index]
        kind, title = _classify_heading(block)
        if kind is not None:
            headings.append((index, title, kind == "category"))

    factors: list[RiskFactor] = []
    category: str | None = None
    for position, (index, text, is_category) in enumerate(headings):
        if is_category:
            category = text
            continue
        end_block = next((idx for idx, _, _ in headings[position + 1 :]), section.end_block)
        factors.append(
            RiskFactor(
                title=text,
                category=category,
                start=doc.blocks[index].start,
                end=doc.blocks[end_block - 1].end,
                first_block=index,
            )
        )
    return tuple(factors)


def _classify_heading(block: Block) -> tuple[str | None, str]:
    """Classify a block inside Item 1A as a risk-factor headline, a group heading, or neither.

    Returns:
        ``("risk" | "category" | None, headline text)``. The headline is the whole block when the
        block is emphasised throughout, or just its opening sentence when only that is.
    """
    text = block.text
    if " | " in text or _RF_HEADING_ONLY.match(text) or _ITEM_HEADING.match(text):
        return None, text
    if block.emphasis >= _EMPHASIS_THRESHOLD:
        if _SENTENCE_END.search(text):
            low, high = _RF_TITLE_LEN
            fits = low <= len(text) <= high and not _RF_PREAMBLE.search(text)
            return ("risk" if fits else None), text
        if len(text) <= _CATEGORY_MAX_LEN and _CATEGORY_WORD.search(text):
            return "category", text
        return None, text
    lead = text[: block.lead_emphasis].strip()
    if (
        len(lead) >= _LEAD_MIN_LEN
        and len(lead.split()) >= _LEAD_MIN_WORDS
        and len(lead) < len(text)
        and _SENTENCE_END.search(lead)
        and not _RF_PREAMBLE.search(lead)
    ):
        return "risk", lead
    return None, text


# =========================================================================== notes
def find_segment_note(
    doc: ParsedDocument, regions: Sequence[SectionSpan | None] = ()
) -> SectionSpan | None:
    """Locate the segment note, or None when the filing has no recognisable one.

    Notes are numbered headings ("Note 13 — Segment Information and Geographic Data"); the segment
    note is the one whose title mentions segments. As with Items, the candidate governing the
    longest span wins, which discards a stray cross-reference that happens to start a block.

    Args:
        doc: The flattened filing.
        regions: Where to look, in order — normally Item 8, then Item 15, because some filers
            (NVIDIA) answer Item 8 with a pointer and print the statements and their notes under
            Item 15. The whole document is the last resort.
    """
    for region in regions:
        if region is None:
            continue
        found = _segment_note_within(doc, region.first_block, region.end_block)
        if found is not None:
            return found
    return _segment_note_within(doc, 0, len(doc.blocks))


def _segment_note_within(doc: ParsedDocument, first: int, last: int) -> SectionSpan | None:
    """Find the segment note among the blocks ``[first, last)``."""
    notes: list[tuple[int, int, str]] = []
    for index in range(first, last):
        block = doc.blocks[index]
        if " | " in block.text or len(block.text) > 160:
            continue
        match = _NOTE_HEADING.match(block.text)
        if match is None and block.emphasis >= _EMPHASIS_THRESHOLD:
            match = _BARE_NOTE_HEADING.match(block.text)
        if match:
            notes.append((index, int(match.group("number")), block.text))

    best: tuple[int, int, str] | None = None
    best_span = 0
    for position, (index, number, title) in enumerate(notes):
        if "segment" not in title.lower():
            continue
        following = next((other for other, num, _ in notes[position + 1 :] if num != number), last)
        if following - index > best_span:
            best, best_span = (index, following, title), following - index
    if best is None:
        return None
    index, following, title = best
    return SectionSpan(
        key="segment_note",
        item="note",
        title=title,
        first_block=index,
        end_block=following,
        start=doc.blocks[index].start,
        end=doc.blocks[following - 1].end,
    )
