"""The central tool registry (PRD §18, FR-008, REQ TOOL-013; Blueprint §6).

The registry owns three things and deliberately not a fourth:

1. **Which tools exist.** Registration is explicit, by instance, so a tool arrives with its
   injected clients already wired rather than being constructed by the registry from configuration
   it would have to understand.
2. **What each tool's operational settings are.** A tool's class supplies defaults;
   ``tools/manifest.yaml`` overrides them; the registry resolves the pair into a
   :class:`~tools.base.ToolSpec`. Nothing downstream reads a tool class attribute, which is what
   makes "capabilities unlock without code changes" (source B4.4) true rather than aspirational:
   :meth:`ToolRegistry.reload_manifest` re-resolves every spec from the file.
3. **Whether a tool may be called right now**, and validation of the arguments before it is.

What it does **not** own is execution. Caching, quota, pacing, timeouts, retries and the breaker
live in :class:`~tools.executor.ToolExecutor`, because a registry that also executed would be the
one object every test had to construct in full.

**Availability is three independent questions**, kept separate because they fail differently and
are fixed differently: is the tool *registered* (a code/wiring question),
is it *enabled* (a manifest question), and is it *unlocked* (a run-mode question, ADR-012). A
caller that asks for an unavailable tool gets a message naming which of the three failed.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ara.errors import ConfigError, ToolNotFoundError
from ara.schema import validate_payload
from tools.base import BaseTool, RunMode, ToolSpec
from tools.manifest import ManifestEntry, ToolManifest, load_manifest

__all__ = ["ToolRegistry"]


class ToolRegistry:
    """Holds registered tools and resolves their specs against the manifest.

    Args:
        manifest: Loaded manifest. ``None`` loads the one shipped with the repository.
        run_mode: How ``unlock_after`` is treated (ADR-012). The default,
            :attr:`~tools.base.RunMode.ALL_ENABLED`, ignores it so every challenge is satisfiable
            exactly as the source specifies.
        challenges_completed: Progress counter consulted only in
            :attr:`~tools.base.RunMode.PROGRESSION`.

    Raises:
        ara.errors.ConfigError: If the manifest cannot be loaded.
    """

    __slots__ = ("_challenges_completed", "_manifest", "_run_mode", "_specs", "_tools")

    def __init__(
        self,
        *,
        manifest: ToolManifest | None = None,
        run_mode: RunMode = RunMode.ALL_ENABLED,
        challenges_completed: int = 0,
    ) -> None:
        self._manifest = manifest if manifest is not None else load_manifest()
        self._run_mode = run_mode
        self._challenges_completed = max(0, challenges_completed)
        self._tools: dict[str, BaseTool] = {}
        self._specs: dict[str, ToolSpec] = {}

    # ------------------------------------------------------------------ registration
    def register(self, tool: BaseTool, *, replace: bool = False) -> ToolSpec:
        """Register ``tool`` and return its resolved spec.

        Args:
            tool: An instantiated tool, with its clients already injected.
            replace: Allow overwriting an existing registration. False by default: silently
                replacing a tool would make two modules disagree about which code ran.

        Raises:
            ara.errors.ConfigError: If the name is already registered and ``replace`` is False.
        """
        name = tool.name
        if name in self._tools and not replace:
            raise ConfigError(
                f"tool {name!r} is already registered; pass replace=True to override it "
                "deliberately.",
                context={"tool": name},
            )
        self._tools[name] = tool
        spec = self._resolve(tool)
        self._specs[name] = spec
        return spec

    def unregister(self, name: str) -> bool:
        """Remove a registration. Returns True when something was removed."""
        self._specs.pop(name, None)
        return self._tools.pop(name, None) is not None

    def set_enabled(self, name: str, enabled: bool) -> ToolSpec:
        """Enable or disable a registered tool for this process.

        An in-memory override of the manifest's ``enabled`` flag, for a run that must exclude a
        tool without editing the file — a fault-injection test, or an operator working around a
        provider outage. :meth:`reload_manifest` discards it, because the file is the durable
        answer and this is not.

        Raises:
            ara.errors.ToolNotFoundError: If ``name`` is not registered.
        """
        spec = self.spec(name)
        updated = spec.model_copy(update={"enabled": enabled})
        self._specs[name] = updated
        return updated

    def reload_manifest(self, path: Path | None = None) -> tuple[str, ...]:
        """Re-read the manifest and re-resolve every registered tool's spec.

        This is the mechanism behind FR-008: editing ``tools/manifest.yaml`` and calling this
        changes enablement, unlock rules, fallback order, timeouts, cache classes and quota costs
        with no Python touched and no process restart.

        Args:
            path: Manifest to load. Defaults to the shipped file.

        Returns:
            The names whose resolved spec actually changed, so a caller can log the delta rather
            than asserting that something did.

        Raises:
            ara.errors.ConfigError: If the manifest cannot be loaded or is invalid. The previous
                manifest is kept in that case: a bad edit must not silently un-configure the run.
        """
        loaded = load_manifest(path)
        previous = dict(self._specs)
        self._manifest = loaded
        self._specs = {name: self._resolve(tool) for name, tool in self._tools.items()}
        return tuple(
            sorted(name for name, spec in self._specs.items() if previous.get(name) != spec)
        )

    # ------------------------------------------------------------------ run mode
    @property
    def run_mode(self) -> RunMode:
        """Return the active run mode (ADR-012)."""
        return self._run_mode

    @property
    def manifest(self) -> ToolManifest:
        """Return the manifest currently in force."""
        return self._manifest

    @property
    def challenges_completed(self) -> int:
        """Return the progress counter used by progression mode."""
        return self._challenges_completed

    def set_progress(self, challenges_completed: int) -> None:
        """Record how many challenges have completed, for progression mode."""
        self._challenges_completed = max(0, challenges_completed)

    # ------------------------------------------------------------------ lookup
    def __contains__(self, name: object) -> bool:
        """Return True when ``name`` is registered, enabled or not."""
        return isinstance(name, str) and name in self._tools

    def __len__(self) -> int:
        """Return how many tools are registered."""
        return len(self._tools)

    def __iter__(self) -> Iterator[str]:
        """Iterate registered tool names in sorted order."""
        return iter(sorted(self._tools))

    def spec(self, name: str) -> ToolSpec:
        """Return the resolved spec for ``name``.

        Raises:
            ara.errors.ToolNotFoundError: If ``name`` is not registered.
        """
        try:
            return self._specs[name]
        except KeyError as exc:
            raise ToolNotFoundError(
                f"tool {name!r} is not registered. Registered: {', '.join(self) or '(none)'}.",
                tool=name,
                context={"tool": name},
            ) from exc

    def tool(self, name: str) -> BaseTool:
        """Return the registered instance for ``name``, without checking availability.

        Raises:
            ara.errors.ToolNotFoundError: If ``name`` is not registered.
        """
        self.spec(name)
        return self._tools[name]

    def get(self, name: str) -> BaseTool:
        """Return the instance for ``name``, checking that it may be called.

        Raises:
            ara.errors.ToolNotFoundError: If the tool is unregistered, disabled, or still locked.
                One exception type with a message naming which of the three applies: to a caller
                all three mean "you cannot have this tool", and the distinction belongs in the
                message rather than in a branch at every call site.
        """
        spec = self.spec(name)
        if not spec.enabled:
            raise ToolNotFoundError(
                f"tool {name!r} is registered but disabled in tools/manifest.yaml.",
                tool=name,
                context={"tool": name, "reason": "disabled"},
            )
        if not spec.unlocked_at(self._challenges_completed, self._run_mode):
            raise ToolNotFoundError(
                f"tool {name!r} unlocks after challenge {spec.unlock_after_challenge} and "
                f"{self._challenges_completed} have completed (run mode "
                f"{self._run_mode.value}, ADR-012).",
                tool=name,
                context={"tool": name, "reason": "locked"},
            )
        return self._tools[name]

    def available(self, name: str) -> bool:
        """Return True when ``name`` is registered, enabled and unlocked."""
        if name not in self._tools:
            return False
        spec = self._specs[name]
        return spec.enabled and spec.unlocked_at(self._challenges_completed, self._run_mode)

    def available_names(self) -> tuple[str, ...]:
        """Return every callable tool name, sorted."""
        return tuple(name for name in self if self.available(name))

    def specs(self) -> dict[str, ToolSpec]:
        """Return a copy of the resolved spec for every registered tool.

        A copy, so a caller inspecting or filtering the mapping cannot desynchronise the registry
        from what the executor will actually read.
        """
        return dict(self._specs)

    def declared_but_absent(self) -> tuple[str, ...]:
        """Return manifest tool ids that are not registered.

        Expected, not an error: the twelve tools land across P07-P17 while the manifest ships
        complete in P05. Surfaced so a run can report the gap instead of a planned capability
        vanishing silently.
        """
        return tuple(name for name in self._manifest.names if name not in self._tools)

    def fallbacks_for(self, name: str) -> tuple[str, ...]:
        """Return the fallback chain for ``name``, filtered to tools that can actually be called.

        Filtering here rather than in the chain walker (P34) means a chain never spends an attempt
        discovering that its next link is unregistered or locked.
        """
        return tuple(
            candidate for candidate in self.spec(name).fallbacks if self.available(candidate)
        )

    # ------------------------------------------------------------------ publication
    def definitions(self, fmt: str, *, strict: bool | None = None) -> tuple[dict[str, Any], ...]:
        """Return every available tool's definition in the named provider envelope.

        Only available tools are published: a model shown a locked or disabled tool would call it
        and get an error it cannot act on.

        Args:
            fmt: Envelope id from :mod:`tools.adapters`.
            strict: Override for the envelope's default ``strict`` handling.

        Raises:
            ara.errors.ConfigError: If ``fmt`` is unknown.
        """
        from tools.adapters import publish

        return tuple(
            publish(type(self._tools[name]), fmt, strict=strict) for name in self.available_names()
        )

    # ------------------------------------------------------------------ validation
    def validate_args(self, name: str, args: Mapping[str, Any]) -> BaseModel:
        """Validate ``args`` for ``name`` and return the model the tool will receive.

        Step 1 of the PRD §21 pipeline. Validation happens against the schema that was *published*
        to the model and then against the Pydantic model itself, so a violation is reported in the
        vocabulary of the contract the model was shown.

        Raises:
            ara.errors.ToolNotFoundError: If the tool is unavailable.
            ara.errors.SchemaValidationError: If the arguments do not match the input model.
        """
        tool = self.get(name)
        return validate_payload(args, tool.input_model, tool=name, direction="input")

    def validate_output(self, name: str, payload: Mapping[str, Any]) -> BaseModel:
        """Validate a tool's result payload against its output model.

        Raises:
            ara.errors.ToolNotFoundError: If ``name`` is not registered.
            ara.errors.SchemaValidationError: If the payload does not match the output model.
        """
        tool = self.tool(name)
        return validate_payload(payload, tool.output_model, tool=name, direction="output")

    # ------------------------------------------------------------------ internals
    def _resolve(self, tool: BaseTool) -> ToolSpec:
        """Merge a tool's class defaults with its manifest entry into a :class:`ToolSpec`."""
        spec = type(tool).default_spec()
        # The declared chain comes from the hook, not the attribute: a tool whose chain depends on
        # configuration (no Alpha Vantage key, no Chroma collection) reports the usable one.
        spec = spec.model_copy(update={"fallbacks": tuple(tool.fallback_chain())})
        entry = self._manifest.entry(tool.name)
        return spec if entry is None else spec.model_copy(update=_overrides(entry))


def _overrides(entry: ManifestEntry) -> dict[str, Any]:
    """Return the non-``None`` manifest overrides as spec field updates.

    ``None`` means "keep the code default" for every field, which is why this cannot be a plain
    ``model_dump``: an unset ``provider`` in the manifest must not erase a provider the class
    declares. ``enabled`` is excluded from that rule because it is not optional in the entry.
    """
    updates: dict[str, Any] = {"enabled": entry.enabled}
    simple = (
        "provider",
        "cache_class",
        "timeout_s",
        "connect_timeout_s",
        "read_timeout_s",
        "cost_requests",
        "cost_credits",
        "description",
    )
    for field in simple:
        value = getattr(entry, field)
        if value is not None:
            updates[field] = value
    if entry.fallbacks is not None:
        updates["fallbacks"] = tuple(entry.fallbacks)
    if entry.unlock_after is not None:
        updates["unlock_after_challenge"] = entry.unlock_after.challenge
    return updates
