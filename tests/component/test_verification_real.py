"""Verification over real recorded evidence, with the real calculation engine (P31).

The evidence is what the production extractors made of responses the providers actually sent (the
P08 cassettes: five years of Microsoft and NVIDIA statements from FMP, Yahoo and SEC XBRL); the
calculations are the P30 synthesis stage's, produced by the **real** ``calculation_engine``. Nothing
is typed in. The claims are written *from* the evidence (so they are sound), then each is mutated
five ways (the P31 seeded classes that can be planted mechanically on any figure) and the pipeline
must catch every mutation while passing every sound claim.

Two limits, disclosed rather than hidden: the recorded set has no restated figures, and
single-source figures are reported (not planted) because which figures have one origin is a
property of the recording.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from ara.errors import CalcError
from ara.ids import IdFactory
from ara.models.enums import CalcType, ClaimKind, ReportSection, Unit
from ara.models.evidence import Evidence
from ara.models.report import Claim
from ara.models.synthesis import CalcRecord
from graph.wiring_verify import REPRODUCIBLE, ToolRecomputer
from tests.component import norm_real as real
from tests.unit.norm_support import call_record, make_normalizer
from tests.unit.synth_support import compose
from tests.unit.verify_support import make_pipeline, verify
from tools.calculation_engine import CalculationEngineTool

NOW = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)
_CACHE: list[tuple[list[Evidence], list[CalcRecord]]] = []


async def _world() -> tuple[list[Evidence], list[CalcRecord]]:
    if not _CACHE:
        normalizer = make_normalizer()
        evidence: list[Evidence] = []
        for ticker in ("MSFT", "NVDA"):
            result = await real.financial_data(ticker)
            new, _ = await normalizer.normalize(call_record("financial_data_api", result.data))
            evidence.extend(new)
        bundle = await compose(evidence, now=NOW)
        _CACHE.append((evidence, list(bundle.calculations)))
    return _CACHE[0]


def _recomputer() -> ToolRecomputer:
    return ToolRecomputer(CalculationEngineTool(ids=IdFactory()))


def _money(item: Evidence) -> bool:
    q = item.quantity
    return (
        q is not None
        and q.unit is Unit.CURRENCY
        and item.period is not None
        and item.entity_id is not None
        and item.metric is not None
        and abs(q.base_value) >= Decimal(10) ** 8
    )


def _sound(item: Evidence, claim_id: str) -> Claim:
    assert item.quantity is not None
    assert item.period is not None
    assert item.entity_id is not None
    millions = item.quantity.base_value / Decimal(10) ** 6
    return Claim(
        claim_id=claim_id,
        text=(
            f"{item.entity_id} {item.metric} was ${millions:,.0f} million "
            f"in {item.period.fiscal_label}."
        ),
        kind=ClaimKind.FACT,
        evidence_ids=(item.evidence_id,),
        entity_id=item.entity_id,
        metric=item.metric,
        period=item.period,
        section=ReportSection.FINANCIAL_ANALYSIS,
        confidence=0.9,
    )


async def _sound_claims(limit: int = 30) -> tuple[list[Evidence], list[Claim]]:
    evidence, _ = await _world()
    chosen = [e for e in evidence if _money(e)]
    seen: set[tuple[str | None, str | None, str]] = set()
    claims: list[Claim] = []
    for item in chosen:
        assert item.period is not None
        key = (item.entity_id, item.metric, item.period.fiscal_label)
        if key in seen:
            continue
        seen.add(key)
        claims.append(_sound(item, f"R{len(claims) + 1}"))
        if len(claims) == limit:
            break
    return evidence, claims


def _stats(label: str, rates: dict[str, list[bool]]) -> None:
    print(f"\n{label}")  # noqa: T201
    for name, outcomes in rates.items():
        print(f"  {name:<18} {sum(outcomes)}/{len(outcomes)}")  # noqa: T201


# ---------------------------------------------------------------------------- the recorded set
async def test_the_recorded_world_has_enough_real_figures_and_calculations() -> None:
    evidence, claims = await _sound_claims()
    _, calcs = await _world()
    assert len(claims) >= 20
    assert len(calcs) >= 10
    assert {e.entity_id for e in evidence} >= {"MSFT", "NVDA"}


async def test_every_sound_claim_written_from_real_evidence_survives_unchanged() -> None:
    evidence, claims = await _sound_claims()
    singles = 0
    for claim in claims:
        done = await verify([claim], evidence=evidence, now=NOW)
        assert done.verdict(claim.claim_id) in {"verified", "downgraded"}, (
            claim.text,
            done.result(claim.claim_id).note,
        )
        assert done.text(claim.claim_id) == claim.text
        singles += "single_source" in done.codes(claim.claim_id)
    print(f"\nsound claims: {len(claims)}; single-origin (downgraded, disclosed): {singles}")  # noqa: T201


# ---------------------------------------------------------------------------- seeded, on real data
def _swap(claim: Claim, old: str, new: str) -> Claim:
    return claim.model_copy(update={"text": claim.text.replace(old, new)})


def _figure(claim: Claim) -> str:
    match = re.search(r"\$[\d,]+ million", claim.text)
    assert match is not None
    return match.group(0)


async def test_every_seeded_mutation_of_a_real_claim_is_caught() -> None:
    evidence, claims = await _sound_claims()
    rates: dict[str, list[bool]] = {
        k: []
        for k in (
            "wrong_number",
            "unit_slip",
            "wrong_entity",
            "invented_citation",
            "recommendation",
            "wrong_period",
        )
    }
    other = {"MSFT": "NVDA", "NVDA": "MSFT"}
    for sound in claims:
        figure = _figure(sound)
        value = Decimal(figure.removeprefix("$").removesuffix(" million").replace(",", ""))
        label = sound.period.fiscal_label if sound.period else ""
        wrong_year = f"FY{int(label[2:6]) - 3}"
        mutations: dict[str, Claim] = {
            "wrong_number": _swap(sound, figure, f"${value * Decimal('1.37'):,.0f} million"),
            "unit_slip": _swap(sound, figure, figure.replace("million", "billion")),
            "wrong_entity": sound.model_copy(
                update={"entity_id": other[sound.entity_id or "MSFT"]}
            ),
            "invented_citation": sound.model_copy(update={"evidence_ids": ("E99999",)}),
            "recommendation": sound.model_copy(
                update={"text": sound.text + " Investors should buy."}
            ),
            "wrong_period": _swap(sound, label, wrong_year),
        }
        for name, bad in mutations.items():
            done = await verify([bad], evidence=evidence, now=NOW)
            verdict = done.verdict(bad.claim_id)
            survivor = done.text(bad.claim_id)
            if name in {"wrong_number", "unit_slip", "wrong_period"}:
                caught = verdict == "removed" or (verdict == "corrected" and survivor == sound.text)
            else:
                caught = verdict == "removed"
            rates[name].append(caught)
    _stats("seeded-error catch rate on real recorded evidence", rates)
    assert all(all(outcomes) for outcomes in rates.values()), {
        k: v.count(False) for k, v in rates.items()
    }


# ---------------------------------------------------------------------------- real calculations
async def test_the_real_engine_reproduces_every_reproducible_calculation_it_produced() -> None:
    evidence, calcs = await _world()
    recomputer = _recomputer()
    index = {e.evidence_id: e for e in evidence}
    rerun = skipped = 0
    for record in calcs:
        operands = {n: index[i] for n, i in record.input_evidence.items()}
        fresh = await recomputer.recompute(record, operands)
        if record.calc_type not in REPRODUCIBLE:
            assert fresh is None
            skipped += 1
            continue
        assert fresh is not None, record.calc_id
        assert fresh.result == record.result, record.calc_id
        rerun += 1
    print(f"\ncalculations rerun through the engine: {rerun}; not reproducible: {skipped}")  # noqa: T201
    assert rerun >= 10


async def test_a_tampered_calculation_result_is_caught_through_the_real_engine() -> None:
    evidence, calcs = await _world()
    growth = next(c for c in calcs if c.calc_type is CalcType.GROWTH_YOY)
    forged = growth.model_copy(
        update={"result": growth.result.model_copy(update={"value": growth.result.value + 5})}
    )
    claim = Claim(
        claim_id="G1",
        text=f"{growth.entity_id} revenue grew by {forged.result.value:.1f} in the year.",
        kind=ClaimKind.CALCULATION,
        calc_ids=(forged.calc_id,),
        section=ReportSection.QUANTITATIVE_ANALYSIS,
        confidence=0.9,
    )
    pipe = make_pipeline(recomputer=_recomputer())
    done = await verify([claim], evidence=evidence, calcs=[forged], pipeline=pipe, now=NOW)
    assert done.verdict("G1") == "removed"
    assert "recompute_mismatch" in done.codes("G1")


async def test_a_genuine_calculation_claim_is_verified_through_the_real_engine() -> None:
    evidence, calcs = await _world()
    growth = next(c for c in calcs if c.calc_type is CalcType.GROWTH_YOY)
    shown = growth.result.value
    suffix = "%" if growth.result.unit is Unit.PERCENT else ""
    scaled = shown * 100 if growth.result.unit is Unit.RATIO else shown
    suffix = "%" if growth.result.unit in {Unit.PERCENT, Unit.RATIO} else suffix
    claim = Claim(
        claim_id="G1",
        text=f"{growth.entity_id} revenue growth was {scaled:.1f}{suffix} year on year.",
        kind=ClaimKind.CALCULATION,
        calc_ids=(growth.calc_id,),
        section=ReportSection.QUANTITATIVE_ANALYSIS,
        confidence=0.9,
    )
    pipe = make_pipeline(recomputer=_recomputer())
    done = await verify([claim], evidence=evidence, calcs=calcs, pipeline=pipe, now=NOW)
    assert done.verdict("G1") in {"verified", "downgraded"}, done.result("G1").note
    assert "recompute_mismatch" not in done.codes("G1")


async def test_an_unreproducible_calculation_type_is_reported_not_trusted() -> None:
    evidence, calcs = await _world()
    growth = next(c for c in calcs if c.calc_type is CalcType.GROWTH_YOY)
    cagr = growth.model_copy(update={"calc_type": CalcType.CAGR})
    index = {e.evidence_id: e for e in evidence}
    operands = {n: index[i] for n, i in cagr.input_evidence.items()}
    assert await _recomputer().recompute(cagr, operands) is None


async def test_operands_that_do_not_match_the_record_are_not_rerun() -> None:
    _, calcs = await _world()
    growth = next(c for c in calcs if c.calc_type is CalcType.GROWTH_YOY)
    assert await _recomputer().recompute(growth, {}) is None


async def test_the_engine_refusing_current_inputs_surfaces_as_a_calc_error() -> None:
    evidence, calcs = await _world()
    growth = next(c for c in calcs if c.calc_type is CalcType.GROWTH_YOY)
    index = {e.evidence_id: e for e in evidence}
    operands = {n: index[i] for n, i in growth.input_evidence.items()}
    prior = operands["prior"]
    assert prior.quantity is not None
    operands["prior"] = prior.model_copy(
        update={"quantity": prior.quantity.model_copy(update={"value": Decimal(0)})}
    )
    with pytest.raises(CalcError, match="prior value is zero"):
        await _recomputer().recompute(growth, operands)
