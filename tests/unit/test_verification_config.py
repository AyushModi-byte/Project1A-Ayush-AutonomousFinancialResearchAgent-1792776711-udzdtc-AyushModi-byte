"""The verification configuration is validated at load time (P31)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from ara.config import project_root
from ara.errors import ConfigError
from verification.config import load_verification_config
from verification.models import IssueCode, Severity

SRC = project_root() / "config" / "verification.yaml"


def write(tmp_path: Path, mutate: object) -> Path:
    raw = yaml.safe_load(SRC.read_text("utf-8"))
    assert callable(mutate)
    mutate(raw)
    (tmp_path / "verification.yaml").write_text(yaml.safe_dump(raw), "utf-8")
    return tmp_path


def test_the_shipped_configuration_loads_and_covers_every_finding_code() -> None:
    config = load_verification_config()
    assert set(config.severity) == set(IssueCode)
    assert config.numeric.tolerance_pct == 1
    assert config.single_source.min_independent_origins == 2


def test_the_policy_and_single_source_findings_have_the_severities_the_spec_needs() -> None:
    config = load_verification_config()
    assert config.severity_of(IssueCode.POLICY_RECOMMENDATION) is Severity.BLOCK
    assert config.severity_of(IssueCode.POLICY_PREDICTION) is Severity.BLOCK
    assert config.severity_of(IssueCode.SINGLE_SOURCE) is Severity.DOWNGRADE
    assert config.severity_of(IssueCode.UNMAPPED) is Severity.BLOCK


def test_a_missing_severity_is_refused(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["severity"].pop("unmapped"))
    with pytest.raises(ConfigError, match="unmapped"):
        load_verification_config(folder)


def test_an_invalid_pattern_is_refused(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["policy"]["recommendation_patterns"].append("(["))
    with pytest.raises(ConfigError, match="invalid pattern"):
        load_verification_config(folder)


def test_a_tolerance_above_the_rounding_ceiling_is_refused(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["numeric"].update(tolerance_pct=9))
    with pytest.raises(ConfigError, match="tolerance_pct"):
        load_verification_config(folder)


def test_an_unknown_key_is_refused(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw.update(surprise=1))
    with pytest.raises(ConfigError):
        load_verification_config(folder)


def test_a_missing_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_verification_config(tmp_path)


def test_single_source_caps_must_be_ordered(tmp_path: Path) -> None:
    folder = write(tmp_path, lambda raw: raw["single_source"].update(cap_other=0.9))
    with pytest.raises(ConfigError, match="cap_other"):
        load_verification_config(folder)


def test_the_loop_bound_in_the_graph_is_the_blueprints_two() -> None:
    from graph.config import load_graph_config

    assert load_graph_config().routing.max_corrections == 2
