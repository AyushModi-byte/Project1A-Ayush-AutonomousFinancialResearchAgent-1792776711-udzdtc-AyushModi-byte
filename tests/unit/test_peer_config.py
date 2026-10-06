"""The peer policy and segment-mapping files: shipped values load, bad ones are refused (P13)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from ara.errors import ConfigError
from tools.peer_config import load_peer_policy, load_segment_mapping


def write(tmp_path: Path, document: Any, name: str = "x.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def shipped_policy() -> dict[str, Any]:
    return dict(
        yaml.safe_load(
            (Path(__file__).parents[2] / "config" / "peer_selection.yaml").read_text(
                encoding="utf-8"
            )
        )
    )


def shipped_segments() -> dict[str, Any]:
    return dict(
        yaml.safe_load(
            (Path(__file__).parents[2] / "config" / "peer_segments.yaml").read_text(
                encoding="utf-8"
            )
        )
    )


# ====================================================================================== policy
def test_the_shipped_policy_loads_with_the_documented_values() -> None:
    p = load_peer_policy()
    assert (p.selection.weights.sic, p.selection.weights.market_cap) == (0.6, 0.4)
    assert p.selection.min_sic_level == "major_group"
    assert p.selection.market_cap_span_decades == 2.0
    assert p.alignment.tolerance_days == 45
    assert p.matrix.default_metrics == (
        "Revenue",
        "NetIncome",
        "GrossMargin",
        "OperatingMargin",
        "NetMargin",
    )
    assert p.matrix.ascending_metrics == {"DebtToEquity", "InterestExpense"}
    assert p.matrix.derived_metrics["RevenueGrowthYoY"].operation == "growth"
    assert p.matrix.derived_metrics["SegmentOperatingMargin"].inputs == (
        "SegmentOperatingIncome",
        "SegmentRevenue",
    )


def test_weights_that_do_not_sum_to_one_are_refused(tmp_path: Path) -> None:
    doc = shipped_policy()
    doc["selection"]["weights"] = {"sic": 0.7, "market_cap": 0.4}
    with pytest.raises(ConfigError, match="sum to 1"):
        load_peer_policy(write(tmp_path, doc))


def test_a_sic_score_that_rises_as_the_match_loosens_is_refused(tmp_path: Path) -> None:
    doc = shipped_policy()
    doc["selection"]["sic_level_score"]["major_group"] = 0.9
    with pytest.raises(ConfigError, match="must not increase"):
        load_peer_policy(write(tmp_path, doc))


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("selection", "market_cap_span_decades"), 0),
        (("selection", "max_candidates"), 0),
        (("selection", "max_candidates"), 41),
        (("alignment", "tolerance_days"), -1),
        (("matrix", "default_metrics"), []),
        (("matrix", "max_peers"), 0),
    ],
)
def test_out_of_range_policy_values_are_refused(
    tmp_path: Path, path: tuple[str, str], value: Any
) -> None:
    doc = shipped_policy()
    doc[path[0]][path[1]] = value
    with pytest.raises(ConfigError):
        load_peer_policy(write(tmp_path, doc))


def test_a_missing_or_unreadable_policy_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read the peer configuration"):
        load_peer_policy(tmp_path / "nope.yaml")
    (tmp_path / "bad.yaml").write_text(": : :", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_peer_policy(tmp_path / "bad.yaml")


# ==================================================================================== segments
def test_the_shipped_segment_mapping_has_the_cloud_group_with_one_proxy() -> None:
    group = load_segment_mapping().groups["cloud_infrastructure"]
    by = {m.ticker: m for m in group.members}
    assert set(by) == {"AMZN", "MSFT", "GOOGL"}
    assert by["MSFT"].comparability == "proxy"
    assert "NOT separately disclosed" in by["MSFT"].caveats[0]
    assert by["AMZN"].comparability == by["GOOGL"].comparability == "reported_segment"
    assert (by["AMZN"].layout, by["GOOGL"].layout) == ("blocks", "rows")
    assert all(m.caveats for m in group.members)
    assert group.common_caveats


def test_every_member_names_the_labels_its_layout_needs() -> None:
    for group in load_segment_mapping().groups.values():
        for m in group.members:
            if m.layout == "blocks":
                assert m.revenue_label
                assert m.operating_income_label
            else:
                assert m.revenue_heading
                assert m.operating_income_heading


def test_a_blocks_member_without_its_row_labels_is_refused(tmp_path: Path) -> None:
    doc = shipped_segments()
    del doc["groups"]["cloud_infrastructure"]["members"][0]["revenue_label"]
    with pytest.raises(ConfigError, match="needs revenue_label"):
        load_segment_mapping(write(tmp_path, doc))


def test_a_rows_member_without_its_headings_is_refused(tmp_path: Path) -> None:
    doc = shipped_segments()
    del doc["groups"]["cloud_infrastructure"]["members"][2]["revenue_heading"]
    with pytest.raises(ConfigError, match="needs revenue_heading"):
        load_segment_mapping(write(tmp_path, doc))


def test_a_group_listing_a_ticker_twice_is_refused(tmp_path: Path) -> None:
    doc = shipped_segments()
    members = doc["groups"]["cloud_infrastructure"]["members"]
    members[1]["ticker"] = members[0]["ticker"]
    with pytest.raises(ConfigError, match="twice"):
        load_segment_mapping(write(tmp_path, doc))


def test_a_member_with_no_caveat_is_refused_because_comparability_must_be_stated(
    tmp_path: Path,
) -> None:
    doc = shipped_segments()
    doc["groups"]["cloud_infrastructure"]["members"][0]["caveats"] = []
    with pytest.raises(ConfigError):
        load_segment_mapping(write(tmp_path, doc))


def test_an_unknown_comparability_is_refused(tmp_path: Path) -> None:
    doc = shipped_segments()
    doc["groups"]["cloud_infrastructure"]["members"][0]["comparability"] = "identical"
    with pytest.raises(ConfigError):
        load_segment_mapping(write(tmp_path, doc))


def test_a_group_of_one_is_refused_there_is_nothing_to_compare(tmp_path: Path) -> None:
    doc = shipped_segments()
    doc["groups"]["cloud_infrastructure"]["members"] = doc["groups"]["cloud_infrastructure"][
        "members"
    ][:1]
    with pytest.raises(ConfigError):
        load_segment_mapping(write(tmp_path, doc))
