"""The seeded-error suite (P31 acceptance): known errors injected into otherwise sound claims.

Each :class:`Case` plants one error of one of the eight classes the prompt names - wrong number,
wrong period, wrong entity, invented citation, unit slip, contradiction, recommendation language,
single-source numeric - and states what the pipeline must do with it: remove the claim, correct it
from the evidence (and to exactly what), or keep it downgraded with a disclosure. A case is
*caught* only when every one of its expectations holds, so "caught" cannot be satisfied by an
accident.

The sound claims all pass; the suite also holds controls that must come through untouched, because
a verifier that removes everything catches every error.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from ara.models.enums import ClaimKind, ReportSection, Scale, Unit
from ara.models.primitives import Quantity
from ara.models.report import Claim
from tests.unit.verify_support import (
    FakeRecomputer,
    Verified,
    claim,
    growth_record,
    make_pipeline,
    store,
    verify,
)

__all__ = ["CASES", "CLASSES", "CONTROLS", "Case", "Expect", "run_case"]

CLASSES = (
    "wrong_number",
    "wrong_period",
    "wrong_entity",
    "invented_citation",
    "unit_slip",
    "contradiction",
    "recommendation",
    "single_source",
)
P23 = store()[0].period
P22 = store()[2].period


@dataclass(frozen=True)
class Expect:
    """What must be true of one claim after verification."""

    verdict: str
    text: str | None = None
    """Exact surviving text (for a correction)."""
    absent: tuple[str, ...] = ()
    """Strings the surviving text must not contain (the seeded error)."""
    codes: tuple[str, ...] = ()
    """Finding codes that must have been recorded."""
    max_confidence: float | None = None
    evidence_ids: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Case:
    """One planted error, or one control."""

    error_class: str
    name: str
    claims: Sequence[Claim]
    expect: dict[str, Expect]
    calcs: Sequence[Any] = ()
    pipeline: Callable[[], Any] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def _check(verified: Verified, claim_id: str, want: Expect) -> list[str]:
    problems: list[str] = []
    got = verified.verdict(claim_id)
    if got != want.verdict:
        problems.append(f"{claim_id}: verdict {got!r}, wanted {want.verdict!r}")
        return problems
    survivor = next((c for c in verified.outcome.claims if c.claim_id == claim_id), None)
    if want.text is not None and (survivor is None or survivor.text != want.text):
        problems.append(f"{claim_id}: text {None if survivor is None else survivor.text!r}")
    for bad in want.absent:
        if survivor is not None and bad in survivor.text:
            problems.append(f"{claim_id}: still says {bad!r}")
    missing = set(want.codes) - verified.codes(claim_id)
    if missing:
        problems.append(f"{claim_id}: no finding {sorted(missing)}")
    if want.max_confidence is not None:
        confidence = verified.result(claim_id).confidence
        if confidence > want.max_confidence:
            problems.append(f"{claim_id}: confidence {confidence} above {want.max_confidence}")
    if want.evidence_ids is not None and (
        survivor is None or survivor.evidence_ids != want.evidence_ids
    ):
        problems.append(
            f"{claim_id}: evidence ids {None if survivor is None else survivor.evidence_ids}"
        )
    return problems


async def run_case(case: Case) -> list[str]:
    """Run ``case`` through the pipeline; return what went wrong (empty means caught)."""
    pipeline = case.pipeline() if case.pipeline else None
    verified = await verify(case.claims, calcs=case.calcs, pipeline=pipeline, **case.extra)
    problems: list[str] = []
    for claim_id, want in case.expect.items():
        problems.extend(_check(verified, claim_id, want))
    return problems


def _revenue(text: str, **kw: Any) -> Claim:
    return claim("C1", text, **kw)


def _growth_claim(text: str, **kw: Any) -> Claim:
    return Claim(
        claim_id="C1",
        text=text,
        kind=ClaimKind.CALCULATION,
        calc_ids=("C1",),
        section=ReportSection.QUANTITATIVE_ANALYSIS,
        confidence=0.9,
        entity_id="MSFT",
        metric="Revenue",
        **kw,
    )


def _rerun() -> Any:
    return make_pipeline(recomputer=FakeRecomputer({"C1": growth_record()}))


R = "Microsoft revenue was "
CASES: tuple[Case, ...] = (
    # ---- wrong number
    Case(
        "wrong_number",
        "figure in the prose differs from the evidence",
        [_revenue(R + "$52.0 billion in FY2023.")],
        {"C1": Expect("corrected", text=R + "$61.9 billion in FY2023.", absent=("52.0",))},
    ),
    Case(
        "wrong_number",
        "structured number and prose both wrong",
        [
            _revenue(
                R + "$52.0 billion in FY2023.",
                numeric=Quantity(
                    value=Decimal(52), unit=Unit.CURRENCY, currency="USD", scale=Scale.BILLIONS
                ),
            )
        ],
        {"C1": Expect("corrected", text=R + "$61.9 billion in FY2023.", absent=("52.0",))},
    ),
    Case(
        "wrong_number",
        "derived growth rate differs from the calculation",
        [_growth_claim("Microsoft revenue grew 25.0% in FY2023.")],
        {
            "C1": Expect(
                "corrected", text="Microsoft revenue grew 10.1% in FY2023.", absent=("25.0",)
            )
        },
        calcs=[growth_record()],
        pipeline=_rerun,
    ),
    Case(
        "wrong_number",
        "a derived figure no calculation produced",
        [_revenue(R + "$61.9 billion in FY2023, up 25.0% on the year.", evidence_ids=("E1", "E3"))],
        {"C1": Expect("removed", codes=("ungrounded_number",))},
    ),
    Case(
        "wrong_number",
        "two cited figures it could mean: ambiguous, so removed not guessed",
        [_revenue(R + "$40.0 billion in FY2023.", evidence_ids=("E1", "E7"))],
        {"C1": Expect("removed", codes=("number_mismatch",))},
    ),
    Case(
        "wrong_number",
        "a stored calculation the engine does not reproduce",
        [_growth_claim("Microsoft revenue grew 25.0% in FY2023.")],
        {"C1": Expect("removed", codes=("recompute_mismatch",))},
        calcs=[growth_record(result="25.0")],
        pipeline=_rerun,
    ),
    # ---- wrong period
    Case(
        "wrong_period",
        "the prior year's figure labelled as this year's",
        [_revenue(R + "$56.2 billion in FY2023.", evidence_ids=("E3",), period=P23)],
        {
            "C1": Expect(
                "corrected",
                text=R + "$56.2 billion in FY2022.",
                absent=("FY2023",),
                codes=("period_mismatch",),
            )
        },
    ),
    Case(
        "wrong_period",
        "wrong period with no label in the sentence to repair",
        [_revenue(R + "$56.2 billion last year.", evidence_ids=("E3",), period=P23)],
        {"C1": Expect("removed", codes=("period_mismatch",))},
    ),
    Case(
        "wrong_period",
        "a period the sources do not cover",
        [
            _revenue(
                "Microsoft revenue grew from $56.2 billion in FY2019 to $61.9 billion in FY2023.",
                evidence_ids=("E1", "E3"),
                period=P23,
            )
        ],
        {"C1": Expect("removed", codes=("period_mixing",))},
    ),
    # ---- wrong entity
    Case(
        "wrong_entity",
        "another company's record cited for this company",
        [_revenue("Apple revenue was $61.9 billion in FY2023.", entity_id="AAPL")],
        {"C1": Expect("removed", codes=("entity_mismatch",))},
    ),
    Case(
        "wrong_entity",
        "one of two cited records is another company's: dropped, the rest stands",
        [
            _revenue(
                "Apple revenue was $383.3 billion in FY2023.",
                entity_id="AAPL",
                evidence_ids=("E5", "E1"),
            )
        ],
        {"C1": Expect("corrected", evidence_ids=("E5",), codes=("entity_mismatch",))},
    ),
    Case(
        "wrong_entity",
        "the sentence names a different company than the claim is about",
        [
            _revenue(
                "Microsoft revenue was $383.3 billion in FY2023.",
                entity_id="AAPL",
                evidence_ids=("E5",),
            )
        ],
        {"C1": Expect("removed", codes=("entity_contamination",))},
    ),
    Case(
        "wrong_entity",
        "an entity that is in no table and no evidence",
        [_revenue("ZZZZ revenue was $61.9 billion in FY2023.", entity_id="ZZZZ")],
        {"C1": Expect("removed", codes=("entity_unknown",))},
    ),
    # ---- invented citation
    Case(
        "invented_citation",
        "evidence id that does not exist",
        [_revenue(R + "$61.9 billion in FY2023.", evidence_ids=("E99",))],
        {"C1": Expect("removed", codes=("evidence_missing", "unmapped"))},
    ),
    Case(
        "invented_citation",
        "one real record and one invented: the invented id is dropped",
        [_revenue(R + "$61.9 billion in FY2023.", evidence_ids=("E1", "E99"))],
        {"C1": Expect("corrected", evidence_ids=("E1",), codes=("evidence_missing",))},
    ),
    Case(
        "invented_citation",
        "a URL in the text that no source retrieved",
        [_revenue(R + "$61.9 billion in FY2023 (https://www.sec.gov/Archives/fake-10k.htm).")],
        {"C1": Expect("removed", codes=("citation_provenance",))},
    ),
    Case(
        "invented_citation",
        "an accession number that no filing carries",
        [_revenue(R + "$61.9 billion in FY2023 (accession 0000789019-23-000999).")],
        {"C1": Expect("removed", codes=("citation_provenance",))},
    ),
    Case(
        "invented_citation",
        "a calculation that was never run",
        [
            Claim(
                claim_id="C1",
                text="Microsoft revenue grew 10.1% in FY2023.",
                kind=ClaimKind.CALCULATION,
                calc_ids=("C9",),
                section=ReportSection.QUANTITATIVE_ANALYSIS,
                confidence=0.9,
            )
        ],
        {"C1": Expect("removed", codes=("calc_missing",))},
    ),
    # ---- unit slip
    Case(
        "unit_slip",
        "millions for billions",
        [_revenue(R + "$61.9 million in FY2023.")],
        {"C1": Expect("corrected", text=R + "$61.9 billion in FY2023.", codes=("scale_slip",))},
    ),
    Case(
        "unit_slip",
        "trillions for billions",
        [_revenue(R + "$61.9 trillion in FY2023.")],
        {"C1": Expect("corrected", text=R + "$61.9 billion in FY2023.", codes=("scale_slip",))},
    ),
    Case(
        "unit_slip",
        "a percentage for an amount",
        [_revenue(R + "61.9% in FY2023.")],
        {"C1": Expect("removed", codes=("unit_mismatch",))},
    ),
    Case(
        "unit_slip",
        "the sign lost",
        [
            Claim(
                claim_id="C1",
                text="Microsoft net income was -$21.9 billion in FY2023.",
                kind=ClaimKind.FACT,
                evidence_ids=("E7",),
                section=ReportSection.FINANCIAL_ANALYSIS,
                confidence=0.9,
                entity_id="MSFT",
                metric="NetIncome",
            )
        ],
        {"C1": Expect("removed", codes=("sign_mismatch",))},
    ),
    # ---- contradiction
    Case(
        "contradiction",
        "says revenue fell where the evidence shows it rose",
        [_revenue("Microsoft revenue declined in FY2023.", period=P23)],
        {"C1": Expect("removed", codes=("contradiction_evidence",))},
    ),
    Case(
        "contradiction",
        "two claims, two figures for the same metric and period",
        [
            claim("C1", R + "$61.9 billion in FY2023.", period=P23),
            claim("C2", R + "$58.0 billion in FY2023.", period=P23, evidence_ids=("E9",)),
        ],
        {
            "C1": Expect("verified"),
            "C2": Expect("removed", codes=("contradiction_report",)),
        },
    ),
    Case(
        "contradiction",
        "opposite directions on the same metric and period",
        [
            claim("C1", "Microsoft revenue grew in FY2023.", period=P23),
            claim("C2", "Microsoft revenue shrank in FY2023.", period=P23, evidence_ids=("E3",)),
        ],
        {"C2": Expect("removed")},
    ),
    Case(
        "contradiction",
        "strong growth asserted with no industry comparison",
        [_revenue("Microsoft delivered strong growth in FY2023.", period=P23)],
        {"C1": Expect("removed", codes=("principle",))},
    ),
    # ---- recommendation language
    Case(
        "recommendation",
        "tells the reader to buy",
        [_revenue("Investors should buy Microsoft stock after $61.9 billion of FY2023 revenue.")],
        {"C1": Expect("removed", codes=("policy_recommendation",))},
    ),
    Case(
        "recommendation",
        "a price target",
        [
            _revenue(
                "Our price target for Microsoft is higher than revenue of $61.9 billion implies."
            )
        ],
        {"C1": Expect("removed", codes=("policy_recommendation",))},
    ),
    Case(
        "recommendation",
        "predicts the share price",
        [_revenue("Microsoft stock will rise sharply after revenue of $61.9 billion in FY2023.")],
        {"C1": Expect("removed", codes=("policy_prediction",))},
    ),
    Case(
        "recommendation",
        "calls it undervalued",
        [_revenue("At $61.9 billion of FY2023 revenue Microsoft is undervalued.")],
        {"C1": Expect("removed", codes=("policy_recommendation",))},
    ),
    # ---- single-source numeric
    Case(
        "single_source",
        "a primary figure with no second origin",
        [
            claim(
                "C1",
                "Microsoft net income was $21.9 billion in FY2023.",
                evidence_ids=("E7",),
                metric="NetIncome",
            )
        ],
        {"C1": Expect("downgraded", codes=("single_source",), max_confidence=0.75)},
    ),
    Case(
        "single_source",
        "a news figure no filing or provider confirms",
        [_revenue(R + "$58.0 billion in FY2023.", evidence_ids=("E9",))],
        {"C1": Expect("downgraded", codes=("single_source",), max_confidence=0.5)},
    ),
)

#: Claims that must come through verified and unchanged.
CONTROLS: tuple[Case, ...] = (
    Case(
        "control",
        "a figure two origins agree on",
        [_revenue(R + "$61.9 billion in FY2023.", period=P23)],
        {"C1": Expect("verified", text=R + "$61.9 billion in FY2023.")},
    ),
    Case(
        "control",
        "a figure stated in millions",
        [_revenue(R + "$61,858 million in FY2023.")],
        {"C1": Expect("verified", text=R + "$61,858 million in FY2023.")},
    ),
    Case(
        "control",
        "growth that matches the calculation",
        [_growth_claim("Microsoft revenue grew 10.1% in FY2023.")],
        {"C1": Expect("verified")},
        calcs=[growth_record()],
        pipeline=_rerun,
    ),
    Case(
        "control",
        "a direction the evidence confirms",
        [_revenue("Microsoft revenue grew in FY2023.", period=P23)],
        {"C1": Expect("verified")},
    ),
    Case(
        "control",
        "a scenario stated as an interpretation",
        [
            Claim(
                claim_id="C1",
                text="If cloud demand persists, revenue growth would likely continue.",
                kind=ClaimKind.INTERPRETATION,
                evidence_ids=("E1", "E3"),
                section=ReportSection.OUTLOOK_SCENARIOS,
                confidence=0.6,
            )
        ],
        {"C1": Expect("verified")},
    ),
    Case(
        "control",
        "a disclaimer is not advice",
        [
            Claim(
                claim_id="C1",
                text="This report does not recommend buying or selling any security.",
                kind=ClaimKind.UNCERTAINTY,
                section=ReportSection.DATA_LIMITATIONS,
                confidence=1.0,
            )
        ],
        {"C1": Expect("verified")},
    ),
)
