"""Export JSON Schema for every domain model, plus the generated model summary (P04 requirement 5).

Two outputs, written from one source of truth — the models themselves:

* ``docs/schemas/<Model>.json`` — one JSON Schema per model. These are the contract a reviewer can
  read without reading Python, and the artefact a future consumer (a UI, another service, a
  validation step in CI) can generate against.
* ``docs/data_models.md`` — a generated index: every model, its fields, types and constraints.
  Generated rather than hand-written because a hand-written table drifts the moment a field changes,
  and a drifted data dictionary is worse than none.

``--check`` exits non-zero when the committed output no longer matches the models. That is what the
schema-snapshot test runs, so adding a field to a model and forgetting to re-export fails the gate
rather than being noticed at P56.

Usage::

    python scripts/export_schemas.py            # write
    python scripts/export_schemas.py --check    # verify committed output is current
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel

from ara import models
from ara.config import project_root
from ara.tracing import Span, SpanError, SpanTokens
from ara.usage import TokenUsage

__all__ = ["export_all", "exported_models", "main", "render_data_models_md", "schema_for"]

#: Where schemas are written, relative to the repository root.
SCHEMA_DIR: Final = Path("docs") / "schemas"

#: Where the generated summary is written.
SUMMARY_PATH: Final = Path("docs") / "data_models.md"

#: Models that are not re-exported from ``ara.models`` but are part of the wire contract: the trace
#: line shape (Blueprint §12) and the token-accounting record (OBS-004).
_EXTRA_MODELS: Final[tuple[type[BaseModel], ...]] = (Span, SpanError, SpanTokens, TokenUsage)

#: Grouping for the generated summary, so related models read together.
_GROUPS: Final[dict[str, tuple[str, ...]]] = {
    "Value objects": ("Period", "Quantity", "EntityRef", "Provenance"),
    "Evidence and tool execution": (
        "Evidence",
        "ToolResult",
        "ToolCallRecord",
        "AttemptRecord",
        "RawDocRef",
    ),
    "Memory": (
        "MemoryRecord",
        "MemoryHit",
        "StoreMetadata",
        "MemoryFilter",
        "RecallHit",
        "RecallResult",
        "ScoreParts",
        "StoreOutcome",
        "Hint",
        "QuerySignature",
        "EpisodeOutcome",
        "Episode",
    ),
    "Request, analysis and planning": (
        "Request",
        "QueryProfile",
        "Interpretation",
        "Assumption",
        "Clarification",
        "AmbiguityReport",
        "PlanStep",
        "PlanRevision",
        "ResearchPlan",
        "Budgets",
    ),
    "Synthesis": (
        "Conflict",
        "Resolution",
        "Triangulation",
        "Insight",
        "ThreadNode",
        "Thread",
        "CalcStep",
        "CalcRecord",
    ),
    "Report and verification": (
        "Claim",
        "VerifChecks",
        "VerifResult",
        "Citation",
        "DegradationNote",
        "Statement",
        "ParagraphBlock",
        "CalloutBlock",
        "TableBlock",
        "ChartSeries",
        "ChartSpec",
        "ChartBlock",
        "ReportSectionNode",
        "ReportDoc",
    ),
    "Run-time bookkeeping": ("ErrorRecord", "MetricResult", "NodeLatency", "TokenUsage"),
    "Tracing": ("Span", "SpanTokens", "SpanError"),
}


def exported_models() -> dict[str, type[BaseModel]]:
    """Return every model to export, keyed by class name.

    Collected from ``ara.models.__all__`` plus :data:`_EXTRA_MODELS`, so a model added to the
    package is exported automatically. The two abstract bases are skipped: they declare
    configuration, not a contract.
    """
    found: dict[str, type[BaseModel]] = {}
    for name in models.__all__:
        candidate = getattr(models, name)
        if (
            isinstance(candidate, type)
            and issubclass(candidate, BaseModel)
            and candidate.__name__ not in {"AraModel", "MutableAraModel"}
        ):
            found[candidate.__name__] = candidate
    for extra in _EXTRA_MODELS:
        found[extra.__name__] = extra
    return dict(sorted(found.items()))


def schema_for(model: type[BaseModel]) -> dict[str, Any]:
    """Return the JSON Schema for ``model``, with a stable ``$id``.

    The ``$id`` makes a written schema self-describing and lets one schema reference another
    without depending on where the files happen to sit on disk.
    """
    schema = model.model_json_schema(by_alias=True, mode="serialization")
    schema["$id"] = f"https://zetheta.local/ara-1/schemas/{model.__name__}.json"
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    return schema


def _render(schema: dict[str, Any]) -> str:
    """Render a schema as canonical, diff-friendly JSON."""
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _field_rows(model: type[BaseModel]) -> Iterator[tuple[str, str, str, str]]:
    """Yield ``(name, type, required, notes)`` for each field of ``model``."""
    schema = model.model_json_schema(mode="validation")
    required = set(schema.get("required", ()))
    for name, info in model.model_fields.items():
        annotation = info.annotation
        type_name = getattr(annotation, "__name__", None) or str(annotation).replace("typing.", "")
        notes: list[str] = []
        for meta in info.metadata:
            for attribute, label in (
                ("ge", ">="),
                ("le", "<="),
                ("gt", ">"),
                ("lt", "<"),
                ("min_length", "min len"),
                ("max_length", "max len"),
            ):
                value = getattr(meta, attribute, None)
                if value is not None:
                    notes.append(f"{label} {value}")
            pattern = getattr(meta, "pattern", None)
            if pattern is not None:
                notes.append(f"pattern `{pattern}`")
        if info.description:
            notes.append(info.description.split("\n")[0])
        yield (
            f"`{name}`",
            f"`{type_name}`",
            "yes" if name in required else "no",
            "; ".join(notes) or "-",
        )


def render_data_models_md(registry: dict[str, type[BaseModel]]) -> str:
    """Render the generated data-model summary.

    Args:
        registry: Models to document, keyed by class name.
    """
    lines = [
        "# Data models (generated)",
        "",
        "**Generated by `scripts/export_schemas.py`. Do not edit by hand.**",
        "",
        "Every model ARA-1 exchanges, with its fields, types and validation constraints. The",
        "machine-readable form of each is in `docs/schemas/<Model>.json`; `make check` fails if",
        "either output drifts from the models (`tests/unit/test_schema_export.py`).",
        "",
        "Design notes that apply throughout:",
        "",
        "- Models are **frozen** unless they genuinely evolve during a run (`Budgets` is the",
        "  exception). A record of fact that could be edited after a claim cites it would",
        "  invalidate that citation.",
        "- Unknown fields are **rejected**, not ignored. A provider that renames a field should",
        "  fail loudly rather than silently produce a report with a missing number.",
        "- Datetimes are timezone-aware UTC. A naive timestamp is refused rather than assumed.",
        "- A number is never bare: `Quantity` carries unit, scale and currency, and `Period`",
        "  carries its fiscal convention (PRD §31, §36).",
        "",
        f"{len(registry)} models in {len(_GROUPS)} groups.",
        "",
    ]

    documented: set[str] = set()
    for group, names in _GROUPS.items():
        present = [name for name in names if name in registry]
        if not present:
            continue
        lines += [f"## {group}", ""]
        for name in present:
            documented.add(name)
            lines += _render_model_section(name, registry[name])

    remaining = sorted(set(registry) - documented)
    if remaining:
        lines += ["## Other", ""]
        for name in remaining:
            lines += _render_model_section(name, registry[name])
    return "\n".join(lines)


def _render_model_section(name: str, model: type[BaseModel]) -> list[str]:
    """Render one model's heading, summary line and field table."""
    doc = (model.__doc__ or "").strip().split("\n")[0]
    rows = list(_field_rows(model))
    lines = [f"### {name}", "", doc or "_No description._", ""]
    if rows:
        lines += [
            "| Field | Type | Required | Constraints / notes |",
            "|---|---|---|---|",
            *(
                f"| {field} | {type_name} | {required} | {notes} |"
                for field, type_name, required, notes in rows
            ),
            "",
        ]
    else:  # pragma: no cover - every model here has fields
        lines += ["_No fields._", ""]
    return lines


def export_all(root: Path | None = None, *, check: bool = False) -> tuple[list[str], list[str]]:
    """Write (or verify) every schema and the summary.

    Args:
        root: Repository root; defaults to the detected project root.
        check: Verify only, writing nothing.

    Returns:
        ``(written, stale)`` — paths written, and paths whose committed content is out of date. In
        check mode ``written`` is empty.
    """
    base = root or project_root()
    schema_dir = base / SCHEMA_DIR
    registry = exported_models()

    written: list[str] = []
    stale: list[str] = []

    expected: dict[Path, str] = {
        schema_dir / f"{name}.json": _render(schema_for(model)) for name, model in registry.items()
    }
    expected[base / SUMMARY_PATH] = render_data_models_md(registry)

    if not check:
        schema_dir.mkdir(parents=True, exist_ok=True)

    for path, content in expected.items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == content:
            continue
        if check:
            stale.append(str(path.relative_to(base)))
        else:
            path.write_text(content, encoding="utf-8")
            written.append(str(path.relative_to(base)))

    # A schema file for a model that no longer exists is also drift.
    if schema_dir.exists():
        for path in sorted(schema_dir.glob("*.json")):
            if path not in expected:
                if check:
                    stale.append(f"{path.relative_to(base)} (orphaned)")
                else:
                    path.unlink()
                    written.append(f"{path.relative_to(base)} (removed)")
    return written, stale


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify the committed output is current; write nothing",
    )
    args = parser.parse_args(argv)

    written, stale = export_all(check=args.check)
    registry = exported_models()

    if args.check:
        if stale:
            print(f"{len(stale)} file(s) are out of date:")
            for path in stale:
                print(f"  - {path}")
            print("\nRun: python scripts/export_schemas.py")
            return 1
        print(f"All {len(registry)} schemas and the summary are current.")
        return 0

    print(f"Exported {len(registry)} model schemas to {SCHEMA_DIR}/ and wrote {SUMMARY_PATH}.")
    if written:
        print(f"{len(written)} file(s) changed:")
        for path in written[:20]:
            print(f"  - {path}")
        if len(written) > 20:
            print(f"  ... and {len(written) - 20} more")
    else:
        print("No changes.")
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through main() in tests
    raise SystemExit(main())
