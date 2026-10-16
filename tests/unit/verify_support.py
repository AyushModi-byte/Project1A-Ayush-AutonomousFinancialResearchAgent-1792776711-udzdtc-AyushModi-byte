"""Builders and the shared rig for the verification tests (P31).

Synthetic evidence and claims live under ``tests/`` only (CLAUDE.md section 0.2). ``store`` builds
a small, internally consistent evidence set (two companies, two fiscal years, two independent
origins for revenue and one for net income); ``claim`` builds a claim over it; ``verify`` runs the
production pipeline through the same correct-and-reverify loop the graph runs, so the tests exercise
what a run uses. Entailment and recomputation are scripted fakes: the real calculation engine is
exercised in ``tests/component``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Final

from ara.errors import CalcError, LLMUnavailableError
from ara.models.enums import CalcType, ClaimKind, ReportSection, Unit
from ara.models.evidence import Evidence
from ara.models.primitives import Quantity
from ara.models.report import Claim, ReportDoc
from ara.models.synthesis import CalcRecord
from ara.origins import load_origin_map
from tests.unit.conflict_support import make_evidence
from tests.unit.resolution_support import NOW, rec
from verification.config import VerificationConfig, load_verification_config
from verification.context import VerificationContext
from verification.correct import fold_fixes
from verification.models import ClaimFix
from verification.pipeline import PassOutcome, VerificationPipeline
from verification.ports import Stance

__all__ = [
    "CONFIG",
    "NOW",
    "FakeRecomputer",
    "ScriptedEntailer",
    "Verified",
    "claim",
    "growth_record",
    "make_pipeline",
    "store",
    "verify",
]

CONFIG: Final[VerificationConfig] = load_verification_config()
BILLION: Final = Decimal(10) ** 9


def store() -> list[Evidence]:
    """The shared evidence set.

    MSFT revenue FY2023 and FY2022 each come from two independent origins (SEC and FMP); MSFT net
    income FY2023 from SEC alone; AAPL revenue FY2023 from SEC and FMP; one MSFT text passage.
    """
    return [
        rec("E1", "61858000000", "sec", entity="MSFT", metric="Revenue", period="FY2023"),
        rec("E2", "61900000000", "fmp", entity="MSFT", metric="Revenue", period="FY2023"),
        rec("E3", "56189000000", "sec", entity="MSFT", metric="Revenue", period="FY2022"),
        rec("E4", "56200000000", "fmp", entity="MSFT", metric="Revenue", period="FY2022"),
        rec("E5", "383285000000", "sec", entity="AAPL", metric="Revenue", period="FY2023"),
        rec("E6", "383300000000", "fmp", entity="AAPL", metric="Revenue", period="FY2023"),
        rec("E7", "21939000000", "sec", entity="MSFT", metric="NetIncome", period="FY2023"),
        make_evidence(
            "E8",
            None,
            entity="MSFT",
            metric=None,
            period="FY2023",
            kind="textual",
            text="Competition in cloud services is intense and pricing pressure may increase.",
            doc_type="10-K",
            tier=1,
            url="https://www.sec.gov/Archives/E8",
        ),
        rec("E9", "58000000000", "reuters", entity="MSFT", metric="Revenue", period="FY2023"),
    ]


def claim(claim_id: str, text: str, **kw: Any) -> Claim:
    """A claim about MSFT FY2023 revenue citing E1 unless told otherwise."""
    defaults: dict[str, Any] = {
        "kind": ClaimKind.FACT,
        "evidence_ids": ("E1",),
        "section": ReportSection.FINANCIAL_ANALYSIS,
        "confidence": 0.9,
        "entity_id": "MSFT",
        "metric": "Revenue",
    }
    defaults.update(kw)
    return Claim(claim_id=claim_id, text=text, **defaults)


def growth_record(calc_id: str = "C1", *, result: str = "10.09") -> CalcRecord:
    """MSFT revenue growth FY2022 to FY2023 as a calculation record (percent)."""
    return CalcRecord(
        calc_id=calc_id,
        calc_type=CalcType.GROWTH_YOY,
        inputs={
            "current": Quantity(value=Decimal("61858000000"), unit=Unit.CURRENCY, currency="USD"),
            "prior": Quantity(value=Decimal("56189000000"), unit=Unit.CURRENCY, currency="USD"),
        },
        input_evidence_ids=("E1", "E3"),
        input_evidence={"current": "E1", "prior": "E3"},
        formula="current / prior - 1",
        result=Quantity(value=Decimal(result), unit=Unit.PERCENT),
        entity_id="MSFT",
        period=store()[0].period,
    )


@dataclass
class FakeRecomputer:
    """Returns scripted reruns by calculation id; ``None`` for one it cannot reproduce."""

    reruns: Mapping[str, CalcRecord | None] = field(default_factory=dict)
    refuse: set[str] = field(default_factory=set)
    calls: int = 0

    async def recompute(
        self, record: CalcRecord, operands: Mapping[str, Evidence]
    ) -> CalcRecord | None:
        """Return the scripted rerun, or refuse like the engine would."""
        self.calls += 1
        if record.calc_id in self.refuse:
            raise CalcError("the engine refuses these operands")
        return self.reruns.get(record.calc_id)


@dataclass
class ScriptedEntailer:
    """Answers each passage with a scripted stance; counts how often it is asked."""

    stance: Stance = field(default_factory=lambda: Stance(stance="neutral"))
    unavailable: bool = False
    calls: int = 0

    async def judge(self, claim: str, passage: str) -> Stance:
        """Return the scripted stance (or fail like an unavailable model)."""
        self.calls += 1
        if self.unavailable:
            raise LLMUnavailableError("no model", provider="test")
        return self.stance


def make_pipeline(**services: Any) -> VerificationPipeline:
    """The production pipeline over the shipped configuration and origin map."""
    return VerificationPipeline(CONFIG, load_origin_map(), **services)


@dataclass(frozen=True)
class Verified:
    """The final pass of a verification loop and how many passes it took."""

    outcome: PassOutcome
    passes: int
    applied: dict[str, ClaimFix]

    def verdict(self, claim_id: str) -> str:
        """The final verdict for ``claim_id``."""
        return next(r.verdict.value for r in self.outcome.results if r.claim_id == claim_id)

    def result(self, claim_id: str) -> Any:
        """The final :class:`~ara.models.report.VerifResult` for ``claim_id``."""
        return next(r for r in self.outcome.results if r.claim_id == claim_id)

    def text(self, claim_id: str) -> str:
        """The surviving text of ``claim_id`` (empty if it was removed)."""
        return next((c.text for c in self.outcome.claims if c.claim_id == claim_id), "")

    def codes(self, claim_id: str) -> set[str]:
        """The finding codes recorded for ``claim_id``."""
        appendix = self.outcome.appendix
        assert appendix is not None
        return {
            code.value
            for outcome in appendix.outcomes
            if outcome.claim_id == claim_id
            for code in outcome.codes
        }


async def verify(
    claims: Sequence[Claim],
    *,
    evidence: Sequence[Evidence] | None = None,
    calcs: Sequence[CalcRecord] = (),
    doc: ReportDoc | None = None,
    pipeline: VerificationPipeline | None = None,
    confidence: Mapping[str, float] | None = None,
    max_corrections: int = 2,
    names: Mapping[str, tuple[str, ...]] | None = None,
    now: datetime = NOW,
    gap_sections: frozenset[str] = frozenset(),
) -> Verified:
    """Run the pipeline through the correct-and-reverify loop until a final pass."""
    pipe = pipeline or make_pipeline()
    ctx: VerificationContext = pipe.context(
        list(evidence if evidence is not None else store()),
        list(calcs),
        confidence or {},
        now,
        names or {"MSFT": ("Microsoft",), "AAPL": ("Apple",)},
        gap_sections=gap_sections,
    )
    applied: dict[str, ClaimFix] = {}
    done = 0
    while True:
        outcome = await pipe.verify(
            claims,
            doc,
            ctx,
            applied=applied,
            corrections_done=done,
            max_corrections=max_corrections,
        )
        if outcome.final:
            return Verified(outcome, done + 1, applied)
        done += 1
        applied = {**applied, **fold_fixes(applied, outcome.pending, done)}
