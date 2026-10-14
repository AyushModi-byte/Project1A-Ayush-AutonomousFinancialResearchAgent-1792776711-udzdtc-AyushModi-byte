"""Confidence: tier x extraction x corroboration - penalties, and calculation propagation (P29)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from ara.errors import ConfigError
from ara.origins import load_origin_map
from synthesis.confidence import ConfidenceModel, combine
from synthesis.normalize.tiers import load_tier_table
from synthesis.resolution_config import load_resolution_config
from tests.unit.conflict_support import RETRIEVED
from tests.unit.resolution_support import NOW, ROOT, calc, rec

CFG = load_resolution_config()
MODEL = ConfidenceModel(CFG.confidence, load_tier_table(), load_origin_map())
ORIGINS = ["sec", "fmp", "yahoo", "av", "reuters", "issuer"]


def _score(
    origin: str = "fmp",
    *,
    n: int = 2,
    tier: int | None = None,
    extraction: float = 1.0,
    penalty: float = 0.0,
    age_days: int = 0,
) -> float:
    kw: dict[str, object] = {"extraction": extraction, "penalty": penalty}
    if tier is not None:
        kw["tier"] = tier
    if age_days:
        kw["retrieved"] = NOW - timedelta(days=age_days)
    return MODEL.score(rec("E1", "100", origin, **kw), independent_origins=n, now=NOW).value


# ================================================================================= the formula
def test_the_formula_is_tier_times_extraction_times_corroboration_minus_penalties() -> None:
    cfg = CFG.confidence
    got = MODEL.score(
        rec("E1", "100", "fmp", extraction=0.9, penalty=0.2), independent_origins=2, now=NOW
    )
    weight = load_tier_table().weight(2)
    expected = weight * 0.9 * (1 + cfg.corroboration_bonus) - 0.2
    assert got.value == pytest.approx(expected)
    assert got.penalties == {"fallback": 0.2}
    assert "tier weight" in got.describe()


def test_corroboration_by_a_second_origin_raises_confidence_and_lifts_the_single_source_cap() -> (
    None
):
    one, two = _score(n=1), _score(n=2)
    assert one <= CFG.confidence.single_other_cap  # a relay is capped lower than a primary
    assert two > one


def test_a_single_primary_origin_is_capped_below_a_corroborated_one() -> None:
    assert _score("sec", n=1) == pytest.approx(CFG.confidence.single_primary_cap)
    assert _score("sec", n=2) == pytest.approx(CFG.confidence.max_confidence)


def test_the_tools_own_fallback_penalty_is_used_when_it_exceeds_the_floor() -> None:
    floor = CFG.confidence.penalties.fallback
    got = MODEL.score(rec("E1", "100", penalty=floor + 0.2), independent_origins=2, now=NOW)
    assert got.penalties["fallback"] == pytest.approx(floor + 0.2)
    small = MODEL.score(rec("E1", "100", penalty=0.01), independent_origins=2, now=NOW)
    assert small.penalties["fallback"] == pytest.approx(floor)


def test_stale_evidence_is_penalised_only_after_the_configured_age() -> None:
    limit = CFG.confidence.stale_after_days
    assert _score(age_days=limit) == _score()
    assert _score(age_days=limit + 1) < _score()


def test_the_score_never_leaves_zero_to_the_ceiling() -> None:
    assert _score(tier=5, extraction=0.0, penalty=1.0) == 0.0
    assert _score("sec", n=5) <= CFG.confidence.max_confidence


# ============================================================================== monotonicity
@settings(max_examples=60, deadline=None)
@given(
    st.sampled_from(ORIGINS),
    st.integers(1, 5),
    st.floats(0.0, 1.0),
    st.integers(1, 4),
    st.integers(1, 4),
)
def test_a_better_tier_or_more_corroboration_never_lowers_confidence(
    origin: str, n: int, extraction: float, t1: int, t2: int
) -> None:
    better, worse = sorted((t1, t2))
    assert _score(origin, n=n, tier=better, extraction=extraction) >= _score(
        origin, n=n, tier=worse, extraction=extraction
    )
    assert _score(origin, n=n + 1, extraction=extraction) >= _score(
        origin, n=n, extraction=extraction
    )


@settings(max_examples=60, deadline=None)
@given(
    st.sampled_from(ORIGINS),
    st.integers(1, 5),
    st.floats(0.0, 1.0),
    st.floats(0.0, 1.0),
    st.floats(0.0, 1.0),
)
def test_higher_extraction_confidence_raises_and_a_penalty_never_raises_confidence(
    origin: str, n: int, e1: float, e2: float, penalty: float
) -> None:
    lo, hi = sorted((e1, e2))
    assert _score(origin, n=n, extraction=lo) <= _score(origin, n=n, extraction=hi)
    assert _score(origin, n=n, penalty=penalty) <= _score(origin, n=n)
    assert _score(origin, n=n, age_days=400) <= _score(origin, n=n)


# ====================================================================== calculation propagation
@settings(max_examples=80, deadline=None)
@given(st.lists(st.floats(0.0, 1.0), min_size=1, max_size=8))
def test_a_calculation_is_no_more_certain_than_its_weakest_input(values: list[float]) -> None:
    got = combine(values)
    assert got == min(values)
    assert all(got <= v for v in values)
    assert combine(list(reversed(values))) == got


def test_combining_nothing_is_refused() -> None:
    with pytest.raises(ValueError, match="at least one"):
        combine([])


def test_a_calculation_with_an_unscored_input_has_zero_confidence() -> None:
    record = calc("C1", ["E1", "E2"])
    assert MODEL.calculation(record, {"E1": 0.9, "E2": 0.6}) == (0.6, ())
    assert MODEL.calculation(record, {"E1": 0.9}) == (0.0, ("E2",))


# ==================================================================================== config
def _config_dir(tmp_path: Path, mutate: dict[str, object]) -> Path:
    raw = yaml.safe_load((ROOT / "config" / "resolution.yaml").read_text(encoding="utf-8"))
    raw["confidence"].update(mutate)
    (tmp_path / "resolution.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    return tmp_path


def test_caps_must_be_ordered(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="caps must satisfy"):
        load_resolution_config(_config_dir(tmp_path, {"single_other_cap": 0.9}))


def test_an_unknown_key_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_resolution_config(_config_dir(tmp_path, {"mystery": 1}))


def test_the_policy_numbers_shared_with_the_fact_checker_are_equal() -> None:
    """One quantity, one value: config/fact_check.yaml and config/resolution.yaml must not drift."""
    fc = yaml.safe_load((ROOT / "config" / "fact_check.yaml").read_text(encoding="utf-8"))[
        "confidence"
    ]
    cfg = CFG.confidence
    assert cfg.corroboration_bonus == fc["corroboration_bonus"]
    assert cfg.single_primary_cap == fc["single_primary_cap"]
    assert cfg.single_other_cap == fc["single_other_cap"]
    assert cfg.max_confidence == fc["verified_cap"]


def test_the_retrieval_instant_used_by_the_builders_is_not_stale() -> None:
    assert NOW == RETRIEVED
    assert RETRIEVED.tzinfo is UTC
    assert isinstance(RETRIEVED, datetime)


def test_a_lone_relay_loses_the_single_source_penalty_not_only_the_cap() -> None:
    """Tier 4 weighs 0.50; alone it is 0.50 - 0.15, which the 0.50 cap does not hide."""
    weight = load_tier_table().weight(4)
    assert _score("reuters", n=1) == pytest.approx(weight - CFG.confidence.penalties.single_source)
