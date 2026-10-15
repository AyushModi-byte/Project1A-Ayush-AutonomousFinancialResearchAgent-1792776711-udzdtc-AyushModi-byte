"""The seeded-error suite as tests (P31 acceptance: every seeded error caught; controls clean)."""

from __future__ import annotations

import pytest

from tests.unit.verify_seeded_cases import CASES, CLASSES, CONTROLS, Case, run_case


def _id(case: Case) -> str:
    return f"{case.error_class}: {case.name}"


@pytest.mark.parametrize("case", CASES, ids=_id)
async def test_every_seeded_error_is_caught(case: Case) -> None:
    assert await run_case(case) == []


@pytest.mark.parametrize("case", CONTROLS, ids=_id)
async def test_every_control_passes_untouched(case: Case) -> None:
    assert await run_case(case) == []


def test_the_suite_covers_all_eight_classes_with_several_cases_each() -> None:
    by_class = {c: sum(1 for case in CASES if case.error_class == c) for c in CLASSES}
    assert set(by_class) == set(CLASSES)
    assert all(count >= 2 for count in by_class.values()), by_class


async def test_the_per_class_catch_rate_is_one_hundred_percent(
    capsys: pytest.CaptureFixture[str],
) -> None:
    rates: dict[str, tuple[int, int]] = {}
    for case in CASES:
        caught = not await run_case(case)
        done, total = rates.get(case.error_class, (0, 0))
        rates[case.error_class] = (done + caught, total + 1)
    with capsys.disabled():
        print("\nseeded-error catch rate by class")  # noqa: T201
        for name in CLASSES:
            done, total = rates[name]
            print(f"  {name:<18} {done}/{total}  {100 * done / total:.0f}%")  # noqa: T201
        print(f"  {'ALL':<18} {sum(d for d, _ in rates.values())}/{len(CASES)}")  # noqa: T201
    assert all(done == total for done, total in rates.values()), rates


@pytest.mark.parametrize("case", [*CASES, *CONTROLS], ids=_id)
async def test_what_survives_is_a_fixed_point_and_every_figure_has_a_source(case: Case) -> None:
    """Acceptance: no numeric claim survives without evidence or a calculation id.

    Whatever a case leaves standing must (a) cite sources that all exist, (b) pass verification
    again with no removal and no further correction, and (c) if it states a figure, name a source.
    """
    from tests.unit.verify_support import store, verify
    from verification.figures import extract_figures

    pipeline = case.pipeline() if case.pipeline else None
    first = await verify(case.claims, calcs=case.calcs, pipeline=pipeline)
    known = {e.evidence_id for e in store()} | {c.calc_id for c in case.calcs}
    survivors = list(first.outcome.claims)
    for survivor in survivors:
        assert set(survivor.evidence_ids) | set(survivor.calc_ids) <= known
        if extract_figures(survivor.text, bare_floor=1000) or survivor.numeric is not None:
            assert survivor.is_grounded
    if survivors:
        again = await verify(survivors, calcs=case.calcs, pipeline=pipeline)
        assert {r.verdict.value for r in again.outcome.results} <= {
            "verified",
            "downgraded",
            "unverifiable",
        }
        assert [c.text for c in again.outcome.claims] == [c.text for c in survivors]
