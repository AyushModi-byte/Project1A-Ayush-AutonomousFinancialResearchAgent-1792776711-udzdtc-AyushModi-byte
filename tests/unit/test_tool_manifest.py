"""Tests for the tool manifest (:mod:`tools.manifest`) and the shipped ``tools/manifest.yaml``.

The manifest is configuration that changes behaviour, so the tests fall into two halves: the loader
must reject anything it cannot interpret (a silently ignored key is how a disabled provider gets
called anyway), and the *shipped* file must stay consistent with the rest of the repository — its
provider keys against ``config/budgets.yaml``, its cache classes against ``config/ttl.yaml``, and
its tool ids against the twelve in Blueprint §6.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from ara.config import load_budgets_config, load_ttl_config
from ara.errors import ConfigError
from tools.manifest import (
    ManifestEntry,
    ToolManifest,
    UnlockRule,
    default_manifest_path,
    load_manifest,
)

#: The twelve tools Blueprint §6 specifies. Hardcoded here on purpose: this is the independent
#: statement of the requirement, so a tool quietly dropped from the manifest fails this test.
BLUEPRINT_TOOLS = frozenset(
    {
        "sec_filing_search",
        "web_search",
        "earnings_transcript",
        "financial_data_api",
        "news_sentiment",
        "vector_db_search",
        "vector_db_store",
        "company_profile",
        "peer_comparison",
        "report_generator",
        "fact_checker",
        "calculation_engine",
    }
)


def write(path: Path, payload: object) -> Path:
    """Write ``payload`` as YAML and return the path."""
    path.write_text(yaml.safe_dump(payload), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- loading
def test_the_shipped_manifest_loads() -> None:
    """The baseline: a manifest that cannot be read makes the registry unusable."""
    manifest = load_manifest()
    assert manifest.version == 1
    assert len(manifest.names) == 12


def test_the_default_path_points_inside_the_tools_package() -> None:
    """The file travels with the code, so a working directory cannot change which one loads."""
    assert default_manifest_path().name == "manifest.yaml"
    assert default_manifest_path().parent.name == "tools"


def test_a_missing_manifest_is_fatal(tmp_path: Path) -> None:
    """Running with unknown tool configuration is how a disabled provider gets called anyway."""
    with pytest.raises(ConfigError, match="is missing"):
        load_manifest(tmp_path / "absent.yaml")


def test_invalid_yaml_is_fatal(tmp_path: Path) -> None:
    """A truncated edit must stop the run rather than silently un-configure it."""
    path = tmp_path / "manifest.yaml"
    path.write_text("tools: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_manifest(path)


def test_a_non_mapping_manifest_is_fatal(tmp_path: Path) -> None:
    """A list at the top level is a different file format, not a manifest."""
    with pytest.raises(ConfigError, match="must contain a mapping"):
        load_manifest(write(tmp_path / "manifest.yaml", ["a", "b"]))


def test_an_unreadable_manifest_is_fatal(tmp_path: Path) -> None:
    """A directory where the file should be reports the path rather than an OSError."""
    path = tmp_path / "manifest.yaml"
    path.mkdir()
    with pytest.raises(ConfigError):
        load_manifest(path)


def test_an_unknown_key_is_rejected(tmp_path: Path) -> None:
    """A typo'd key that was ignored would look like a setting that had been applied."""
    payload = {"tools": {"echo": {"enabled": True, "tiemout_s": 5}}}
    with pytest.raises(ConfigError, match="is invalid"):
        load_manifest(write(tmp_path / "manifest.yaml", payload))


def test_an_unknown_top_level_key_is_rejected(tmp_path: Path) -> None:
    """Same reasoning one level up."""
    with pytest.raises(ConfigError, match="is invalid"):
        load_manifest(write(tmp_path / "manifest.yaml", {"tools": {}, "stale_if_eror": True}))


def test_an_invalid_tool_id_is_rejected(tmp_path: Path) -> None:
    """An id the registry could never match is a silent no-op entry."""
    with pytest.raises(ConfigError, match="not a valid registry id"):
        load_manifest(write(tmp_path / "manifest.yaml", {"tools": {"Echo-Tool": {}}}))


def test_a_tool_listing_itself_as_a_fallback_is_rejected(tmp_path: Path) -> None:
    """A chain that loops back cannot terminate."""
    payload = {"tools": {"echo": {"fallbacks": ["echo"]}}}
    with pytest.raises(ConfigError, match="lists itself"):
        load_manifest(write(tmp_path / "manifest.yaml", payload))


def test_an_out_of_range_unlock_challenge_is_rejected(tmp_path: Path) -> None:
    """There are eight challenges; a ninth would never unlock."""
    payload = {"tools": {"echo": {"unlock_after": {"challenge": 9}}}}
    with pytest.raises(ConfigError, match="is invalid"):
        load_manifest(write(tmp_path / "manifest.yaml", payload))


# --------------------------------------------------------------------------- entries
def test_an_entry_defaults_to_enabled() -> None:
    """A tool listed and not explicitly disabled is meant to run."""
    assert ManifestEntry().enabled is True


def test_every_other_field_defaults_to_none_meaning_keep_the_code_default() -> None:
    """``None`` must mean "inherit", so an unset key cannot erase a class declaration."""
    entry = ManifestEntry()
    assert entry.provider is None
    assert entry.cache_class is None
    assert entry.timeout_s is None
    assert entry.fallbacks is None
    assert entry.unlock_after is None


def test_an_unlock_rule_is_a_mapping_not_a_bare_integer() -> None:
    """Blueprint §6 specifies the shape, and a later trigger should be a new key, not a reading."""
    assert UnlockRule(challenge=2).challenge == 2


def test_entry_lookup_returns_none_for_an_unlisted_tool() -> None:
    """An unlisted tool keeps its code defaults rather than being treated as disabled."""
    manifest = ToolManifest(tools={"echo": ManifestEntry()})
    assert manifest.entry("echo") is not None
    assert manifest.entry("nonesuch") is None


def test_names_preserve_file_order() -> None:
    """Order is how an operator reads the file; re-sorting it would make diffs unreadable."""
    manifest = ToolManifest(tools={"b": ManifestEntry(), "a": ManifestEntry()})
    assert manifest.names == ("b", "a")


def test_a_manifest_is_frozen() -> None:
    """Reloading replaces the object; mutating one would desynchronise resolved specs."""
    manifest = ToolManifest()
    with pytest.raises(ValueError, match="frozen"):
        manifest.version = 2


# --------------------------------------------------------------------------- stale policy
def test_stale_if_error_defaults_to_enabled_with_the_low_penalty() -> None:
    """Blueprint §9 puts stale data at -0.1 to -0.3; the entry is disclosed either way."""
    manifest = ToolManifest()
    assert manifest.stale_if_error is True
    assert manifest.stale_confidence_penalty == pytest.approx(0.1)


def test_a_zero_stale_penalty_is_rejected() -> None:
    """Serving a stale figure at full confidence is the failure the penalty exists to prevent."""
    with pytest.raises(ValueError, match="greater than 0"):
        ToolManifest(stale_confidence_penalty=0.0)


def test_the_shipped_manifest_states_its_stale_policy() -> None:
    """Policy belongs in configuration, so it must actually be stated there."""
    manifest = load_manifest()
    assert manifest.stale_if_error is True
    assert 0.0 < manifest.stale_confidence_penalty <= 0.3


# --------------------------------------------------------------------------- repository consistency
def test_the_shipped_manifest_covers_exactly_the_blueprint_twelve() -> None:
    """A tool silently dropped from the manifest would never be registered."""
    assert set(load_manifest().names) == BLUEPRINT_TOOLS


def test_every_provider_named_in_the_manifest_has_a_verified_budget() -> None:
    """A provider with no budget entry would be called unmetered."""
    budgets = load_budgets_config()
    for name, entry in load_manifest().tools.items():
        if entry.provider is not None:
            assert entry.provider in budgets.providers, f"{name} names an unbudgeted provider"


def test_every_provider_named_in_the_manifest_is_enabled(tmp_path: Path) -> None:
    """Routing a tool at a provider switched off in configuration guarantees a ConfigError."""
    del tmp_path
    budgets = load_budgets_config()
    for name, entry in load_manifest().tools.items():
        if entry.provider is not None:
            assert budgets.provider(entry.provider).enabled, f"{name} uses a disabled provider"


def test_every_cache_class_named_in_the_manifest_is_configured() -> None:
    """An unconfigured class silently takes the 24 h default, which is wrong for a filing."""
    ttl = load_ttl_config()
    for name, entry in load_manifest().tools.items():
        if entry.cache_class is not None:
            assert entry.cache_class in ttl.ttl_seconds, f"{name} names an unconfigured cache class"


def test_every_fallback_names_a_tool_the_manifest_declares() -> None:
    """A chain pointing at a non-existent id would spend an attempt discovering that."""
    manifest = load_manifest()
    declared = set(manifest.names)
    for name, entry in manifest.tools.items():
        for candidate in entry.fallbacks or ():
            assert candidate in declared, f"{name} falls back to undeclared {candidate}"


def test_the_local_tools_declare_no_provider_and_cost_no_requests() -> None:
    """A local tool metered against a provider would bill quota it never spent."""
    manifest = load_manifest()
    for name in ("vector_db_search", "vector_db_store", "calculation_engine", "report_generator"):
        entry = manifest.tools[name]
        assert entry.provider is None, f"{name} should spend no external quota"
        assert entry.cost_requests == 0, f"{name} should cost no provider requests"


def test_news_sentiment_declares_no_executor_charge_because_web_search_bills_the_credit() -> None:
    """ERROR_LOG R8 + ADR-045: the Tavily credit is spent by the ``web_search`` call inside T05.

    P05 declared ``provider: tavily`` / ``cost_credits: 1`` here, before T05 existed. T05 now
    retrieves through ``WebSearchTool``, whose Tavily adapter already charges one credit, so an
    executor-level charge as well would bill one search twice. R8 is honoured where the credit is
    spent; ``tests/component/test_news_sentiment_component.py`` pins exactly one credit per call.
    """
    entry = load_manifest().tools["news_sentiment"]
    assert entry.provider is None
    assert entry.cost_requests == 0
    assert not entry.cost_credits


def test_web_search_meters_per_adapter_so_the_executor_charges_nothing() -> None:
    """ADR-033: one call may try three providers, and the executor can charge only one.

    ``web_search`` therefore declares no executor-level provider and zero cost; its Tavily adapter
    spends credits at the moment a Tavily request is made (pinned in
    ``tests/unit/test_web_search_tool.py``), so R8 is honoured where it can be true.
    """
    entry = load_manifest().tools["web_search"]
    assert entry.provider is None
    assert entry.cost_requests == 0
    assert not entry.cost_credits


def test_only_the_three_audited_tools_carry_an_unlock_rule() -> None:
    """Inventing unlock numbers is exactly the fabrication CLAUDE.md §0.2 forbids (ERROR_LOG E7)."""
    manifest = load_manifest()
    locked = {name for name, entry in manifest.tools.items() if entry.unlock_after is not None}
    assert locked == {"earnings_transcript", "peer_comparison", "calculation_engine"}


def test_every_entry_records_where_its_numbers_came_from() -> None:
    """Provenance for configuration, so a reviewer can check a timeout against the blueprint."""
    for name, entry in load_manifest().tools.items():
        assert entry.note, f"{name} has no provenance note"


def test_the_fact_checker_declares_no_provider_because_it_bills_through_others() -> None:
    """Giving it a provider too would bill one call twice."""
    assert load_manifest().tools["fact_checker"].provider is None
