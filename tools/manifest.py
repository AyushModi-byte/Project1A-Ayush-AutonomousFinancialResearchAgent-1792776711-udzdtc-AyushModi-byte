"""``tools/manifest.yaml`` — the data that makes the registry dynamic (PRD §18, FR-008).

The manifest is the answer to source B4.4's requirement that capabilities unlock "without code
changes". It carries, per tool: whether it is enabled, the challenge after which it unlocks, its
fallback chain, and the operational knobs the pipeline reads (provider, cache class, timeout,
quota cost). A tool's Python class supplies defaults; this file overrides them; the registry
resolves the two into a :class:`~tools.base.ToolSpec`.

**Entries for tools that do not exist yet are not an error.** The twelve tools land across P07-P17
while the manifest ships complete in P05, so the registry resolves what is registered and reports
the rest as declared-but-absent. The alternative — failing on an unknown name — would make the
manifest unwritable until the last tool existed, and would turn a planned capability into a crash.

**The unlock data is a recorded contradiction, not a schedule we believe.** Source §B2.1 expects
tools in the very challenges that §B4.4 says unlock them (ERROR_LOG E7). The numbers are kept here
verbatim so the ladder can be demonstrated in ``progression`` mode, and the default mode ignores
them so every challenge is satisfiable as specified (ADR-012).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ara.errors import ConfigError

__all__ = [
    "ManifestEntry",
    "ToolManifest",
    "UnlockRule",
    "default_manifest_path",
    "load_manifest",
]


class _StrictModel(BaseModel):
    """Base for manifest models: unknown keys are an error, not a silent no-op."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class UnlockRule(_StrictModel):
    """When a tool becomes available in progression mode.

    Spelled as a mapping (``unlock_after: {challenge: 2}``) rather than a bare integer because
    Blueprint §6 specifies that shape and because a later unlock trigger — a completed run, an
    operator flag — should be a new key here, not a reinterpretation of an integer.
    """

    challenge: int = Field(ge=1, le=8)


class ManifestEntry(_StrictModel):
    """Per-tool overrides. Every field is optional; ``None`` means "keep the code default".

    ``enabled`` is the exception: it defaults to ``True``, because a tool listed in the manifest
    and not explicitly disabled is meant to run.
    """

    enabled: bool = True
    unlock_after: UnlockRule | None = None
    fallbacks: tuple[str, ...] | None = None
    provider: str | None = Field(default=None, max_length=32)
    cache_class: str | None = Field(default=None, max_length=64)
    timeout_s: float | None = Field(default=None, gt=0.0, le=600.0)
    connect_timeout_s: float | None = Field(default=None, gt=0.0, le=60.0)
    read_timeout_s: float | None = Field(default=None, gt=0.0, le=600.0)
    cost_requests: int | None = Field(default=None, ge=0)
    cost_credits: int | None = Field(default=None, ge=0)
    description: str | None = Field(default=None, min_length=10, max_length=2000)
    #: Free-form provenance for the entry, e.g. which blueprint row the numbers come from.
    note: str | None = Field(default=None, max_length=500)


class ToolManifest(_StrictModel):
    """The whole manifest file.

    Args:
        version: Schema version of this file.
        stale_if_error: Whether the pipeline may serve an expired cache entry when the live call
            fails. Policy, not code: a run that must not report stale figures turns it off here.
        stale_confidence_penalty: Deduction applied when it does (Blueprint §9 puts stale data at
            -0.1 to -0.3; the low end is the default because the entry is disclosed either way).
        tools: Per-tool entries, keyed by registry id.
    """

    version: int = 1
    stale_if_error: bool = True
    stale_confidence_penalty: float = Field(default=0.1, gt=0.0, le=1.0)
    tools: dict[str, ManifestEntry] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_names(self) -> ToolManifest:
        """Reject a tool id the registry could never match, and a chain that loops on itself."""
        for name, entry in self.tools.items():
            if not name.replace("_", "").isalnum() or not name[0].isalpha():
                raise ValueError(
                    f"manifest tool id {name!r} is not a valid registry id (lower snake case)"
                )
            if entry.fallbacks and name in entry.fallbacks:
                raise ValueError(f"manifest tool {name!r} lists itself as its own fallback")
        return self

    def entry(self, name: str) -> ManifestEntry | None:
        """Return the entry for ``name``, or None when the manifest does not mention it."""
        return self.tools.get(name)

    @property
    def names(self) -> tuple[str, ...]:
        """Return every tool id the manifest declares, in file order."""
        return tuple(self.tools)


def default_manifest_path() -> Path:
    """Return the path of the manifest shipped with the repository."""
    return Path(__file__).resolve().parent / "manifest.yaml"


def load_manifest(path: Path | None = None) -> ToolManifest:
    """Load and validate ``tools/manifest.yaml``.

    Args:
        path: File to read. Defaults to the shipped manifest.

    Raises:
        ara.errors.ConfigError: If the file is missing, unparsable, not a mapping, or invalid.
            A manifest that cannot be read is fatal rather than ignorable: running with an
            unknown tool configuration is how a disabled provider gets called anyway.
    """
    target = path or default_manifest_path()
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(
            f"Tool manifest {target} is missing. Restore it from git; the registry cannot resolve "
            "tool availability without it.",
            context={"path": str(target)},
        ) from exc
    except OSError as exc:
        raise ConfigError(
            f"Tool manifest {target} could not be read: {exc.strerror}.",
            context={"path": str(target)},
        ) from exc
    try:
        parsed: Any = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(
            f"Tool manifest {target} is not valid YAML: {exc}.", context={"path": str(target)}
        ) from exc
    if not isinstance(parsed, dict):
        raise ConfigError(
            f"Tool manifest {target} must contain a mapping at the top level, "
            f"found {type(parsed).__name__}.",
            context={"path": str(target)},
        )
    try:
        return ToolManifest.model_validate(parsed)
    except ValueError as exc:
        raise ConfigError(
            f"Tool manifest {target} is invalid: {exc}", context={"path": str(target)}
        ) from exc
