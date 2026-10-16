"""``config/drafter.yaml`` loads, validates and scales a section's depth (P37)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.draft_config import load_drafter_config
from ara.config import project_root
from ara.errors import ConfigError

SHIPPED = project_root() / "config" / "drafter.yaml"


def raw() -> dict[str, Any]:
    return yaml.safe_load(SHIPPED.read_text("utf-8"))  # type: ignore[no-any-return]


def write(tmp_path: Path, document: dict[str, Any]) -> Path:
    (tmp_path / "drafter.yaml").write_text(yaml.safe_dump(document), encoding="utf-8")
    return tmp_path


def test_the_shipped_configuration_loads() -> None:
    cfg = load_drafter_config()
    assert cfg.financial.headline_metrics[0] == "Revenue"
    assert cfg.outlook.assumptions
    assert cfg.profile.executive_scope == "executive_officer"


def test_depth_grows_with_the_page_target_between_a_floor_and_a_ceiling() -> None:
    cfg = load_drafter_config()
    sizes = [cfg.budget(pages, 10) for pages in (1, 2, 5, 10, 20, 60)]
    assert sizes == sorted(sizes)
    assert sizes[0] == cfg.depth.floor
    assert sizes[-1] == cfg.depth.ceiling
    assert cfg.budget(5, 0) >= cfg.depth.floor  # no content section does not divide by zero


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["depth"].update(floor=20, ceiling=3), "floor exceeds"),
        (lambda d: d["financial"].update(headline_metrics=[]), "invalid"),
        (lambda d: d["outlook"].update(assumptions=[]), "invalid"),
        (lambda d: d.pop("summary"), "invalid"),
        (lambda d: d["depth"].update(statements_per_page=0), "invalid"),
    ],
)
def test_an_invalid_configuration_is_refused_with_its_file_named(
    tmp_path: Path, mutate: Any, message: str
) -> None:
    document = raw()
    mutate(document)
    with pytest.raises(ConfigError, match=message):
        load_drafter_config(write(tmp_path, document))


def test_a_missing_or_unreadable_file_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_drafter_config(tmp_path)
    (tmp_path / "drafter.yaml").write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read"):
        load_drafter_config(tmp_path)
