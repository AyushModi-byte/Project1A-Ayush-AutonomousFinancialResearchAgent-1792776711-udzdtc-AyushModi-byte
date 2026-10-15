"""Narrative threads: a thesis, ordered evidence, counter-evidence, confidence (P30, PRD §41).

A thread is assembled from facts the earlier stages already settled, never from free text:

* **trend threads** - one per (company, metric): the year-over-year growth records in
  chronological order, each beat citing the calculation and the evidence behind it, with the
  independent origins that hold the figure (triangulation);
* **tone threads** - sentiment against the figures (a :class:`~synthesis.sentiment_fact.Alignment`);
* **risk threads** - what a filing, a news item or a web page says about a risk topic, quoted
  verbatim, beside the company's latest growth.

**Every sentence cites.** A sentence is text followed by citation handles (``[E12]`` evidence,
``[C3]`` calculation); :func:`uncited` returns the sentences that lack one and the engine refuses to
emit a thread that has any. The deterministic sentences are templates filled from records. A
language model may add one summarising sentence per thread through a :class:`ThesisWriter`, but as a
proposer: its sentence is kept only if every id it cites is one the thread already holds, every
number in it appears in the thread's own sentences, and it contains no recommendation or prediction
wording (:func:`verify_sentence`). Otherwise it is dropped and counted.

A thread resting on one source type is flagged ``single_source`` and says so in its text (Blueprint
§8): corroboration across kinds of source is what a narrative is for. Counter-evidence is recorded
on the thread, not hidden: records the resolution set aside, and sentiment pointing the other way.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from hashlib import sha256
from typing import Protocol

from ara.errors import AraError
from ara.models.base import AraModel
from ara.models.enums import EvidenceKind
from ara.models.evidence import Evidence
from ara.models.synthesis import Conflict, Resolution, Thread, ThreadNode, Triangulation
from synthesis.derived import GrowthFact, SettledValues
from synthesis.insight_support import cite, cited_ids, insight_confidence, uncited_units, units
from synthesis.insights import Hit, latest_growth
from synthesis.sentiment_fact import Alignment
from synthesis.synth_config import NarrativeConfig

__all__ = [
    "ProposedSentence",
    "ThesisWriter",
    "build_threads",
    "uncited",
    "verify_sentence",
]

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


class ProposedSentence(AraModel):
    """A sentence a writer proposes, with the ids it claims to rest on."""

    text: str
    ids: tuple[str, ...]


class ThesisWriter(Protocol):
    """Proposes one summarising sentence for a thread (``agent.narrative_llm`` provides a model)."""

    async def write(
        self, theme: str, facts: Sequence[tuple[str, tuple[str, ...]]]
    ) -> Sequence[ProposedSentence]:
        """Return proposed sentences given ``(sentence, ids)`` facts.

        Raises:
            ara.errors.AraError: The model call failed.
        """
        ...


def uncited(text: str) -> list[str]:
    """Return the units of ``text`` that cite nothing (see :func:`units`)."""
    return uncited_units(text)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip("0").rstrip(".") or "0" for n in _NUMBER.findall(text)}


def verify_sentence(
    proposal: ProposedSentence,
    allowed_ids: set[str],
    grounding: str,
    forbidden: Sequence[str],
) -> str | None:
    """Return None if the proposal is bounded by the thread, else why it is refused."""
    if not proposal.ids:
        return "cites nothing"
    outside = [i for i in proposal.ids if i not in allowed_ids]
    if outside:
        return f"cites ids the thread does not hold: {outside}"
    lowered = proposal.text.lower()
    for phrase in forbidden:
        if phrase.lower() in lowered:
            return f"contains recommendation or prediction wording ({phrase!r})"
    stray = _numbers(proposal.text) - _numbers(grounding)
    if stray:
        return f"states figures that are not in the thread: {sorted(stray)}"
    return None


class _Ctx:
    """What thread construction reads."""

    def __init__(
        self,
        evidence: Sequence[Evidence],
        settled: SettledValues,
        resolutions: Sequence[Resolution],
        conflicts: Sequence[Conflict],
        triangulations: Sequence[Triangulation],
        confidence: Mapping[str, float],
        cfg: NarrativeConfig,
        source_type: Mapping[str, str],
    ) -> None:
        self.by_id = {e.evidence_id: e for e in evidence}
        self.settled = settled
        self.confidence = confidence
        self.cfg = cfg
        self.source_type = source_type
        self.tri = {frozenset(t.evidence_ids): t for t in triangulations}
        self.conflicts = list(conflicts)
        self.resolved = {r.conflict_id: r for r in resolutions}

    def types(self, ids: Sequence[str]) -> tuple[str, ...]:
        found = {
            self.source_type.get(self.by_id[i].source.doc_type.value, "other")
            for i in ids
            if i in self.by_id
        }
        return tuple(sorted(found))


_BODY_LIMIT = 1500
"""Characters of fact sentences a thesis may hold; the model allows 2000, the rest is for labels."""

Group = tuple[ThreadNode, list[str]]


def _fit(groups: list[Group], keep: str) -> list[Group]:
    """Keep whole groups (a node and its sentences) within the body limit, always at least one."""
    order = list(reversed(groups)) if keep == "last" else list(groups)
    kept: list[Group] = []
    used = 0
    for node, facts in order:
        size = sum(len(f) + 1 for f in facts)
        if kept and used + size > _BODY_LIMIT:
            break
        kept.append((node, facts))
        used += size
    return list(reversed(kept)) if keep == "last" else kept


def _thread(
    ctx: _Ctx,
    theme: str,
    entity: str,
    groups: list[Group],
    tail: list[str],
    calc_ids: Sequence[str],
    counter: Sequence[str],
    keep: str = "first",
) -> Thread:
    groups = _fit(groups, keep)
    nodes = [n for n, _ in groups]
    facts = [f for _, fs in groups for f in fs]
    if sum(len(f) + 1 for f in facts) + sum(len(f) + 1 for f in tail) <= _BODY_LIMIT:
        facts += tail
    evidence_ids = tuple(dict.fromkeys(i for n in nodes for i in n.evidence_ids))
    types = ctx.types(evidence_ids)
    text = " ".join(facts)
    single = len(types) < 2
    if single:
        text += (
            f" This thread rests on one kind of source ({', '.join(types) or 'none'}) and is not "
            f"corroborated across source types. {cite(*evidence_ids[:2])}"
        )
    counter_ids = tuple(dict.fromkeys(counter))
    if counter_ids:
        text += (
            " Records pointing the other way are listed as counter-evidence. "
            f"{cite(*counter_ids[:3])}"
        )
    digest = sha256("|".join((theme, entity, *evidence_ids, *calc_ids)).encode()).hexdigest()[:10]
    return Thread(
        thread_id=f"th_{digest}",
        theme=theme,
        thesis=text,
        nodes=tuple(nodes),
        source_types=types or ("other",),
        single_source=single,
        counter_evidence_ids=counter_ids,
        confidence=insight_confidence([*evidence_ids, *calc_ids], ctx.confidence),
    )


def _support(ctx: _Ctx, entity: str, metric: str, label: str, fallback: str) -> tuple[str, ...]:
    item = ctx.settled.values.get((entity, metric, label))
    return item.supporting if item else (fallback,)


def _trend_threads(
    ctx: _Ctx, growth: Sequence[GrowthFact], alignments: Sequence[Alignment]
) -> list[Thread]:
    series: dict[tuple[str, str], list[GrowthFact]] = defaultdict(list)
    for g in growth:
        series[(g.entity_id, g.metric)].append(g)
    out: list[Thread] = []
    for (entity, metric), rows in sorted(series.items()):
        rows.sort(key=lambda g: g.period.end)
        rows = rows[-ctx.cfg.max_nodes :]
        groups: list[Group] = []
        for g in rows:
            cur_ids = _support(ctx, entity, metric, g.period.fiscal_label, g.evidence_ids[0])
            pri_ids = _support(ctx, entity, metric, g.prior.fiscal_label, g.evidence_ids[-1])
            pct = float(g.growth) * 100
            verb = "rose" if g.growth > 0 else "fell" if g.growth < 0 else "was unchanged"
            amount = "" if g.growth == 0 else f" {abs(pct):.1f}%"
            facts = [
                f"{entity} {metric} {verb}{amount} in {g.period.fiscal_label} against "
                f"{g.prior.fiscal_label} {cite(g.calc_id, *g.evidence_ids)}."
            ]
            tri = ctx.tri.get(frozenset(cur_ids))
            if tri is not None and not tri.single_source:
                facts.append(
                    f"The {g.period.fiscal_label} {metric} figure is held by "
                    f"{tri.independent_origins} independent origins ({tri.outcome.value}) "
                    f"{cite(*cur_ids)}."
                )
            node = ThreadNode(
                label=(f"{metric} {g.period.fiscal_label}: {pct:+.1f}% vs {g.prior.fiscal_label}"),
                period=g.period,
                evidence_ids=tuple(dict.fromkeys((*cur_ids, *pri_ids))),
            )
            groups.append((node, facts))
        labels = {g.period.fiscal_label for g in rows} | {g.prior.fiscal_label for g in rows}
        counter: list[str] = []
        for c in ctx.conflicts:
            res = ctx.resolved.get(c.conflict_id)
            if (
                res is not None
                and c.entity_id == entity
                and c.metric == metric
                and c.period is not None
                and c.period.fiscal_label in labels
            ):
                counter += [*res.rejected_evidence, *res.superseded_evidence]
        for a in alignments:
            if a.entity_id == entity and a.verdict == "divergent":
                counter += [
                    i
                    for i in a.evidence_ids
                    if i in ctx.by_id and ctx.by_id[i].kind is EvidenceKind.SENTIMENT
                ]
        out.append(
            _thread(
                ctx,
                f"{metric} trend",
                entity,
                groups,
                [],
                [g.calc_id for g in rows],
                counter,
                keep="last",
            )
        )
    return out


def _tone_threads(ctx: _Ctx, alignments: Sequence[Alignment]) -> list[Thread]:
    out: list[Thread] = []
    kinds = {EvidenceKind.SENTIMENT, EvidenceKind.TEXTUAL}
    for a in alignments:
        if a.fact_metric is None or a.growth is None:
            continue
        sent_ids = tuple(i for i in a.evidence_ids if i in ctx.by_id and ctx.by_id[i].kind in kinds)
        fact_ids = tuple(i for i in a.evidence_ids if i not in sent_ids)
        calc = a.calc_ids[0]
        label = "news sentiment" if a.group == "news_sentiment" else "management tone"
        pct = float(a.growth) * 100
        verdict = {
            "aligned": "The tone and the figures point the same way",
            "divergent": "The tone and the figures point in opposite directions",
            "inconclusive": "The tone and the figures cannot be compared in direction",
        }[a.verdict]
        tone = (
            f"{label.capitalize()} for {a.entity_id} is {a.sentiment_direction} "
            f"(mean score {a.sentiment_mean:+.2f} over {a.n_items} items) "
            f"{cite(*sent_ids[:3])}."
        )
        fact = (
            f"{a.entity_id} {a.fact_metric} changed {pct:+.1f}% ({a.note}) "
            f"{cite(calc, *fact_ids[:2])}."
        )
        groups: list[Group] = [
            (ThreadNode(label=f"{label} ({a.n_items} items)", evidence_ids=sent_ids), [tone]),
            (ThreadNode(label=f"{a.fact_metric} change", evidence_ids=fact_ids), [fact]),
        ]
        tail = [f"{verdict} {cite(*sent_ids[:1], calc)}."]
        counter = sent_ids if a.verdict == "divergent" else ()
        theme = f"{label} against the figures"
        out.append(_thread(ctx, theme, a.entity_id, groups, tail, [calc], counter))
    return out


def _risk_threads(ctx: _Ctx, hits: Sequence[Hit], growth: Sequence[GrowthFact]) -> list[Thread]:
    by_entity: dict[str, list[Hit]] = defaultdict(list)
    for h in hits:
        by_entity[h.evidence.entity_id or ""].append(h)
    out: list[Thread] = []
    for entity, group in sorted(by_entity.items()):
        groups: list[Group] = []
        calcs: list[str] = []
        g = latest_growth(growth, entity)
        if g is not None:
            verb = "rose" if g.growth > 0 else "fell"
            sentence = (
                f"{entity} {g.metric} {verb} {abs(float(g.growth)) * 100:.1f}% in "
                f"{g.period.fiscal_label} against {g.prior.fiscal_label} "
                f"{cite(g.calc_id, *g.evidence_ids)}."
            )
            node = ThreadNode(
                label=f"{g.metric} growth", period=g.period, evidence_ids=g.evidence_ids
            )
            groups.append((node, [sentence]))
            calcs.append(g.calc_id)
        for h in group[: ctx.cfg.max_nodes]:
            ev = h.evidence.evidence_id
            kind = h.evidence.source.doc_type.value.replace("_", " ")
            groups.append(
                (
                    ThreadNode(label=f"{h.topic}: {kind}", evidence_ids=(ev,)),
                    [f'The {kind} states, on {h.topic}: "{h.quote}" {cite(ev)}'],
                )
            )
        out.append(_thread(ctx, "risk disclosure", entity, groups, [], calcs, ()))
    return out


async def _add_summary(
    thread: Thread, writer: ThesisWriter, ctx: _Ctx, forbidden: Sequence[str], notes: list[str]
) -> Thread:
    """Append one verified model sentence to ``thread``, or note why it was dropped."""
    facts = [(u, cited_ids(u)) for u in units(thread.thesis) if cited_ids(u)]
    allowed = {i for _, ids in facts for i in ids}
    try:
        proposals = await writer.write(thread.theme, facts)
    except AraError as exc:
        notes.append(f"thesis summary for {thread.thread_id} failed ({exc.__class__.__name__})")
        return thread
    for proposal in proposals[:1]:
        why = verify_sentence(proposal, allowed, thread.thesis, forbidden)
        if why is not None:
            notes.append(f"a model sentence for {thread.thread_id} was refused: {why}")
            continue
        text = proposal.text.strip()
        if not cited_ids(text):
            text += " " + cite(*proposal.ids)
        return thread.model_copy(update={"thesis": f"{thread.thesis} {text}"})
    return thread


async def build_threads(
    *,
    evidence: Sequence[Evidence],
    settled: SettledValues,
    growth: Sequence[GrowthFact],
    alignments: Sequence[Alignment],
    risk_hits: Sequence[Hit],
    conflicts: Sequence[Conflict],
    resolutions: Sequence[Resolution],
    triangulations: Sequence[Triangulation],
    confidence: Mapping[str, float],
    cfg: NarrativeConfig,
    forbidden: Sequence[str],
    writer: ThesisWriter | None,
) -> tuple[list[Thread], list[str]]:
    """Return the threads and notes about anything dropped. Every sentence of every thread cites."""
    ctx = _Ctx(
        evidence, settled, resolutions, conflicts, triangulations, confidence, cfg, cfg.source_types
    )
    threads = (
        _trend_threads(ctx, growth, alignments)
        + _tone_threads(ctx, alignments)
        + _risk_threads(ctx, risk_hits, growth)
    )[: cfg.max_threads]
    notes: list[str] = []
    if writer is not None:
        threads = [await _add_summary(t, writer, ctx, forbidden, notes) for t in threads]
    clean: list[Thread] = []
    for t in threads:
        bare = uncited(t.thesis)
        if bare:
            notes.append(f"thread {t.thread_id} was dropped: {len(bare)} sentence(s) cite nothing")
            continue
        clean.append(t)
    return sorted(clean, key=lambda t: t.thread_id), notes
