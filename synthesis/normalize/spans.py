"""Figures found in prose, each with the verbatim words and offsets that prove it (P27 req. 2).

An earnings call says "Revenue was $94.9 billion, up 6 percent". A figure extracted from it is
evidence only if a reader can open the document, go to the recorded offsets and read those same
words. So every candidate this module returns satisfies one invariant, tested on every extractor
path: ``document[start:end] == snippet`` and the figure's own text occurs inside ``snippet``. A
candidate that cannot satisfy it is not returned.

Two finders produce candidates:

* :func:`find_figures` - **rules**. Sentence by sentence, pair each figure that carries its own
  unit evidence (a currency mark, a scale word, a percent sign, a basis-point marker) with the
  nearest metric the registry recognises in the same sentence. Unit and scale come from the words;
  nothing is assumed. Cheap, deterministic, and unable to read what it was not built for.
* :func:`verify_proposal` - **language model**. A model may *propose* ``(quote, metric, amount)``;
  the proposal becomes a candidate only if the quote is found verbatim in the source, the amount
  occurs inside the quote, the metric is registered and the unit fits. The model contributes
  recall; it never contributes a fact the text does not contain.

What a figure's sentence says about *time* travels with the candidate (``period_cue``,
``forward_looking``): a forward-looking figure is a statement of intent, not a result, and a figure
with no quarter or year cue cannot be tied to a reporting period, so the extractor decides what to
do with those, not this module.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import Field

from ara.errors import DataQualityError
from ara.models.base import AraModel
from ara.models.enums import CURRENCY_UNITS, Scale, Unit
from ara.models.primitives import Quantity
from synthesis.normalize.config import NormalizationConfig
from synthesis.normalize.metric import MetricHit, MetricRegistry
from synthesis.normalize.unit import (
    ParsedAmount,
    ScaleResolution,
    find_amounts,
    parse_amount,
    resolve_scale,
    to_quantity,
)

__all__ = [
    "FigureCandidate",
    "FigureProposal",
    "FigureProposer",
    "FigureSkips",
    "find_figures",
    "passages",
    "sentence_spans",
    "trim_span",
    "verify_proposal",
]

PeriodCue = Literal["quarter", "annual"]
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[$A-Z0-9])|\s*[\u2022\u25aa\u25cf]\s*")
_FORWARD = re.compile(
    r"\b(expect(?:s|ed|ing)?|outlook|guidance|guide[sd]?|forecast(?:s|ed)?|anticipat\w+|"
    r"project(?:s|ed|ion)?|target(?:s|ed)?|plan(?:s|ned)? to|will be|should be|"
    r"would|could|might|we believe .{0,40} will)\b",
    re.I,
)
_QUARTER_CUE = re.compile(
    r"\b(?:first|second|third|fourth|1st|2nd|3rd|4th)[\s\-]+quarter\b|\bquarter\b|\bQ[1-4]\b", re.I
)
_ANNUAL_CUE = re.compile(
    r"\bfull[\s\-]+year\b|\bfiscal[\s\-]+year\b|\bfor the year\b|\bannual\b", re.I
)


@dataclass(frozen=True, slots=True)
class FigureCandidate:
    """One figure found in text, with the evidence that it is there."""

    metric: str
    gaap_basis: bool | None
    quantity: Quantity
    snippet: str
    start: int
    """Absolute offset of ``snippet`` in the document (the caller's ``offset`` already added)."""
    end: int
    amount_text: str
    forward_looking: bool
    period_cue: PeriodCue | None
    method: Literal["rules", "llm"]


@dataclass(slots=True)
class FigureSkips:
    """Why figures seen in text were not turned into candidates, by rejection code."""

    counts: dict[str, int]

    def add(self, code: str) -> None:
        """Count one skipped figure."""
        self.counts[code] = self.counts.get(code, 0) + 1


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """Split ``text`` into sentence ``(start, end)`` spans that index ``text`` exactly."""
    spans: list[tuple[int, int]] = []
    start = 0
    for match in _SENTENCE_END.finditer(text):
        spans.append((start, match.start()))
        start = match.end()
    spans.append((start, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def _window(text: str, lo: int, hi: int, limit: int) -> tuple[int, int]:
    """A slice of ``text`` of at most ``limit`` characters that contains ``text[lo:hi]``."""
    if hi - lo >= limit:
        return lo, hi
    spare = limit - (hi - lo)
    start, end = max(0, lo - spare // 2), min(len(text), hi + (spare - spare // 2))
    while start < lo and not text[start - 1 : start].isspace() and start > 0:
        start += 1
    while end > hi and end < len(text) and not text[end : end + 1].isspace():
        end -= 1
    return start, max(end, hi)


def passages(text: str, limit: int) -> list[tuple[int, int]]:
    """Group consecutive sentences into spans of at most ``limit`` characters.

    A sentence longer than ``limit`` is a span of its own. Spans index ``text`` exactly and are
    what a language model is shown one at a time, so no passage is cut mid-sentence.
    """
    groups: list[tuple[int, int]] = []
    for lo, hi in sentence_spans(text):
        if groups and hi - groups[-1][0] <= limit:
            groups[-1] = (groups[-1][0], hi)
        else:
            groups.append((lo, hi))
    return groups


def trim_span(text: str, lo: int, hi: int) -> tuple[int, int]:
    """Narrow ``text[lo:hi]`` so it neither starts nor ends with whitespace.

    A snippet is stored on a model that strips whitespace, so a span that includes it would
    no longer match its own snippet. Trimming first keeps ``text[start:end] == snippet``.
    """
    while lo < hi and text[lo].isspace():
        lo += 1
    while hi > lo and text[hi - 1].isspace():
        hi -= 1
    return lo, hi


def _cue(sentence: str, pattern: re.Pattern[str]) -> bool:
    return pattern.search(sentence) is not None


def _period_cue(sentence: str) -> PeriodCue | None:
    quarter, annual = _cue(sentence, _QUARTER_CUE), _cue(sentence, _ANNUAL_CUE)
    if quarter == annual:
        return None
    return "quarter" if quarter else "annual"


_WORD_BEFORE = re.compile(r"([A-Za-z0-9][A-Za-z0-9&'\u2019\-.]*)[\s,:;\u2022\-]*$")
_PERIOD_WORD = re.compile(
    r"^(?:first|second|third|fourth|1st|2nd|3rd|4th|q[1-4]|quarterly|annual|fiscal|"
    r"(?:first|second|third|fourth)-quarter|full-year|year-over-year|sequential)$"
)
_COMPARATIVE = re.compile(
    r"(?:\bfrom|\bversus|\bvs\.?|\bcompared\s+(?:to|with)|\bthan|\bunchanged\s+at)\s*$", re.I
)
_PRECEDING_GAP = re.compile(r"^\s*(?:(?:in|of|for|on)\s+)?(?:(?:total|net|our|the)\s+)?$", re.I)
#: A metric and the figure that follows it may be at most this many characters apart.
_MAX_GAP = 60


def _unit_fits(unit: Unit, amount: ParsedAmount) -> bool:
    if unit is Unit.RATIO:
        return amount.kind in {"percent", "basis_points"}
    if amount.kind != "currency":
        return False
    if unit is Unit.SHARES:
        return amount.currency is None
    if unit is Unit.PER_SHARE:
        return amount.currency is not None and not amount.scale_stated  # $1.08, not $180 million
    return amount.currency is not None


def _quantity(
    amount: ParsedAmount, unit: Unit, header: Scale | None, tolerance: float
) -> Quantity | str:
    """The canonical quantity, or the rejection code explaining why there is none."""
    resolution: ScaleResolution | None = None
    if unit in CURRENCY_UNITS or unit is Unit.SHARES:
        resolution = resolve_scale(amount, header=header, tolerance=tolerance)
        if not resolution.resolved and unit is Unit.PER_SHARE:
            resolution = ScaleResolution(1, "stated", "per-share amounts are in currency units")
        if not resolution.resolved:
            return "scale_unresolved"
    try:
        return to_quantity(amount, unit, resolution=resolution)
    except DataQualityError:
        return "unit_mismatch"


def _linked(gap: str, link_words: frozenset[str]) -> bool:
    """True when only linking words (and numbers such as a fiscal year) stand in ``gap``."""
    return all(
        token.isdigit() or token.lower() in link_words
        for token in re.findall(r"[A-Za-z]+|\d+", gap)
    )


def _pairs(
    sentence: str,
    hits: Sequence[MetricHit],
    amounts: Sequence[ParsedAmount],
    link_words: frozenset[str],
) -> list[tuple[MetricHit, ParsedAmount]]:
    """Pair each metric mention with the one figure that states it.

    Two shapes only. ``$4.8 billion in revenue`` - the figure just before the metric, joined by at
    most "in/of/for"; and ``revenue was $4.8 billion`` - the FIRST figure after the metric, within
    :data:`_MAX_GAP` characters and with no other metric between. A metric takes one figure and a
    figure serves one metric, so in "tax expense was $4.8 billion and $2.6 billion for the second
    quarter, and $7.9 billion for the first half" only $4.8 billion is paired: the others belong to
    other periods, and pairing them all with this quarter is exactly the error this prevents.
    """
    used: set[int] = set()
    done: set[int] = set()
    pairs: list[tuple[MetricHit, ParsedAmount]] = []
    for i, hit in enumerate(hits):
        before = [a for a in amounts if a.end <= hit.start and id(a) not in used]
        if before:
            amount = max(before, key=lambda a: a.end)
            between = [h for h in hits if amount.end <= h.start and h.end <= hit.start]
            if not between and _PRECEDING_GAP.match(sentence[amount.end : hit.start]):
                pairs.append((hit, amount))
                used.add(id(amount))
                done.add(i)
    for i, hit in enumerate(hits):
        if i in done:
            continue
        after = [a for a in amounts if a.start >= hit.end and id(a) not in used]
        if not after:
            continue
        amount = min(after, key=lambda a: a.start)
        other_metric = any(hit.end <= h.start < amount.start for h in hits if h is not hit)
        gap = sentence[hit.end : amount.start]
        if len(gap) <= _MAX_GAP and not other_metric and _linked(gap, link_words):
            pairs.append((hit, amount))
            used.add(id(amount))
    return pairs


def _scope_word(
    sentence: str, hit: MetricHit, config: NormalizationConfig, own: frozenset[str]
) -> bool:
    """True when the word before the metric names a part of the business, not the whole of it."""
    match = _WORD_BEFORE.search(sentence[: hit.start])
    if match is None:
        return False
    word = match.group(1).rstrip(".")
    if not word:
        return False
    bare = re.sub(r"(?:'s|\u2019s)$", "", word).lower()
    if bare in own or word.lower() in own:
        return False
    if bare in config.text.scope_words:
        return True
    if bare in config.text.generic_modifiers or _PERIOD_WORD.match(bare):
        return False
    return word[0].isupper() or any(c.isdigit() for c in word)


def find_figures(
    text: str,
    *,
    offset: int,
    registry: MetricRegistry,
    config: NormalizationConfig,
    header_scale: Scale | None = None,
    own_names: frozenset[str] = frozenset(),
    skips: FigureSkips | None = None,
) -> list[FigureCandidate]:
    """Find the metric-tagged, company-wide figures in ``text`` by rules.

    Args:
        text: The passage to read.
        offset: Where ``text`` begins in its document; added to every span so spans are absolute.
        registry: Resolves the metric mentioned next to each figure.
        config: Window, tolerance and scope-word policy.
        header_scale: A scale the document declared ("in millions"), for figures that state none.
        own_names: Lower-case names of the company the document is about ("nvidia"), which may
            precede a metric without scoping it ("NVIDIA's revenue").
        skips: Collects the reason each figure that was seen but not returned was skipped.
    """
    skipped = skips if skips is not None else FigureSkips({})
    found: list[FigureCandidate] = []
    for lo, hi in sentence_spans(text):
        sentence = text[lo:hi]
        amounts = find_amounts(sentence)
        if not amounts:
            continue
        links = frozenset(config.text.link_words)
        for hit, amount in _pairs(sentence, registry.find_in_text(sentence), amounts, links):
            if _COMPARATIVE.search(sentence[: amount.start]):
                skipped.add("comparative")
                continue
            if _scope_word(sentence, hit, config, own_names):
                skipped.add("scope_unclear")
                continue
            candidate = _candidate(text, lo, hi, amount, hit, config, header_scale, offset, skipped)
            if candidate is not None:
                found.append(candidate)
    return found


def _candidate(
    text: str,
    lo: int,
    hi: int,
    amount: ParsedAmount,
    hit: MetricHit,
    config: NormalizationConfig,
    header_scale: Scale | None,
    offset: int,
    skips: FigureSkips,
) -> FigureCandidate | None:
    lookup = hit.lookup
    if lookup.status != "matched" or lookup.metric is None:
        skips.add("ambiguous_metric")
        return None
    unit = lookup.metric.unit_kind
    if not _unit_fits(unit, amount):
        skips.add("unit_mismatch")
        return None
    quantity = _quantity(amount, unit, header_scale, config.units.scale_reference_tolerance)
    if isinstance(quantity, str):
        skips.add(quantity)
        return None
    sentence = text[lo:hi]
    first = min(hit.start, amount.start) + lo
    last = max(hit.end, amount.end) + lo
    limit = config.text.figure_window_chars
    s, e = (lo, hi) if hi - lo <= limit else _window(text, first, last, limit)
    if not (s <= first and last <= e):
        skips.add("unit_mismatch")  # the metric and figure are too far apart to share a snippet
        return None
    s, e = trim_span(text, s, e)
    return FigureCandidate(
        metric=lookup.metric.name,
        gaap_basis=lookup.gaap_basis,
        quantity=quantity,
        snippet=text[s:e],
        start=offset + s,
        end=offset + e,
        amount_text=amount.text,
        forward_looking=_cue(sentence, _FORWARD),
        period_cue=_period_cue(sentence),
        method="rules",
    )


# =================================================================== language-model proposals
class FigureProposal(AraModel):
    """What a model proposes: a quotation, the metric it states, and the figure's own text."""

    quote: str = Field(min_length=8, max_length=1000)
    metric: str = Field(min_length=2, max_length=120)
    amount: str = Field(min_length=1, max_length=60)


class FigureProposer(Protocol):
    """Anything that can read a passage and propose figures (a model behind an adapter)."""

    async def propose(self, text: str, *, max_figures: int) -> Sequence[FigureProposal]:
        """Return up to ``max_figures`` proposals about ``text``."""
        ...


def verify_proposal(
    text: str,
    proposal: FigureProposal,
    *,
    offset: int,
    registry: MetricRegistry,
    config: NormalizationConfig,
    header_scale: Scale | None = None,
) -> FigureCandidate | str:
    """Accept a proposal only if the source bears it out; otherwise return the rejection code.

    The quote must occur verbatim in ``text``; the amount must occur inside the quote and parse to
    the same value on its own; the metric must be registered and the unit must fit it. Whatever the
    model said, the candidate is built from the source's words.
    """
    start = text.find(proposal.quote)
    if start < 0:
        return "unverified_quote"
    amount = parse_amount(proposal.amount)
    if amount is None:
        return "unit_mismatch"
    inside = [
        a for a in find_amounts(proposal.quote) if a.value == amount.value and a.kind == amount.kind
    ]
    if not inside:
        return "unverified_quote"
    lookup = registry.resolve(proposal.metric)
    if lookup.status == "ambiguous":
        return "ambiguous_metric"
    if lookup.metric is None:
        return "unmapped_metric"
    unit = lookup.metric.unit_kind
    located = inside[0]
    if not _unit_fits(unit, located):
        return "unit_mismatch"
    quantity = _quantity(located, unit, header_scale, config.units.scale_reference_tolerance)
    if isinstance(quantity, str):
        return quantity
    limit = config.text.snippet_max_chars
    lo, hi = start, start + len(proposal.quote)
    if hi - lo > limit:
        lo, hi = _window(text, start + located.start, start + located.end, limit)
    lo, hi = trim_span(text, lo, hi)
    return FigureCandidate(
        metric=lookup.metric.name,
        gaap_basis=lookup.gaap_basis,
        quantity=quantity,
        snippet=text[lo:hi],
        start=offset + lo,
        end=offset + hi,
        amount_text=located.text,
        forward_looking=_cue(proposal.quote, _FORWARD),
        period_cue=_period_cue(proposal.quote),
        method="llm",
    )
