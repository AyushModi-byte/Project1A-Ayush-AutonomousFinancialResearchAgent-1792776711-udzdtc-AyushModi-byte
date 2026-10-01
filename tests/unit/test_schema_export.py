"""Tests for scripts/export_schemas.py and the committed schema snapshot.

The snapshot test is the one that earns its keep: it fails when a model changes and the exported
schemas were not regenerated, so `docs/schemas/` and `docs/data_models.md` cannot drift into being
documentation of a system that no longer exists.
"""

import json
from pathlib import Path

import pytest
from pydantic import BaseModel

from scripts.export_schemas import (
    SCHEMA_DIR,
    SUMMARY_PATH,
    export_all,
    exported_models,
    main,
    render_data_models_md,
    schema_for,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


# --------------------------------------------------------------------------- the snapshot
def test_committed_schemas_are_current() -> None:
    """If this fails, run: python scripts/export_schemas.py"""
    _, stale = export_all(REPO_ROOT, check=True)
    assert not stale, (
        "exported schemas are out of date; run `python scripts/export_schemas.py`: "
        + ", ".join(stale)
    )


def test_check_mode_writes_nothing() -> None:
    before = {path: path.read_bytes() for path in (REPO_ROOT / SCHEMA_DIR).glob("*.json")}
    written, _ = export_all(REPO_ROOT, check=True)
    assert written == []
    assert {path: path.read_bytes() for path in (REPO_ROOT / SCHEMA_DIR).glob("*.json")} == before


def test_every_model_has_a_committed_schema() -> None:
    expected = {f"{name}.json" for name in exported_models()}
    present = {path.name for path in (REPO_ROOT / SCHEMA_DIR).glob("*.json")}
    assert expected == present


def test_summary_document_exists_and_names_every_model() -> None:
    text = (REPO_ROOT / SUMMARY_PATH).read_text(encoding="utf-8")
    for name in exported_models():
        assert f"### {name}" in text, f"{name} is missing from {SUMMARY_PATH}"


def test_summary_warns_against_hand_editing() -> None:
    text = (REPO_ROOT / SUMMARY_PATH).read_text(encoding="utf-8")
    assert "Do not edit by hand" in text


# --------------------------------------------------------------------------- registry
def test_registry_covers_the_core_models() -> None:
    names = set(exported_models())
    for required in (
        "Evidence",
        "ToolResult",
        "MemoryRecord",
        "Episode",
        "Claim",
        "VerifResult",
        "Conflict",
        "Resolution",
        "Insight",
        "Thread",
        "CalcRecord",
        "DegradationNote",
        "ErrorRecord",
        "MetricResult",
        "Request",
        "QueryProfile",
        "AmbiguityReport",
        "Assumption",
        "ResearchPlan",
        "PlanStep",
        "Budgets",
        "Provenance",
        "Span",
    ):
        assert required in names, f"{required} is not exported"


def test_registry_excludes_the_abstract_bases() -> None:
    """``AraModel`` declares configuration, not a contract."""
    assert "AraModel" not in exported_models()
    assert "MutableAraModel" not in exported_models()


def test_registry_is_sorted_for_stable_diffs() -> None:
    names = list(exported_models())
    assert names == sorted(names)


def test_every_registry_entry_is_a_pydantic_model() -> None:
    assert all(issubclass(model, BaseModel) for model in exported_models().values())


# --------------------------------------------------------------------------- schema content
def test_schema_carries_an_id_and_a_dialect() -> None:
    from ara.models import Evidence

    schema = schema_for(Evidence)
    assert schema["$id"].endswith("/Evidence.json")
    assert "json-schema.org" in schema["$schema"]


def test_schema_records_required_fields() -> None:
    from ara.models import Evidence

    required = set(schema_for(Evidence).get("required", ()))
    assert {"evidence_id", "kind", "source", "extraction_confidence"} <= required


def test_schema_records_enum_vocabularies() -> None:
    """A consumer must be able to see the closed vocabulary without reading Python."""
    from ara.models import Claim

    schema = schema_for(Claim)
    kinds = schema["$defs"]["ClaimKind"]["enum"]
    assert set(kinds) == {"FACT", "CALCULATION", "INTERPRETATION", "UNCERTAINTY"}


def test_schema_records_numeric_bounds() -> None:
    from ara.models import Evidence

    confidence = schema_for(Evidence)["properties"]["extraction_confidence"]
    assert confidence["minimum"] == 0.0
    assert confidence["maximum"] == 1.0


def test_span_schema_uses_the_blueprint_field_name() -> None:
    """Blueprint §12 calls the error field ``class``; the alias must survive into the schema."""
    from ara.tracing import SpanError

    assert "class" in schema_for(SpanError)["properties"]


def test_committed_schema_matches_a_freshly_generated_one() -> None:
    from ara.models import Evidence

    committed = json.loads((REPO_ROOT / SCHEMA_DIR / "Evidence.json").read_text(encoding="utf-8"))
    assert committed == schema_for(Evidence)


# --------------------------------------------------------------------------- write path
def test_export_writes_schemas_and_summary(tmp_path: Path) -> None:
    written, stale = export_all(tmp_path)
    assert stale == []
    assert len(list((tmp_path / SCHEMA_DIR).glob("*.json"))) == len(exported_models())
    assert (tmp_path / SUMMARY_PATH).exists()
    assert str(SUMMARY_PATH) in {path.replace("\\", "/") for path in written} or any(
        "data_models" in path for path in written
    )


def test_second_export_is_a_no_op(tmp_path: Path) -> None:
    """Deterministic output, so re-running produces no diff."""
    export_all(tmp_path)
    written, _ = export_all(tmp_path)
    assert written == []


def test_export_detects_a_stale_file(tmp_path: Path) -> None:
    export_all(tmp_path)
    target = tmp_path / SCHEMA_DIR / "Evidence.json"
    target.write_text("{}", encoding="utf-8")
    _, stale = export_all(tmp_path, check=True)
    assert any("Evidence.json" in path for path in stale)


def test_export_detects_an_orphaned_schema(tmp_path: Path) -> None:
    """A schema for a model that no longer exists is drift too."""
    export_all(tmp_path)
    orphan = tmp_path / SCHEMA_DIR / "GoneAway.json"
    orphan.write_text("{}", encoding="utf-8")
    _, stale = export_all(tmp_path, check=True)
    assert any("orphaned" in path for path in stale)
    export_all(tmp_path)
    assert not orphan.exists()


def test_summary_renders_field_tables() -> None:
    from ara.models import Quantity

    text = render_data_models_md({"Quantity": Quantity})
    assert "### Quantity" in text
    assert "| Field | Type | Required | Constraints / notes |" in text
    assert "`value`" in text


def test_summary_includes_the_design_notes() -> None:
    text = render_data_models_md(exported_models())
    assert "frozen" in text
    assert "timezone-aware UTC" in text


# --------------------------------------------------------------------------- CLI
def test_cli_check_passes_on_the_committed_output(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--check"]) == 0
    assert "are current" in capsys.readouterr().out


def test_cli_reports_a_count_when_writing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("scripts.export_schemas.project_root", lambda: tmp_path)
    assert main([]) == 0
    output = capsys.readouterr().out
    assert "Exported" in output
    assert "model schemas" in output


def test_cli_check_fails_when_output_is_stale(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("scripts.export_schemas.project_root", lambda: tmp_path)
    assert main(["--check"]) == 1
    assert "out of date" in capsys.readouterr().out
