"""Tests for the tool registry (:mod:`tools.tool_registry`).

The acceptance criterion for P05 is that *enabling a tool requires no code change*, so the centre of
this module is :func:`test_a_tool_is_unlocked_by_editing_the_manifest_alone` and its neighbours:
they write a YAML file, call :meth:`~tools.tool_registry.ToolRegistry.reload_manifest`, and assert
that availability changed. Nothing in those tests touches Python attributes on the tool.

The second theme is that the three reasons a tool may be uncallable — unregistered, disabled, locked
— stay distinguishable in the error message, because each has a different fix.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from ara.errors import ConfigError, SchemaValidationError, ToolNotFoundError
from tests.fixtures.tools import EchoArgs, EchoTool, echo_class
from tools.base import RunMode
from tools.manifest import ManifestEntry, ToolManifest, UnlockRule, load_manifest
from tools.tool_registry import ToolRegistry


def manifest(**entries: ManifestEntry) -> ToolManifest:
    """Build an in-memory manifest from keyword entries."""
    return ToolManifest(tools=dict(entries))


def registry(
    *, tools: tuple[EchoTool, ...] = (), man: ToolManifest | None = None, **kwargs: object
) -> ToolRegistry:
    """Build a registry with ``tools`` already registered."""
    instance = ToolRegistry(manifest=man if man is not None else manifest(), **kwargs)  # type: ignore[arg-type]
    for tool in tools:
        instance.register(tool)
    return instance


def write_manifest(path: Path, tools: dict[str, object]) -> Path:
    """Write a manifest YAML file and return its path."""
    path.write_text(yaml.safe_dump({"version": 1, "tools": tools}), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- registration
def test_registering_a_tool_returns_its_resolved_spec() -> None:
    """The spec is what everything downstream reads, so registration must hand it back."""
    reg = ToolRegistry(manifest=manifest())
    spec = reg.register(EchoTool())
    assert spec.name == "echo"
    assert "echo" in reg
    assert len(reg) == 1


def test_registering_the_same_name_twice_is_refused() -> None:
    """Silently replacing a tool would make two modules disagree about which code ran."""
    reg = registry(tools=(EchoTool(),))
    with pytest.raises(ConfigError, match="already registered"):
        reg.register(EchoTool())


def test_a_deliberate_replacement_is_allowed() -> None:
    """A fault-injection run swaps a tool for a failing double on purpose."""
    reg = registry(tools=(EchoTool(),))
    replacement = EchoTool()
    reg.register(replacement, replace=True)
    assert reg.tool("echo") is replacement


def test_unregistering_removes_the_tool_and_its_spec() -> None:
    """A removed tool must not linger in the resolved specs."""
    reg = registry(tools=(EchoTool(),))
    assert reg.unregister("echo") is True
    assert "echo" not in reg
    assert reg.unregister("echo") is False


def test_iteration_is_sorted_and_stable() -> None:
    """Published definitions and logs read this order; registration order would be arbitrary."""
    reg = registry(tools=(echo_class(name="zulu")(), echo_class(name="alpha")()))
    assert tuple(reg) == ("alpha", "zulu")


def test_contains_rejects_a_non_string() -> None:
    """``in`` is used on untrusted plan output, which may not be a string at all."""
    reg = registry(tools=(EchoTool(),))
    assert 5 not in reg


# --------------------------------------------------------------------------- spec resolution
def test_an_unlisted_tool_keeps_its_code_defaults() -> None:
    """Absence from the manifest must not read as "disabled" or erase a declared provider."""
    reg = registry(tools=(echo_class(provider="fmp", timeout_s=20.0)(),))
    spec = reg.spec("echo")
    assert spec.provider == "fmp"
    assert spec.timeout_s == 20.0
    assert spec.enabled is True


def test_the_manifest_overrides_a_code_default() -> None:
    """The whole point of the manifest: operational settings are data."""
    reg = registry(
        tools=(echo_class(provider="fmp", timeout_s=20.0)(),),
        man=manifest(echo=ManifestEntry(timeout_s=45.0, cache_class="sec_filing")),
    )
    spec = reg.spec("echo")
    assert spec.timeout_s == 45.0
    assert spec.cache_class == "sec_filing"


def test_an_unset_manifest_field_does_not_erase_a_code_default() -> None:
    """``None`` means "inherit"; a plain model_dump would blank the provider here."""
    reg = registry(
        tools=(echo_class(provider="fmp")(),),
        man=manifest(echo=ManifestEntry(timeout_s=45.0)),
    )
    assert reg.spec("echo").provider == "fmp"


def test_the_manifest_can_override_the_description_the_model_reads() -> None:
    """Descriptions are prompt engineering (Blueprint §6), tunable without a code change."""
    reg = registry(
        tools=(EchoTool(),),
        man=manifest(echo=ManifestEntry(description="A retuned description for the model.")),
    )
    assert reg.spec("echo").description == "A retuned description for the model."


def test_the_manifest_can_replace_the_fallback_chain() -> None:
    """Fallback order is policy; reordering it must not need a release."""
    reg = registry(
        tools=(EchoTool(), echo_class(name="backup")()),
        man=manifest(echo=ManifestEntry(fallbacks=("backup",))),
    )
    assert reg.spec("echo").fallbacks == ("backup",)


def test_the_fallback_hook_wins_over_the_class_attribute() -> None:
    """A chain that depends on configuration reports the links it can actually use."""

    class Conditional(EchoTool):
        """A tool whose chain is computed rather than declared."""

        name = "conditional"
        fallbacks = ("declared",)

        def fallback_chain(self) -> tuple[str, ...]:
            """Return the computed chain."""
            return ("computed",)

    reg = registry(tools=(Conditional(),))
    assert reg.spec("conditional").fallbacks == ("computed",)


def test_quota_costs_are_resolved_from_the_manifest() -> None:
    """Tavily bills credits, and the cost has to reach the governor (ERROR_LOG R8)."""
    reg = registry(
        tools=(echo_class(provider="tavily")(),),
        man=manifest(echo=ManifestEntry(cost_credits=1, cost_requests=1)),
    )
    spec = reg.spec("echo")
    assert spec.cost_credits == 1
    assert spec.cost_requests == 1


# --------------------------------------------------------------------------- availability
def test_an_unregistered_tool_raises_and_lists_what_is_registered() -> None:
    """The message has to help: a typo'd tool name is the commonest planning bug."""
    reg = registry(tools=(EchoTool(),))
    with pytest.raises(ToolNotFoundError, match="not registered"):
        reg.spec("nonesuch")
    assert reg.available("nonesuch") is False


def test_a_disabled_tool_raises_saying_it_is_disabled() -> None:
    """Different cause from "unregistered", and a different fix: edit the manifest."""
    reg = registry(tools=(EchoTool(),), man=manifest(echo=ManifestEntry(enabled=False)))
    with pytest.raises(ToolNotFoundError, match=r"disabled in tools/manifest\.yaml"):
        reg.get("echo")
    assert reg.available("echo") is False


def test_a_locked_tool_raises_saying_when_it_unlocks() -> None:
    """Third cause: a run-mode decision, named as such so it is not mistaken for a bug."""
    reg = registry(
        tools=(echo_class(unlock_after_challenge=4)(),),
        run_mode=RunMode.PROGRESSION,
        challenges_completed=2,
    )
    with pytest.raises(ToolNotFoundError, match="unlocks after challenge 4"):
        reg.get("echo")


def test_a_registered_tool_is_reachable_without_the_availability_check() -> None:
    """The executor needs the instance of a disabled tool to validate a cached payload."""
    reg = registry(tools=(EchoTool(),), man=manifest(echo=ManifestEntry(enabled=False)))
    assert isinstance(reg.tool("echo"), EchoTool)


def test_available_names_lists_only_callable_tools() -> None:
    """What the planner may choose from."""
    reg = registry(
        tools=(EchoTool(), echo_class(name="off")()),
        man=manifest(off=ManifestEntry(enabled=False)),
    )
    assert reg.available_names() == ("echo",)


# --------------------------------------------------------------------------- run modes
def test_the_default_mode_ignores_unlock_rules() -> None:
    """ADR-012: every challenge stays satisfiable exactly as the source specifies it."""
    reg = registry(tools=(echo_class(unlock_after_challenge=8)(),))
    assert reg.run_mode is RunMode.ALL_ENABLED
    assert reg.available("echo") is True


def test_progression_mode_unlocks_as_challenges_complete() -> None:
    """Which is what demonstrates the dynamic-registry requirement (FR-008)."""
    reg = registry(tools=(echo_class(unlock_after_challenge=3)(),), run_mode=RunMode.PROGRESSION)
    assert reg.available("echo") is False
    reg.set_progress(3)
    assert reg.challenges_completed == 3
    assert reg.available("echo") is True


def test_negative_progress_is_clamped_to_zero() -> None:
    """A negative counter would make every unlock comparison meaningless."""
    reg = registry(tools=(EchoTool(),), run_mode=RunMode.PROGRESSION, challenges_completed=-5)
    assert reg.challenges_completed == 0


# --------------------------------------------------------------------------- in-memory toggle
def test_a_tool_can_be_disabled_for_one_process() -> None:
    """For a fault-injection run or an operator working around a provider outage."""
    reg = registry(tools=(EchoTool(),))
    reg.set_enabled("echo", False)
    assert reg.available("echo") is False
    reg.set_enabled("echo", True)
    assert reg.available("echo") is True


def test_toggling_an_unregistered_tool_raises(tmp_path: Path) -> None:
    """Silently creating a spec for a tool that does not exist would hide the mistake."""
    del tmp_path
    reg = registry(tools=(EchoTool(),))
    with pytest.raises(ToolNotFoundError):
        reg.set_enabled("nonesuch", False)


def test_reloading_discards_an_in_memory_toggle(tmp_path: Path) -> None:
    """The file is the durable answer; a process-local override is deliberately not."""
    path = write_manifest(tmp_path / "manifest.yaml", {"echo": {"enabled": True}})
    reg = registry(tools=(EchoTool(),))
    reg.set_enabled("echo", False)
    reg.reload_manifest(path)
    assert reg.available("echo") is True


# --------------------------------------------------------------------------- the P05 criterion
def test_a_tool_is_unlocked_by_editing_the_manifest_alone(tmp_path: Path) -> None:
    """The P05 acceptance criterion: no Python is touched between the two assertions."""
    path = write_manifest(tmp_path / "manifest.yaml", {"echo": {"enabled": False}})
    reg = ToolRegistry(manifest=load_manifest(path))
    reg.register(EchoTool())
    assert reg.available("echo") is False

    write_manifest(path, {"echo": {"enabled": True}})
    changed = reg.reload_manifest(path)

    assert changed == ("echo",)
    assert reg.available("echo") is True


def test_an_unlock_rule_can_be_added_by_editing_the_manifest(tmp_path: Path) -> None:
    """Unlock data is configuration, which is what source B4.4 requires."""
    path = write_manifest(tmp_path / "manifest.yaml", {"echo": {"enabled": True}})
    reg = ToolRegistry(
        manifest=load_manifest(path), run_mode=RunMode.PROGRESSION, challenges_completed=1
    )
    reg.register(EchoTool())
    assert reg.available("echo") is True

    write_manifest(path, {"echo": {"enabled": True, "unlock_after": {"challenge": 5}}})
    reg.reload_manifest(path)

    assert reg.available("echo") is False
    assert reg.spec("echo").unlock_after_challenge == 5


def test_a_timeout_can_be_retuned_by_editing_the_manifest(tmp_path: Path) -> None:
    """Pacing and limits are operational settings, not code."""
    path = write_manifest(tmp_path / "manifest.yaml", {"echo": {"timeout_s": 5.0}})
    reg = ToolRegistry(manifest=load_manifest(path))
    reg.register(EchoTool())
    assert reg.spec("echo").timeout_s == 5.0

    write_manifest(path, {"echo": {"timeout_s": 90.0}})
    reg.reload_manifest(path)

    assert reg.spec("echo").timeout_s == 90.0


def test_reloading_reports_only_what_actually_changed(tmp_path: Path) -> None:
    """So a caller can log the delta rather than assume something moved."""
    path = write_manifest(tmp_path / "manifest.yaml", {"echo": {"timeout_s": 5.0}})
    reg = ToolRegistry(manifest=load_manifest(path))
    reg.register(EchoTool())
    assert reg.reload_manifest(path) == ()


def test_a_bad_edit_keeps_the_previous_manifest(tmp_path: Path) -> None:
    """A broken edit must not silently un-configure a run that was working."""
    path = write_manifest(tmp_path / "manifest.yaml", {"echo": {"timeout_s": 5.0}})
    reg = ToolRegistry(manifest=load_manifest(path))
    reg.register(EchoTool())
    path.write_text("tools: {echo: {timeout_s: -4}}", encoding="utf-8")
    with pytest.raises(ConfigError):
        reg.reload_manifest(path)
    assert reg.spec("echo").timeout_s == 5.0


def test_the_shipped_manifest_is_the_default(tmp_path: Path) -> None:
    """A registry built with no manifest reads the file that travels with the code."""
    del tmp_path
    reg = ToolRegistry()
    assert len(reg.manifest.names) == 12


# --------------------------------------------------------------------------- declared but absent
def test_manifest_tools_that_are_not_registered_are_reported_not_fatal() -> None:
    """The twelve tools land across P07-P17; failing here would make the manifest unwritable."""
    reg = registry(tools=(EchoTool(),), man=manifest(echo=ManifestEntry(), later=ManifestEntry()))
    assert reg.declared_but_absent() == ("later",)


def test_the_shipped_manifest_declares_twelve_tools_none_yet_built() -> None:
    """Honest reporting of the current state rather than a silent gap."""
    reg = ToolRegistry()
    assert len(reg.declared_but_absent()) == 12


# --------------------------------------------------------------------------- fallbacks
def test_a_fallback_chain_is_filtered_to_callable_tools() -> None:
    """A chain never spends an attempt discovering that its next link is unavailable."""
    reg = registry(
        tools=(EchoTool(), echo_class(name="good")(), echo_class(name="off")()),
        man=manifest(
            echo=ManifestEntry(fallbacks=("off", "good", "unbuilt")),
            off=ManifestEntry(enabled=False),
        ),
    )
    assert reg.fallbacks_for("echo") == ("good",)


def test_a_locked_fallback_is_filtered_out() -> None:
    """Progression mode must not route around its own ladder."""
    reg = registry(
        tools=(EchoTool(), echo_class(name="later", unlock_after_challenge=7)()),
        man=manifest(echo=ManifestEntry(fallbacks=("later",))),
        run_mode=RunMode.PROGRESSION,
    )
    assert reg.fallbacks_for("echo") == ()


def test_fallback_order_is_preserved() -> None:
    """Order encodes source preference (Blueprint §6), so sorting it would change the policy."""
    reg = registry(
        tools=(EchoTool(), echo_class(name="alpha")(), echo_class(name="zulu")()),
        man=manifest(echo=ManifestEntry(fallbacks=("zulu", "alpha"))),
    )
    assert reg.fallbacks_for("echo") == ("zulu", "alpha")


# --------------------------------------------------------------------------- publication
def test_definitions_are_published_in_the_requested_envelope() -> None:
    """The registry is where the LLM layer gets its tool list."""
    reg = registry(tools=(EchoTool(),))
    definitions = reg.definitions("anthropic")
    assert len(definitions) == 1
    assert "input_schema" in definitions[0]


def test_an_unavailable_tool_is_not_published() -> None:
    """A model shown a locked tool would call it and get an error it cannot act on."""
    reg = registry(
        tools=(EchoTool(), echo_class(name="off")()),
        man=manifest(off=ManifestEntry(enabled=False)),
    )
    names = {definition["name"] for definition in reg.definitions("anthropic")}
    assert names == {"echo"}


def test_publishing_in_an_unknown_envelope_is_a_config_error() -> None:
    """Rejected at the registry boundary rather than at the provider."""
    reg = registry(tools=(EchoTool(),))
    with pytest.raises(ConfigError, match="unknown tool definition format"):
        reg.definitions("bedrock")


def test_the_strict_flag_reaches_the_envelope() -> None:
    """A provider without strict mode needs the key omitted, from here."""
    reg = registry(tools=(EchoTool(),))
    assert "strict" not in reg.definitions("openai_chat", strict=False)[0]["function"]


# --------------------------------------------------------------------------- validation
def test_valid_arguments_are_returned_as_the_tools_input_model() -> None:
    """Step 1 of the PRD §21 pipeline, and what ``run`` actually receives."""
    reg = registry(tools=(EchoTool(),))
    model = reg.validate_args("echo", {"message": "hi"})
    assert isinstance(model, EchoArgs)


def test_invalid_arguments_are_rejected_before_the_tool_runs() -> None:
    """A malformed call must not spend a cache lookup, let alone quota."""
    reg = registry(tools=(EchoTool(),))
    with pytest.raises(SchemaValidationError):
        reg.validate_args("echo", {"repeat": 2})


def test_validating_arguments_for_a_disabled_tool_raises_not_found() -> None:
    """Availability is checked first, so a disabled tool cannot be reached by validation."""
    reg = registry(tools=(EchoTool(),), man=manifest(echo=ManifestEntry(enabled=False)))
    with pytest.raises(ToolNotFoundError):
        reg.validate_args("echo", {"message": "hi"})


def test_an_output_payload_is_validated_against_the_output_model() -> None:
    """A tool returning a payload its own schema rejects must fail loudly."""
    reg = registry(tools=(EchoTool(),))
    reg.validate_output("echo", {"echoed": "hi", "length": 2})
    with pytest.raises(SchemaValidationError, match="echo output"):
        reg.validate_output("echo", {"echoed": "hi", "length": -1})


def test_specs_are_exposed_as_a_copy() -> None:
    """A caller mutating the returned mapping must not desynchronise the registry."""
    reg = registry(tools=(EchoTool(),))
    specs = reg.specs()
    specs.pop("echo")
    assert "echo" in reg.specs()


def test_an_unlock_rule_in_the_manifest_reaches_the_spec() -> None:
    """The three audited E7 conflicts are carried as data (ERROR_LOG E7, ADR-012)."""
    reg = registry(
        tools=(EchoTool(),), man=manifest(echo=ManifestEntry(unlock_after=UnlockRule(challenge=6)))
    )
    assert reg.spec("echo").unlock_after_challenge == 6
