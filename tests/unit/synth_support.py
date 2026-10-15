"""Builders for the P30 synthesis tests.

Synthetic evidence lives under ``tests/`` only (CLAUDE.md section 0.2). ``statement`` builds a
financial-statement record for a named origin and fiscal year; ``news`` builds a scored sentiment
record; ``passage`` builds a text record. ``compose`` runs the production detection, settlement and
composer over a list, with the **real** calculation engine behind the calculation hook.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Final

from agent.synth_calc import ToolCalculationProvider
from ara.ids import IdFactory
from ara.models.evidence import Evidence
from ara.origins import load_origin_map
from graph.wiring_evidence import build_settler
from synthesis.bundle import SynthesisBundle
from synthesis.composer import SynthesisComposer
from synthesis.confidence import ConfidenceModel
from synthesis.conflict_config import load_conflict_config
from synthesis.conflict_stance import StanceClassifier
from synthesis.engine import ConflictEngine
from synthesis.narrative import ThesisWriter
from synthesis.normalize.tiers import load_tier_table
from synthesis.resolution_config import load_resolution_config
from synthesis.synth_config import load_synthesis_config
from tests.unit.conflict_support import make_evidence
from tests.unit.resolution_support import NOW, ROOT, rec
from tools.calculation_engine import CalculationEngineTool

__all__ = ["CONFIG", "compose", "make_composer", "news", "passage", "statement"]

CONFIG: Final[Path] = ROOT / "config"


def statement(
    evidence_id: str,
    entity: str,
    metric: str,
    label: str,
    value: str,
    origin: str = "fmp",
    **kw: Any,
) -> Evidence:
    """A statement figure for ``entity`` and fiscal year ``label`` from a named origin."""
    return rec(evidence_id, value, origin, entity=entity, metric=metric, period=label, **kw)


def news(evidence_id: str, entity: str, score: str, day: int = 1) -> Evidence:
    """A scored news item (sentiment evidence, ratio unit, score in [-1, 1])."""
    return make_evidence(
        evidence_id,
        score,
        entity=entity,
        metric="SentimentScore",
        period=None,
        unit="ratio",
        currency=None,
        kind="sentiment",
        text=f"headline {evidence_id}",
        as_of=f"2026-10-{day:02d}T12:00:00",
        doc_type="news_article",
        tier=4,
        url=f"https://www.reuters.com/{evidence_id}",
    )


def passage(
    evidence_id: str, entity: str, text: str, doc_type: str = "10-K", tier: int = 1
) -> Evidence:
    """A text record (a filing section, a transcript, a news or web page)."""
    return make_evidence(
        evidence_id,
        None,
        entity=entity,
        metric=None,
        period=None,
        kind="textual",
        text=text,
        doc_type=doc_type,
        tier=tier,
        as_of="2026-10-01T00:00:00",
        url=f"https://www.sec.gov/{evidence_id}"
        if tier == 1
        else f"https://web.test/{evidence_id}",
    )


def make_composer(
    *, writer: ThesisWriter | None = None, classifier: StanceClassifier | None = None
) -> SynthesisComposer:
    """The production composer over the shipped configuration and the real calculation engine."""
    resolution = load_resolution_config(CONFIG)
    origins = load_origin_map(CONFIG / "source_origins.yaml")
    return SynthesisComposer(
        config=load_synthesis_config(CONFIG),
        stance_config=load_conflict_config(CONFIG).stance,
        confidence=ConfidenceModel(resolution.confidence, load_tier_table(CONFIG), origins),
        calculator=ToolCalculationProvider(CalculationEngineTool(ids=IdFactory())),
        classifier=classifier,
        writer=writer,
    )


async def compose(
    evidence: list[Evidence], composer: SynthesisComposer | None = None, now: datetime = NOW
) -> SynthesisBundle:
    """Detect, settle and compose over ``evidence`` (the same order the graph node uses)."""
    detection = await ConflictEngine().detect(evidence)
    settlement = build_settler(CONFIG).settle(evidence, detection.conflicts, now=now)
    return await (composer or make_composer()).compose(
        evidence=evidence, detection=detection, settlement=settlement
    )
