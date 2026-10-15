"""Qualitative (stance) conflict detection (P28; PRD §35 "textual/sentiment conflicts").

Two sources take opposite positions on the same subject at about the same time. Two ways to learn a
record's stance, both restricted to what the evidence itself says:

* **Sentiment records** carry a signed score from the sentiment tool; the stance is its sign when
  the score lies outside the neutral band. No model is involved.
* **Text records** (transcripts, releases, news, web pages) go to a :class:`StanceClassifier`, a
  language model used as a *proposer*. A proposal is kept only if it names a record that was sent,
  uses a defined label, and quotes a span that occurs **verbatim** in that record's text. A model
  cannot invent a position the passage does not contain; it can only point at words that are there.

A conflict needs one positive and one negative record whose dates lie within the window; opposing
views months apart are a change of mind (temporal), not a disagreement. With no classifier wired the
text path is skipped and the result's ``notes`` say so, because a silent skip would read as "no
stance conflicts found".
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime
from hashlib import sha256
from typing import Literal, Protocol

from ara.errors import AraError
from ara.models.base import AraModel
from ara.models.enums import ConflictCause, ConflictKind, EvidenceKind
from ara.models.evidence import Evidence
from ara.models.synthesis import Conflict
from synthesis.conflict_config import StanceConfig

__all__ = [
    "Stance",
    "StanceClassifier",
    "StanceProposal",
    "classify_stances",
    "detect_stance_conflicts",
    "verify_stance",
]

Stance = Literal["positive", "negative", "neutral"]


class StanceProposal(AraModel):
    """What a classifier says about one passage."""

    evidence_id: str
    stance: Stance
    quote: str


class StanceClassifier(Protocol):
    """Classify passages about one entity and topic (``agent.stance_llm`` provides the model)."""

    async def classify(
        self, entity: str, topic: str, passages: Sequence[tuple[str, str]]
    ) -> Sequence[StanceProposal]:
        """Return a proposal per passage, given ``(evidence_id, text)`` pairs.

        Raises:
            ara.errors.AraError: The model call failed.
        """
        ...


class _Position:
    __slots__ = ("evidence", "source", "stance", "when")

    def __init__(self, evidence: Evidence, stance: Stance, source: str, when: datetime) -> None:
        self.evidence = evidence
        self.stance = stance
        self.source = source
        self.when = when


def verify_stance(proposal: StanceProposal, text: str, *, quote_max: int) -> str | None:
    """Return None if the proposal is bounded by the text, else the reason it is refused."""
    quote = proposal.quote.strip()
    if proposal.stance == "neutral":
        return None
    if not quote:
        return "no quote"
    if len(quote) > quote_max:
        return "quote is longer than an excerpt"
    if quote not in text:
        return "quote does not occur in the record's text"
    return None


def _when(item: Evidence) -> datetime | None:
    return item.as_of or item.filing_date


def _sentiment_positions(
    evidence: list[Evidence], cfg: StanceConfig
) -> dict[tuple[str, str], list[_Position]]:
    out: dict[tuple[str, str], list[_Position]] = defaultdict(list)
    for item in evidence:
        when = _when(item)
        if item.kind is not EvidenceKind.SENTIMENT or item.entity_id is None or when is None:
            continue
        if item.quantity is None:
            continue
        score = float(item.quantity.value)
        if abs(score) <= cfg.neutral_band:
            continue
        stance: Stance = "positive" if score > 0 else "negative"
        out[(item.entity_id, cfg.default_topic)].append(_Position(item, stance, "sentiment", when))
    return out


def _text_candidates(
    evidence: list[Evidence], cfg: StanceConfig, doc_types: frozenset[str]
) -> dict[tuple[str, str], list[Evidence]]:
    out: dict[tuple[str, str], list[Evidence]] = defaultdict(list)
    for item in evidence:
        if item.kind is not EvidenceKind.TEXTUAL or item.entity_id is None or item.text is None:
            continue
        if item.source.doc_type.value not in doc_types or _when(item) is None:
            continue
        out[(item.entity_id, item.metric or cfg.default_topic)].append(item)
    return out


async def _classify(
    classifier: StanceClassifier,
    key: tuple[str, str],
    items: list[Evidence],
    cfg: StanceConfig,
    notes: list[str],
) -> list[_Position]:
    chosen = sorted(items, key=lambda e: e.evidence_id)[: cfg.max_passages_per_topic]
    passages = [(e.evidence_id, e.text or "") for e in chosen]
    try:
        proposals = await classifier.classify(key[0], key[1], passages)
    except AraError as exc:
        notes.append(
            f"stance classification of {key[0]}/{key[1]} failed ({exc.__class__.__name__}); skipped"
        )
        return []
    by_id = {e.evidence_id: e for e in chosen}
    positions: list[_Position] = []
    refused = 0
    for proposal in proposals:
        item = by_id.get(proposal.evidence_id)
        when = _when(item) if item is not None else None
        if (
            item is None
            or when is None
            or verify_stance(proposal, item.text or "", quote_max=cfg.quote_max_chars)
        ):
            refused += 1
            continue
        positions.append(_Position(item, proposal.stance, "model", when))
    if refused:
        notes.append(
            f"{refused} stance proposal(s) for {key[0]}/{key[1]} were refused (not in the text)"
        )
    return positions


async def classify_stances(
    classifier: StanceClassifier,
    entity: str,
    topic: str,
    items: list[Evidence],
    cfg: StanceConfig,
    notes: list[str],
) -> list[tuple[Evidence, Stance]]:
    """Return the verified stance of each passage (neutral included); refused ones are dropped.

    The same quote-in-text check as conflict detection applies, so a tone is never the model's
    opinion alone. Used by sentiment-fact alignment (P30) for management commentary.
    """
    positions = await _classify(classifier, (entity, topic), items, cfg, notes)
    return [(p.evidence, p.stance) for p in positions]


def _opposed(positions: list[_Position], window_days: int) -> list[_Position]:
    """Return the positions that take part in some opposing pair inside the window."""
    pos = [p for p in positions if p.stance == "positive"]
    neg = [p for p in positions if p.stance == "negative"]
    hit: dict[str, _Position] = {}
    for a in pos:
        for b in neg:
            if (
                abs((a.when - b.when).days) <= window_days
                and a.evidence.evidence_id != b.evidence.evidence_id
            ):
                hit[a.evidence.evidence_id] = a
                hit[b.evidence.evidence_id] = b
    return [hit[k] for k in sorted(hit)]


def _conflict(key: tuple[str, str], members: list[_Position], window_days: int) -> Conflict:
    ids = tuple(sorted(p.evidence.evidence_id for p in members))
    digest = sha256("|".join(("stance", *key, *ids)).encode()).hexdigest()[:10]
    dates = sorted(p.when for p in members)
    spread = (dates[-1] - dates[0]).days
    causes = [ConflictCause.TEMPORAL] if spread > window_days // 2 else []
    causes.append(ConflictCause.TRUE_DISAGREEMENT)
    sources = {p.source for p in members}
    return Conflict(
        conflict_id=f"cf_{digest}",
        kind=ConflictKind.STANCE,
        entity_id=key[0],
        metric=key[1],
        topic=key[1],
        members=ids,
        cause_candidates=tuple(causes),
        detected_by="stance_" + ("mixed" if len(sources) > 1 else next(iter(sources))),
        notes=(
            f"{sum(p.stance == 'positive' for p in members)} positive and "
            f"{sum(p.stance == 'negative' for p in members)} negative within {window_days} days "
            f"(spread {spread} days)",
        ),
    )


async def detect_stance_conflicts(
    evidence: list[Evidence],
    cfg: StanceConfig,
    classifier: StanceClassifier | None,
    *,
    doc_types: frozenset[str],
) -> tuple[list[Conflict], list[str]]:
    """Return the stance conflicts among ``evidence`` and notes about what was not done."""
    notes: list[str] = []
    positions = _sentiment_positions(evidence, cfg)
    candidates = _text_candidates(evidence, cfg, doc_types)
    if candidates and classifier is None:
        notes.append(
            f"stance conflicts between text sources were not checked: "
            f"{sum(map(len, candidates.values()))} passages and no stance classifier is configured"
        )
    elif classifier is not None:
        for index, key in enumerate(sorted(candidates)):
            if index >= cfg.max_topics:
                notes.append(f"stance classification stopped after {cfg.max_topics} topics (limit)")
                break
            if len(candidates[key]) < 2:
                continue
            positions[key].extend(await _classify(classifier, key, candidates[key], cfg, notes))
    conflicts = []
    for key in sorted(positions):
        members = _opposed(positions[key], cfg.window_days)
        if members:
            conflicts.append(_conflict(key, members, cfg.window_days))
    return conflicts, notes
