"""Properties of conflict resolution: it never averages, never invents, always accounts (P29).

The central claim of PRD §38 is that a resolution *chooses among* the evidence it was given. These
tests state it as properties over generated evidence sets: the resolver never outputs a value that
is not one of its inputs, every conflict member is chosen, rejected or superseded exactly once, the
result does not depend on the order the evidence arrives in, and a derived figure (such as a mean)
can only arrive as its own calculation record.
"""

from __future__ import annotations

import itertools
import re
from decimal import Decimal

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from ara.errors import SynthesisError
from ara.models.enums import ConflictCause, ConflictKind, EvidenceKind, ResolutionMethod
from ara.models.evidence import Evidence
from ara.models.synthesis import Conflict, Resolution
from synthesis.conflict_values import canonical_value
from synthesis.resolution_text import TEMPLATES, format_value, render
from tests.unit.conflict_support import make_evidence
from tests.unit.resolution_support import NOW, Rig, rec

RIG = Rig.build()
MONEY = re.compile(r"\$[\d.]+(?: (?:trillion|billion|million))?")
ORIGIN_NAMES = ["sec", "fmp", "fmp_web", "yahoo", "av", "reuters", "issuer"]

value = st.integers(1, 5000).map(lambda n: str(n * 1_000_000))
filed = st.sampled_from([None, "2025-02-01", "2026-02-01", "2026-08-01"])
basis = st.sampled_from([True, True, True, None])
seen = st.sampled_from([None, None, "2026-03-31", "2026-06-30"])


@st.composite
def evidence_sets(draw: st.DrawFn) -> list[Evidence]:
    n = draw(st.integers(2, 5))
    origins = draw(st.lists(st.sampled_from(ORIGIN_NAMES), min_size=n, max_size=n))
    return [
        rec(
            f"E{i + 1}",
            draw(value),
            origin,
            filed=draw(filed),
            gaap=draw(basis),
            source_as_of=draw(seen),
        )
        for i, origin in enumerate(origins)
    ]


def _resolutions(evidence: list[Evidence]) -> list[Resolution]:
    by_id = {e.evidence_id: e for e in evidence}
    return [RIG.resolver.resolve(c, by_id, now=NOW) for c in RIG.conflicts(*evidence)]


# ============================================================================ never averaging
@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(evidence_sets())
def test_a_resolution_never_outputs_a_value_that_is_not_in_its_inputs(
    evidence: list[Evidence],
) -> None:
    """Every money figure in the disclosure is the figure of an input record (no mean, no blend)."""
    shown = {format_value(e) for e in evidence}
    for res in _resolutions(evidence):
        for token in MONEY.findall(res.disclosure_text):
            assert token in shown, (token, res.disclosure_text)
        assert set(res.chosen_evidence) <= {e.evidence_id for e in evidence}


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(evidence_sets())
def test_a_reported_range_is_bounded_by_two_input_values_and_names_no_midpoint(
    evidence: list[Evidence],
) -> None:
    by_id = {e.evidence_id: e for e in evidence}
    for res in _resolutions(evidence):
        if res.method is not ResolutionMethod.RANGE_REPORTED:
            continue
        values = sorted(canonical_value(by_id[i]) for i in res.chosen_evidence)
        assert values[0] < values[-1]
        assert format_value(by_id[_pick(by_id, res, min)]) in res.disclosure_text
        assert format_value(by_id[_pick(by_id, res, max)]) in res.disclosure_text
        mean = sum(values, Decimal(0)) / len(values)
        if mean not in values:
            probe = rec("PROBE", str(mean.quantize(Decimal(1))))
            assert format_value(probe) not in res.disclosure_text
        assert "no average" in res.disclosure_text


def _pick(by_id: dict[str, Evidence], res: Resolution, fn: object) -> str:
    return fn(res.chosen_evidence, key=lambda i: canonical_value(by_id[i]))  # type: ignore[operator, no-any-return]


# ================================================================================== accounting
@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(evidence_sets())
def test_every_member_is_chosen_rejected_or_superseded_exactly_once(
    evidence: list[Evidence],
) -> None:
    by_id = {c.conflict_id: c for c in RIG.conflicts(*evidence)}
    for res in _resolutions(evidence):
        accounted = [*res.chosen_evidence, *res.rejected_evidence, *res.superseded_evidence]
        assert sorted(accounted) == sorted(by_id[res.conflict_id].members)
        assert res.rationale
        assert res.disclosure_text


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(evidence_sets())
def test_a_resolution_obeys_its_own_model_rules(evidence: list[Evidence]) -> None:
    """The tier rule is never used for a reconcilable cause; a range has two or more values."""
    for res in _resolutions(evidence):
        if res.method is ResolutionMethod.HIGHEST_TIER:
            assert res.cause is ConflictCause.TRUE_DISAGREEMENT
        if res.method is ResolutionMethod.RANGE_REPORTED:
            assert len(res.chosen_evidence) >= 2
        assert 0.0 <= res.confidence <= 1.0


# ================================================================================== determinism
@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(evidence_sets())
def test_the_resolution_does_not_depend_on_the_order_of_the_evidence(
    evidence: list[Evidence],
) -> None:
    assume(len(evidence) <= 4)
    base = _resolutions(evidence)
    for perm in itertools.permutations(evidence):
        assert _resolutions(list(perm)) == base


def test_resolving_twice_gives_the_same_resolution() -> None:
    evidence = [rec("E1", "100000000", "sec"), rec("E2", "90000000", "fmp")]
    assert _resolutions(evidence) == _resolutions(evidence)


def test_a_derived_figure_is_only_acceptable_as_its_own_calculation_record() -> None:
    """The mean of two sources is not a resolution; it would have to arrive as a CalcRecord."""
    evidence = [rec("E1", "100000000", "fmp"), rec("E2", "130000000", "yahoo")]
    (res,) = _resolutions(evidence)
    assert res.method is ResolutionMethod.RANGE_REPORTED
    assert "$115 million" not in res.disclosure_text
    assert set(res.chosen_evidence) == {"E1", "E2"}


# ===================================================================================== stance
def _stance_conflict(members: tuple[str, ...]) -> Conflict:
    return Conflict(
        conflict_id="cf_stance1",
        entity_id="MSFT",
        metric="Sentiment",
        kind=ConflictKind.STANCE,
        topic="overall",
        members=members,
        cause_candidates=(ConflictCause.TRUE_DISAGREEMENT,),
        detected_by="stance",
    )


def test_a_stance_conflict_is_presented_not_decided() -> None:
    texts = {
        "E1": rec("E1", None, "reuters", kind="textual", text="Revenue beat.", metric="Sentiment"),
        "E2": rec("E2", None, "sec", kind="textual", text="Outlook cut.", metric="Sentiment"),
    }
    assert texts["E1"].kind is EvidenceKind.TEXTUAL
    res = RIG.resolver.resolve(_stance_conflict(("E1", "E2")), texts, now=NOW)
    assert res.method is ResolutionMethod.UNRESOLVED
    assert res.cause is ConflictCause.TRUE_DISAGREEMENT
    assert res.chosen_evidence == res.rejected_evidence == ()
    assert res.confidence == RIG.config.confidence.unresolved_confidence
    assert "opposing positions" in res.disclosure_text
    assert "neither is preferred" in res.disclosure_text
    assert "Reuters" in res.disclosure_text
    assert "E1" in res.rationale
    assert res.residual_uncertainty


# ====================================================================================== errors
def test_a_conflict_naming_evidence_that_is_not_held_is_refused() -> None:
    (conflict,) = RIG.conflicts(rec("E1", "100000000", "sec"), rec("E2", "90000000", "fmp"))
    with pytest.raises(SynthesisError, match="not held"):
        RIG.resolver.resolve(conflict, {"E1": rec("E1", "100000000", "sec")}, now=NOW)


def test_a_template_missing_a_field_raises_instead_of_rendering_a_hole() -> None:
    with pytest.raises(SynthesisError, match="needs a field"):
        render(ResolutionMethod.HIGHEST_TIER, subject="x")


def test_every_method_has_a_template() -> None:
    assert set(TEMPLATES) == set(ResolutionMethod)


def test_a_record_without_a_quantity_cannot_be_shown() -> None:
    with pytest.raises(SynthesisError, match="no quantity"):
        format_value(make_evidence("E9", None, kind="textual", text="x"))


# ============================================================================ value formatting
@pytest.mark.parametrize(
    ("value", "unit", "scale_kw", "shown"),
    [
        ("61000000000", "currency", {}, "$61 billion"),
        ("355600000", "currency", {}, "$355.6 million"),
        ("-4224000000", "currency", {}, "-$4.224 billion"),
        ("2500000000000", "currency", {}, "$2.5 trillion"),
        ("950", "currency", {}, "$950"),
        ("18.5", "percent", {"currency": None}, "18.5%"),
        ("0.17", "per_share", {}, "$0.17 per share"),
        ("1250", "count", {"currency": None}, "1250"),
    ],
)
def test_values_are_shown_in_plain_words(
    value: str, unit: str, scale_kw: dict[str, object], shown: str
) -> None:
    assert format_value(rec("E1", value, unit=unit, **scale_kw)) == shown  # type: ignore[arg-type]


def test_another_currency_is_prefixed_by_its_code() -> None:
    assert format_value(rec("E1", "5000000", currency="EUR")) == "EUR 5 million"
