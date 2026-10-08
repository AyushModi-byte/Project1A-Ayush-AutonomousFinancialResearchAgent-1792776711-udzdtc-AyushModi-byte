"""Validation of the three disambiguation policy files (P22)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.disambig_config import (
    load_defaults,
    load_disambiguation_config,
    load_reference_facts,
)
from ara.config import project_root
from ara.errors import ConfigError
from tests.unit.disambig_support import raw_yaml

Mutate = Callable[[dict[str, Any]], object]


def write(tmp_path: Path, name: str, mutate: Mutate) -> Path:
    raw = raw_yaml(name)
    mutate(raw)
    (tmp_path / name).write_text(yaml.safe_dump(raw), encoding="utf-8")
    return tmp_path


def test_the_shipped_files_load() -> None:
    cfg = load_disambiguation_config()
    assert cfg.decision.ask_ambiguity == 0.75  # PRD §15
    defaults = load_defaults()
    assert {p.id for p in defaults.packs} == {"us_banks", "markets"}
    assert {p.key for p in defaults.entity_packs} == {"amazon", "meta", "alphabet"}
    assert len(load_reference_facts().facts) == 2


def test_every_pack_has_a_primary_that_is_its_likeliest_reading_and_priors_summing_to_one() -> None:
    defaults = load_defaults()
    for pack in (*defaults.packs, *defaults.entity_packs):
        assert sum(r.probability for r in pack.interpretations) == pytest.approx(1.0, abs=0.011)
        top = max(pack.interpretations, key=lambda r: r.probability)
        assert top.id == pack.primary


def test_the_banks_pack_follows_prd_15() -> None:
    pack = next(p for p in load_defaults().packs if p.id == "us_banks")
    primary = next(r for r in pack.interpretations if r.id == pack.primary)
    assert primary.companies == (
        "JPMorgan Chase",
        "Bank of America",
        "Citigroup",
        "Wells Fargo",
        "Goldman Sachs",
        "Morgan Stanley",
    )
    chosen = {a.dimension: a.chosen for a in pack.assumptions}
    assert "last two completed quarters" in chosen["time_window"]
    assert "30 days" in chosen["time_window"]
    for theme in ("earnings", "credit quality", "regulatory", "interest rates"):
        assert theme in chosen["metric_focus"]
    labels = {r.label for r in pack.interpretations}
    assert {"US regional banks", "Global banks"} <= labels


def test_the_packs_hold_no_tickers() -> None:
    """Identifiers come from the SEC table at run time, never from this file."""
    text = (project_root() / "config" / "disambiguation_defaults.yaml").read_text("utf-8")
    for ticker in ("JPM", "BAC", "WFC", "AMZN", "NVDA"):
        assert f'"{ticker}"' not in text


@pytest.mark.parametrize(
    ("name", "mutate", "message"),
    [
        (
            "disambiguation_defaults.yaml",
            lambda r: r["packs"][0]["interpretations"][0].update(probability=0.9),
            "sum to",
        ),
        (
            "disambiguation_defaults.yaml",
            lambda r: r["packs"][0].update(primary="regional"),
            "not the likeliest",
        ),
        (
            "disambiguation_defaults.yaml",
            lambda r: r["packs"][0].update(primary="nope"),
            "not a reading",
        ),
        (
            "disambiguation_defaults.yaml",
            lambda r: r["packs"][0]["interpretations"][0].update(tools=["made_up_tool"]),
            "manifest",
        ),
        (
            "disambiguation_defaults.yaml",
            lambda r: r["packs"][0]["assumptions"][0].update(dimension="vibes"),
            "unknown dimension",
        ),
        (
            "disambiguation_defaults.yaml",
            lambda r: r["packs"][0]["interpretations"][1].update(id="us_large_cap"),
            "duplicate",
        ),
        (
            "disambiguation_defaults.yaml",
            lambda r: r["dimension_defaults"].update(vibes=r["dimension_defaults"]["geography"]),
            "unknown dimensions",
        ),
        ("disambiguation_defaults.yaml", lambda r: r["packs"].append(r["packs"][0]), "unique"),
        (
            "disambiguation.yaml",
            lambda r: r["edge_cases"]["private_company"].update(exclude_tools=["ghost"]),
            "manifest",
        ),
        ("disambiguation.yaml", lambda r: r["decision"].update(ask_ambiguity=0), "ask_ambiguity"),
        ("disambiguation.yaml", lambda r: r["decision"].update(max_options=1), "max_options"),
        (
            "disambiguation.yaml",
            lambda r: r["confidence_caps"].update(private_company=1.5),
            "private_company",
        ),
        ("disambiguation.yaml", lambda r: r.update(surprise=1), "surprise"),
        (
            "reference_facts.yaml",
            lambda r: r["facts"][0].update(source_url="http://insecure.example"),
            "source_url",
        ),
        ("reference_facts.yaml", lambda r: r["facts"][0].pop("source_url"), "source_url"),
        ("reference_facts.yaml", lambda r: r["facts"].append(r["facts"][0]), "duplicate"),
    ],
)
def test_an_invalid_policy_is_a_configuration_error(
    tmp_path: Path, name: str, mutate: Mutate, message: str
) -> None:
    folder = write(tmp_path, name, mutate)
    loader = {
        "disambiguation.yaml": load_disambiguation_config,
        "disambiguation_defaults.yaml": load_defaults,
        "reference_facts.yaml": load_reference_facts,
    }[name]
    with pytest.raises(ConfigError, match=message):
        loader(folder)


def test_a_missing_or_malformed_file_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_defaults(tmp_path)
    (tmp_path / "reference_facts.yaml").write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read"):
        load_reference_facts(tmp_path)


def test_looking_up_an_unknown_fact_is_a_key_error() -> None:
    with pytest.raises(KeyError):
        load_reference_facts().get("nope")
