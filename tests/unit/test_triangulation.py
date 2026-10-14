"""Independence groups and triangulation (P29; PRD §39; config/source_origins.yaml)."""

from __future__ import annotations

import itertools
from decimal import Decimal

import pytest
import yaml
from pydantic import ValidationError

from ara.models.enums import TriangulationOutcome
from ara.models.evidence import Evidence
from ara.models.synthesis import Triangulation
from ara.origins import load_origin_map
from synthesis.independence import agreement_clusters, by_origin, independent_support
from tests.unit.conflict_support import make_evidence, make_period
from tests.unit.resolution_support import ROOT, Rig, rec

RIG = Rig.build()
ORIGINS = load_origin_map()


# ================================================================================ independence
def test_a_providers_api_and_its_website_are_one_origin() -> None:
    api, web = rec("E1", "1", "fmp"), rec("E2", "1", "fmp_web")
    assert ORIGINS.for_provenance(api.source).id == ORIGINS.for_provenance(web.source).id == "fmp"


def test_a_subdomain_of_a_listed_host_is_that_origin_but_a_syndicator_is_not() -> None:
    yahoo = rec("E1", "1", "yahoo")  # query1.finance.yahoo.com
    assert ORIGINS.for_provenance(yahoo.source).id == "yahoo_finance"
    syndicated = rec("E2", "1", "reuters", url="https://news.yahoo.com/a")
    assert ORIGINS.for_provenance(syndicated.source).id == "domain:news.yahoo.com"


def test_different_aggregators_are_different_origins() -> None:
    ids = {
        ORIGINS.for_provenance(rec(f"E{i}", "1", o).source).id
        for i, o in enumerate(["fmp", "yahoo", "av", "sec"])
    }
    assert ids == {"fmp", "yahoo_finance", "alpha_vantage", "sec_edgar"}


def test_a_filing_with_an_accession_but_no_url_is_sec_and_a_bare_tool_is_its_own_origin() -> None:
    filing = make_evidence("E1", "1", accession="0000000000-26-000001", url="")
    filing = filing.model_copy(update={"source": filing.source.model_copy(update={"url": None})})
    assert ORIGINS.for_provenance(filing.source).id == "sec_edgar"
    bare = make_evidence("E2", "1")
    bare = bare.model_copy(update={"source": bare.source.model_copy(update={"url": None})})
    assert ORIGINS.for_provenance(bare.source).id == "tool:test"


def test_records_group_by_origin_in_a_stable_order() -> None:
    items = [rec("E3", "1", "yahoo"), rec("E1", "1", "fmp"), rec("E2", "1", "fmp_web")]
    groups = by_origin(items, ORIGINS)
    assert list(groups) == ["fmp", "yahoo_finance"]
    assert [e.evidence_id for e in groups["fmp"][1]] == ["E1", "E2"]


def test_mirrors_add_no_independent_support() -> None:
    items = [rec("E1", "100", "fmp"), rec("E2", "100", "fmp_web")]
    assert independent_support(items[0], items, ORIGINS, RIG.comparator) == 1
    items.append(rec("E3", "100", "yahoo"))
    assert independent_support(items[0], items, ORIGINS, RIG.comparator) == 2


def test_a_disagreeing_origin_gives_no_support() -> None:
    items = [rec("E1", "100", "fmp"), rec("E2", "200", "yahoo")]
    assert independent_support(items[0], items, ORIGINS, RIG.comparator) == 1


def test_clusters_put_agreeing_origins_together_largest_first_whatever_the_order() -> None:
    items = [rec("E1", "100000", "fmp"), rec("E2", "100200", "yahoo"), rec("E3", "80000", "av")]
    want = [["fmp", "yahoo_finance"], ["alpha_vantage"]]
    for perm in itertools.permutations(items):
        assert agreement_clusters(list(perm), ORIGINS, RIG.comparator) == want


def test_agreement_is_judged_against_the_cluster_seed_not_chained() -> None:
    """100, 100.9 and 101.8: each neighbour is within 1% of the next, but 100 and 101.8 are not."""
    items = [rec("E1", "10000", "sec"), rec("E2", "10090", "fmp"), rec("E3", "10180", "yahoo")]
    clusters = agreement_clusters(items, ORIGINS, RIG.comparator)
    assert clusters == [["sec_edgar", "fmp"], ["yahoo_finance"]]


def test_the_fact_checker_still_exports_the_origin_map() -> None:
    from tools import fc_config

    assert fc_config.OriginMap is type(ORIGINS)
    assert fc_config.load_origin_map().for_provider("fmp") is not None


# ================================================================================ triangulation
def _tri(*evidence: Evidence) -> list[Triangulation]:
    return list(RIG.triangulator.triangulate(list(evidence)))


def test_two_independent_origins_that_agree_are_high() -> None:
    (t,) = _tri(rec("E1", "100000000", "sec"), rec("E2", "100400000", "fmp"))
    assert t.outcome is TriangulationOutcome.HIGH
    assert t.agreed
    assert (t.agreeing_count, t.independent_origins) == (2, 2)
    assert t.confidence_cap is None
    assert "2 independent origins agree" in (t.note or "")
    assert "of the 3 independent origins sought" in (t.note or "")


def test_agreement_uses_the_detection_rule_including_rounding() -> None:
    """$60.9 billion and $61.0 billion agree; so do 0.17 and 0.174 (two precisions of one value)."""
    (t,) = _tri(
        rec("E1", "60900000000", "fmp", as_reported="$60.9 billion"),
        rec("E2", "61000000000", "sec", as_reported="$61.0 billion"),
    )
    assert t.outcome is TriangulationOutcome.HIGH
    (e,) = _tri(
        rec("E3", "0.17", "fmp", metric="EPSDiluted", unit="per_share"),
        rec("E4", "0.174", "yahoo", metric="EPSDiluted", unit="per_share"),
    )
    assert e.outcome is TriangulationOutcome.HIGH


def test_three_origins_none_agreeing_is_a_range_with_its_bounds_never_an_average() -> None:
    (t,) = _tri(
        rec("E1", "100000000", "sec"), rec("E2", "90000000", "fmp"), rec("E3", "70000000", "yahoo")
    )
    assert t.outcome is TriangulationOutcome.RANGE
    assert (t.low, t.high) == (Decimal(70_000_000), Decimal(100_000_000))
    assert not t.agreed
    assert t.agreeing_count == 1


def test_one_origin_is_single_source_with_a_cap_by_kind_of_origin() -> None:
    cfg = RIG.config.confidence
    (primary,) = _tri(rec("E1", "100", "sec"))
    assert primary.outcome is TriangulationOutcome.SINGLE_SOURCE
    assert primary.single_source
    assert primary.confidence_cap == cfg.single_primary_cap
    (relay,) = _tri(rec("E2", "100", "fmp", metric="Revenue"), rec("E3", "100", "fmp_web"))
    assert relay.single_source
    assert relay.confidence_cap == cfg.single_other_cap
    assert "through 2 records" in (relay.note or "")


def test_a_lone_figure_of_a_non_critical_metric_is_not_triangulated() -> None:
    assert _tri(rec("E1", "100", "sec", metric="Goodwill")) == []
    assert len(_tri(rec("E1", "100", "sec", metric="Revenue"))) == 1


def test_a_segment_figure_is_never_corroborated_by_a_consolidated_one() -> None:
    found = _tri(
        rec("E1", "1000", "sec", scope="consolidated"), rec("E2", "400", "fmp", scope="Gaming")
    )
    assert [t.outcome for t in found] == [TriangulationOutcome.SINGLE_SOURCE] * 2


def test_different_periods_are_triangulated_separately() -> None:
    found = _tri(
        rec("E1", "100", "sec", period="FY2023"),
        rec("E2", "100", "fmp", period="FY2023"),
        rec("E3", "90", "sec", period="FY2024"),
        rec("E4", "90", "fmp", period="FY2024"),
    )
    assert {t.period.fiscal_label for t in found} == {"FY2023", "FY2024"}
    assert all(t.outcome is TriangulationOutcome.HIGH for t in found)


def test_triangulation_ids_are_derived_and_the_result_is_order_independent() -> None:
    items = [rec("E1", "100", "sec"), rec("E2", "100", "fmp"), rec("E3", "55", "yahoo")]
    base = _tri(*items)
    for perm in itertools.permutations(items):
        assert _tri(*perm) == base
    assert base[0].triangulation_id.startswith("tri_")


def test_the_tolerance_matches_detection() -> None:
    (t,) = _tri(rec("E1", "100", "sec"), rec("E2", "100", "fmp"))
    assert t.tolerance == Decimal("0.01")


# ==================================================================================== the model
def _fields(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "triangulation_id": "tri1",
        "entity_id": "MSFT",
        "metric": "Revenue",
        "period": make_period(),
        "evidence_ids": ("E1", "E2"),
        "independent_origins": 2,
        "agreeing_count": 1,
        "tolerance": Decimal("0.01"),
        "agreed": False,
        "low": Decimal(1),
        "high": Decimal(2),
    }
    base.update(kw)
    return base


def test_the_outcome_is_derived_from_the_counts() -> None:
    assert Triangulation(**_fields()).outcome is TriangulationOutcome.RANGE  # type: ignore[arg-type]
    high = Triangulation(**_fields(agreed=True, agreeing_count=2))  # type: ignore[arg-type]
    assert high.outcome is TriangulationOutcome.HIGH


def test_a_range_must_carry_its_bounds() -> None:
    with pytest.raises(ValidationError, match="low and high"):
        Triangulation(**_fields(low=None, high=None))  # type: ignore[arg-type]


def test_origin_weights_are_documented_in_the_config() -> None:
    raw = yaml.safe_load((ROOT / "config" / "resolution.yaml").read_text(encoding="utf-8"))
    assert raw["triangulation"]["min_independent_origins"] == 2  # PRD §39
