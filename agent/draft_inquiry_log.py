"""The investigation's claim log, built from records alone (P46).

:func:`build_log` turns news sentences that state a struggle into tested or classified claims. It
needs no report context, so the same entries feed the report's tables
(:mod:`agent.draft_investigation`) and the JSON export (``scripts/export_conflict_log.py``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from urllib.parse import urlparse

from agent.draft_config import DrafterConfig
from agent.draft_format import cut_sentences
from ara.figures import split_sentences
from ara.models.enums import CalcType, DocType, EvidenceKind
from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord

__all__ = ["LogEntry", "build_log", "growth_by_key", "inputs_of", "latest_growth", "positive"]

_PRESS = frozenset({DocType.WEB_PAGE, DocType.NEWS_ARTICLE})
_MIN_SENTENCE = 40
_MARKET_RULE = "different objects (market view vs reported results): both stand, neither overrides"
_FILING_RULE = "primary filing (tier 1) outranks a press claim (tier 5)"


@dataclass(frozen=True, slots=True)
class LogEntry:
    """One claim from the news, the test it got, and how the disagreement (if any) was settled."""

    entry_id: str
    dimension: str
    claim: str
    evidence_id: str
    source: str
    date: str
    tier: int
    test: str
    cause: str
    rule: str
    verdict: str
    opposing_calcs: tuple[str, ...]
    opposing_evidence: tuple[str, ...]


def growth_by_key(
    calcs: Mapping[str, CalcRecord], by_id: Mapping[str, Evidence]
) -> dict[tuple[str, str, str], CalcRecord]:
    """Return the year-over-year growth record for each (entity, metric, fiscal label)."""
    found: dict[tuple[str, str, str], CalcRecord] = {}
    for calc in calcs.values():
        if calc.calc_type is not CalcType.GROWTH_YOY or calc.period is None or not calc.entity_id:
            continue
        current = by_id.get(calc.input_evidence.get("current", ""))
        if current is not None and current.metric:
            found.setdefault((calc.entity_id, current.metric, calc.period.fiscal_label), calc)
    return found


def latest_growth(
    growth: Mapping[tuple[str, str, str], CalcRecord], metrics: Iterable[str]
) -> list[tuple[str, str, CalcRecord]]:
    """Return (metric, fiscal label, record) for the newest year each measure has a record for."""
    wanted = list(metrics)
    newest: dict[str, tuple[str, CalcRecord]] = {}
    for (_, metric, label), calc in growth.items():
        if metric in wanted and (metric not in newest or label > newest[metric][0]):
            newest[metric] = (label, calc)
    return [(m, newest[m][0], newest[m][1]) for m in wanted if m in newest]


def _origin(item: Evidence) -> str:
    """Return the site a press record came from, or its document type when it has no URL."""
    host = urlparse(item.source.url).netloc if item.source.url else ""
    return host.removeprefix("www.") or item.source.doc_type.value


def inputs_of(calc: CalcRecord) -> tuple[str, ...]:
    """Return the evidence ids a calculation was computed from."""
    return tuple(calc.input_evidence.values())


def positive(calc: CalcRecord) -> bool:
    """Return True when a growth record is above zero."""
    return calc.result.value > Decimal(0)


def _claims(
    evidence: Iterable[Evidence], cfg: DrafterConfig
) -> list[tuple[str, str, Evidence, str]]:
    """Return (date, dimension, evidence, sentence) per cue match, newest and best tier first."""
    found: list[tuple[str, str, Evidence, str]] = []
    for item in evidence:
        if item.source.doc_type not in _PRESS or item.kind is not EvidenceKind.TEXTUAL:
            continue
        taken: set[str] = set()
        date = item.as_of.date().isoformat() if item.as_of else ""
        for sentence in split_sentences(item.text or ""):
            low = sentence.lower()
            if len(sentence) < _MIN_SENTENCE:
                continue
            for name, dim in cfg.investigation.dimensions.items():
                if name not in taken and any(cue in low for cue in dim.cues):
                    taken.add(name)
                    found.append((date, name, item, sentence))
                    break
    found.sort(key=lambda f: (f[0], -f[2].source.tier), reverse=True)
    return found


def build_log(
    evidence: Iterable[Evidence],
    calcs: Mapping[str, CalcRecord],
    by_id: Mapping[str, Evidence],
    cfg: DrafterConfig,
) -> list[LogEntry]:
    """Return the claim log: newest news claims first, each tested or classified.

    Args:
        evidence: The evidence the report may cite.
        calcs: The run's calculation records by id.
        by_id: Every evidence record by id (the growth records' inputs).
        cfg: The drafter configuration (``investigation:``).
    """
    inv = cfg.investigation
    growth = latest_growth(growth_by_key(calcs, by_id), inv.growth_metrics)
    falling = [g for g in growth if not positive(g[2])]
    log: list[LogEntry] = []
    for date, name, item, sentence in _claims(evidence, cfg)[: inv.max_claims]:
        dim = inv.dimensions[name]
        opposing: tuple[str, ...] = ()
        if dim.test == "operating":
            rule = _FILING_RULE
            if falling:
                verdict = "supported by the filings: a measure fell"
            else:
                verdict = "not supported by the filings: every tested measure grew"
                opposing = tuple(g[2].calc_id for g in growth)
        else:
            rule = _MARKET_RULE
            verdict = "a market view: the filings neither support nor refute it"
        if item.source.tier > 2:
            verdict += "; the claim is unverified press"
        log.append(
            LogEntry(
                entry_id=f"CL-{len(log) + 1}",
                dimension=name,
                claim=cut_sentences(sentence, inv.quote_max_chars),
                evidence_id=item.evidence_id,
                source=_origin(item),
                date=date or "undated",
                tier=item.source.tier,
                test=dim.test,
                cause=dim.cause,
                rule=rule,
                verdict=verdict,
                opposing_calcs=opposing,
                opposing_evidence=tuple(i for g in growth for i in inputs_of(g[2]))
                if opposing
                else (),
            )
        )
    return log
