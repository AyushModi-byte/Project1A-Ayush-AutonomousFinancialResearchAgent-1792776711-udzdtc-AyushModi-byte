"""query_analysis.yaml validation and the P21 additions to QueryProfile."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.query_config import QueryAnalysisConfig, load_query_analysis_config
from ara.config import project_root
from ara.errors import ConfigError
from ara.models.enums import QueryType, ReportSection
from ara.models.planning import QueryProfile

RAW = yaml.safe_load((project_root() / "config" / "query_analysis.yaml").read_text("utf-8"))


def write(tmp_path: Path, mutate: Callable[[dict[str, Any]], object]) -> Path:
    raw = yaml.safe_load(yaml.safe_dump(RAW))
    mutate(raw)
    (tmp_path / "query_analysis.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    return tmp_path


def test_the_shipped_config_loads_and_covers_every_query_type() -> None:
    cfg = load_query_analysis_config()
    assert isinstance(cfg, QueryAnalysisConfig)
    assert set(cfg.default_sections) == set(QueryType)
    assert set(cfg.complexity.base) == set(QueryType)
    assert {cue.type for cue in cfg.type_cues} <= set(QueryType)


def test_every_alias_and_segment_parent_is_a_name_the_sec_table_can_resolve() -> None:
    """An alias must not point at nothing (it would silently yield an unresolved company)."""
    from tests.unit.query_support import table

    cfg = load_query_analysis_config()
    targets = set(cfg.aliases.values()) | {s.parent for s in cfg.segments}
    unresolved = [t for t in sorted(targets) if table().match_name(t).registrant is None]
    assert unresolved == []


def test_no_phrase_is_listed_under_two_query_types() -> None:
    seen: dict[str, QueryType] = {}
    for cue in load_query_analysis_config().type_cues:
        for phrase in cue.phrases:
            assert phrase not in seen, f"{phrase!r} is in {seen[phrase]} and {cue.type}"
            seen[phrase] = cue.type


def test_a_missing_file_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_query_analysis_config(tmp_path)


def test_malformed_yaml_is_a_configuration_error(tmp_path: Path) -> None:
    (tmp_path / "query_analysis.yaml").write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read"):
        load_query_analysis_config(tmp_path)


def test_a_query_type_without_default_sections_is_rejected(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["default_sections"].pop("risk"))
    with pytest.raises(ConfigError, match="default_sections"):
        load_query_analysis_config(folder)


def test_an_unknown_section_name_is_rejected(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["default_sections"]["risk"].append("not_a_section"))
    with pytest.raises(ConfigError, match="default_sections"):
        load_query_analysis_config(folder)


def test_a_missing_complexity_base_is_rejected(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["complexity"]["base"].pop("earnings"))
    with pytest.raises(ConfigError, match="complexity"):
        load_query_analysis_config(folder)


def test_a_complexity_base_outside_one_to_five_is_rejected(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["complexity"]["base"].update(earnings=6))
    with pytest.raises(ConfigError, match="1-5"):
        load_query_analysis_config(folder)


def test_a_signal_in_both_temporal_lists_is_rejected(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["temporal"]["weak"].update(pending_ma=["x"]))
    with pytest.raises(ConfigError, match="both strong and weak"):
        load_query_analysis_config(folder)


def test_a_missing_ambiguity_weight_is_rejected(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["ambiguity"]["weights"].pop("vague_scope"))
    with pytest.raises(ConfigError, match=r"ambiguity\.weights"):
        load_query_analysis_config(folder)


def test_a_depth_factor_above_one_is_rejected_because_scaling_only_reduces(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["intake"]["format_factor"].update(data_table=1.5))
    with pytest.raises(ConfigError, match="depth factors"):
        load_query_analysis_config(folder)


def test_an_intake_map_missing_a_format_is_rejected(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["intake"]["format_factor"].pop("risk_alert"))
    with pytest.raises(ConfigError, match="format_factor"):
        load_query_analysis_config(folder)


def test_an_unknown_key_is_rejected(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw.update(surprise=1))
    with pytest.raises(ConfigError, match=r"surprise|invalid"):
        load_query_analysis_config(folder)


# ---------------------------------------------------------------------------- QueryProfile (P21)
def profile(**kwargs: object) -> QueryProfile:
    return QueryProfile(query_type=QueryType.RISK, complexity=2, ambiguity=0.0, **kwargs)  # type: ignore[arg-type]


def test_the_new_profile_fields_default_to_empty() -> None:
    p = profile()
    assert p.requested_sections == ()
    assert p.unresolved_entities == ()
    assert p.temporal_signals == ()
    assert p.as_of_date is None
    assert not p.temporal_sensitivity


def test_a_time_sensitive_profile_must_carry_an_as_of_date() -> None:
    with pytest.raises(ValueError, match="as_of_date"):
        profile(temporal_sensitivity=True)
    ok = profile(
        temporal_sensitivity=True, as_of_date=date(2026, 10, 9), temporal_signals=("intraday",)
    )
    assert ok.as_of_date == date(2026, 10, 9)


def test_requested_sections_are_validated_against_the_report_vocabulary() -> None:
    assert profile(requested_sections=(ReportSection.SOURCES,)).requested_sections
    with pytest.raises(ValueError, match="requested_sections"):
        profile(requested_sections=("not_a_section",))


def test_the_older_profile_shape_still_validates() -> None:
    """P20 and earlier build profiles without the new fields."""
    assert QueryProfile(query_type=QueryType.RISK, complexity=1, ambiguity=0.0).complexity == 1


def test_an_ambiguity_weight_above_one_is_rejected(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["ambiguity"]["weights"].update(vague_scope=1.5))
    with pytest.raises(ConfigError, match="within 0-1"):
        load_query_analysis_config(folder)
