"""Report templates, rendering policy and deterministic charts (P17)."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml

from ara.errors import ConfigError
from ara.models.enums import ReportSection
from ara.models.report_blocks import ChartSeries, ChartSpec
from tests.unit.report_support import (
    FakeClock,
    args,
    chart,
    fact,
    para,
    section_blocks,
)
from tools.report_charts import ChartError, ChartWriter, chart_filename
from tools.report_config import (
    AUTO_SECTIONS,
    list_templates,
    load_policy,
    load_template,
)
from tools.report_generator import ReportGeneratorTool
from tools.report_models import ReportGeneratorData, SectionInput

TEMPLATES = Path(__file__).resolve().parents[2] / "tools" / "templates"
EXPECTED = {
    "full_report", "company_profile", "earnings_analysis", "risk_assessment", "comparison",
    "investigation", "disambiguated_analysis", "sector_thematic", "executive_brief",
    "data_table", "risk_alert",
}  # fmt: skip
#: PRD section 44 page targets (min, max) for the report types it names.
PRD_PAGES = {
    "company_profile": (3, 5),
    "earnings_analysis": (5, 7),
    "risk_assessment": (8, 10),
    "comparison": (10, 12),
    "investigation": (8, 10),
    "disambiguated_analysis": (5, 7),
    "sector_thematic": (10, 15),
    "full_report": (15, 20),
}


# ============================================================================ templates
def test_exactly_the_eleven_required_templates_ship() -> None:
    assert set(list_templates()) == EXPECTED


def test_the_full_report_has_the_fourteen_sections_of_prd_44_in_order() -> None:
    template = load_template("full_report")
    assert template.section_names == tuple(ReportSection)
    assert len(template.required_sections) == 14


@pytest.mark.parametrize("template_id", sorted(EXPECTED))
def test_every_template_lists_required_sections_and_the_auto_three(template_id: str) -> None:
    template = load_template(template_id)
    assert template.required_sections
    assert set(template.required_sections) >= AUTO_SECTIONS
    assert ReportSection.EXECUTIVE_SUMMARY in template.section_names or template_id == "data_table"
    assert set(template.required_sections) <= set(template.section_names)


@pytest.mark.parametrize(("template_id", "pages"), sorted(PRD_PAGES.items()))
def test_page_targets_follow_prd_44(template_id: str, pages: tuple[int, int]) -> None:
    template = load_template(template_id)
    assert (template.min_pages, template.max_pages) == pages


@pytest.mark.parametrize("template_id", sorted(EXPECTED))
async def test_a_template_renders_with_all_its_required_sections_and_none_missing(
    template_id: str, tmp_path: Path
) -> None:
    template = load_template(template_id)
    given = [
        SectionInput(section=s, blocks=tuple(section_blocks(s)))
        for s in template.required_sections
        if s not in AUTO_SECTIONS
    ]
    tool = ReportGeneratorTool(assets_dir=tmp_path, clock=FakeClock())
    result = await tool.run(args(template_id, sections=given))
    data = ReportGeneratorData.model_validate(result.data)
    md = data.report.markdown or ""
    assert not data.not_completed  # CO-1: every required section is present
    for section in template.required_sections:
        assert f"## {load_policy().headings[section]}" in md
    assert data.required_sections == template.required_sections


def _copy_templates(tmp_path: Path) -> Path:
    target = tmp_path / "templates"
    shutil.copytree(TEMPLATES, target)
    return target


def _edit(path: Path, change: Any) -> None:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(raw)
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")


def test_a_template_without_the_auto_sections_is_a_config_error(tmp_path: Path) -> None:
    folder = _copy_templates(tmp_path)

    def drop_sources(raw: dict[str, Any]) -> None:
        raw["sections"] = [s for s in raw["sections"] if s["section"] != "sources"]

    _edit(folder / "executive_brief.yaml", drop_sources)
    with pytest.raises(ConfigError, match="omits"):
        load_template("executive_brief", folder)


def test_sections_out_of_prd_order_are_a_config_error(tmp_path: Path) -> None:
    folder = _copy_templates(tmp_path)
    _edit(folder / "executive_brief.yaml", lambda raw: raw["sections"].reverse())
    with pytest.raises(ConfigError, match="not in PRD section 44 order"):
        load_template("executive_brief", folder)


def test_a_repeated_section_and_an_optional_auto_section_are_config_errors(tmp_path: Path) -> None:
    folder = _copy_templates(tmp_path)
    _edit(folder / "executive_brief.yaml", lambda raw: raw["sections"].append(raw["sections"][0]))
    with pytest.raises(ConfigError, match="twice"):
        load_template("executive_brief", folder)
    folder = _copy_templates(tmp_path / "second")

    def optional_sources(raw: dict[str, Any]) -> None:
        for s in raw["sections"]:
            if s["section"] == "sources":
                s["required"] = False

    _edit(folder / "executive_brief.yaml", optional_sources)
    with pytest.raises(ConfigError, match="must be required"):
        load_template("executive_brief", folder)


def test_a_template_whose_id_does_not_match_its_file_is_a_config_error(tmp_path: Path) -> None:
    folder = _copy_templates(tmp_path)
    shutil.copy(folder / "executive_brief.yaml", folder / "renamed.yaml")
    with pytest.raises(ConfigError, match="declares id"):
        load_template("renamed", folder)


def test_a_template_without_page_targets_is_a_config_error(tmp_path: Path) -> None:
    folder = _copy_templates(tmp_path)
    _edit(folder / "executive_brief.yaml", lambda raw: raw.pop("target_pages"))
    with pytest.raises(ConfigError, match="target_pages"):
        load_template("executive_brief", folder)


def test_an_unknown_template_names_the_available_ones() -> None:
    with pytest.raises(ConfigError, match=r"available: .*full_report"):
        load_template("bogus")


def test_the_policy_gives_every_section_a_heading_and_a_not_advice_disclaimer() -> None:
    policy = load_policy()
    assert set(policy.headings) == set(ReportSection)
    assert "not investment advice" in policy.disclaimer
    assert policy.words_per_page == 500  # the prompt's heuristic


def test_a_policy_without_the_disclaimer_wording_is_a_config_error(tmp_path: Path) -> None:
    raw = yaml.safe_load(Path("config/report.yaml").read_text(encoding="utf-8"))
    raw["disclaimer"] = "This is a perfectly ordinary report with no warning at all."
    path = tmp_path / "report.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ConfigError, match="not investment advice"):
        load_policy(path)
    raw["headings"].pop("sources")
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ConfigError, match="no heading"):
        load_policy(path)


# ============================================================================ charts
def spec(kind: str = "bar", title: str = "Revenue") -> ChartSpec:
    return chart(title, kind=kind).chart


@pytest.mark.parametrize("kind", ["bar", "line"])
def test_a_chart_is_a_real_png_in_the_assets_directory(kind: str, tmp_path: Path) -> None:
    name = ChartWriter(tmp_path / "assets", load_policy()).write(spec(kind))
    data = (tmp_path / "assets" / name).read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(data) > 1000


def test_the_same_spec_gives_the_same_name_and_the_same_bytes(tmp_path: Path) -> None:
    first = ChartWriter(tmp_path / "a", load_policy()).write(spec())
    second = ChartWriter(tmp_path / "b", load_policy()).write(spec())
    assert first == second == chart_filename(spec())
    one = hashlib.sha256((tmp_path / "a" / first).read_bytes()).hexdigest()
    two = hashlib.sha256((tmp_path / "b" / second).read_bytes()).hexdigest()
    assert one == two


def test_the_png_carries_no_software_version_or_timestamp(tmp_path: Path) -> None:
    name = ChartWriter(tmp_path, load_policy()).write(spec())
    data = (tmp_path / name).read_bytes()
    assert b"matplotlib" not in data
    assert b"Software" not in data
    assert b"tIME" not in data


def test_a_different_spec_gets_a_different_name() -> None:
    assert chart_filename(spec(title="One")) != chart_filename(spec(title="Two"))
    assert chart_filename(spec("bar")) != chart_filename(spec("line"))


def test_a_second_write_reuses_the_existing_file(tmp_path: Path) -> None:
    writer = ChartWriter(tmp_path, load_policy())
    name = writer.write(spec())
    before = (tmp_path / name).stat().st_mtime_ns
    assert writer.write(spec()) == name
    assert (tmp_path / name).stat().st_mtime_ns == before


def test_multi_series_and_many_labels_still_draw(tmp_path: Path) -> None:
    many = ChartSpec(
        kind="bar",
        title="Two series",
        x_labels=tuple(f"Q{i}" for i in range(8)),
        series=(
            ChartSeries(name="A", values=tuple(range(8))),  # type: ignore[arg-type]
            ChartSeries(name="B", values=tuple(range(8, 16))),  # type: ignore[arg-type]
        ),
    )
    assert (tmp_path / ChartWriter(tmp_path, load_policy()).write(many)).is_file()


def test_misaligned_series_are_rejected_when_the_spec_is_built() -> None:
    with pytest.raises(ValueError, match="values for 2 labels"):
        ChartSpec(
            kind="line",
            title="Bad",
            x_labels=("a", "b"),
            series=(ChartSeries(name="s", values=(1,)),),  # type: ignore[arg-type]
        )


def test_an_unwritable_assets_directory_is_a_chart_error(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("not a directory", encoding="utf-8")
    with pytest.raises(ChartError, match="could not draw chart"):
        ChartWriter(blocker / "assets", load_policy()).write(spec())


async def test_a_chart_that_cannot_be_drawn_falls_back_to_a_table(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("not a directory", encoding="utf-8")
    secs = [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY,
            blocks=(para(fact("Kept.", "E1")), chart("Revenue trend")),
        )
    ]
    tool = ReportGeneratorTool(assets_dir=blocker / "assets", clock=FakeClock())
    result = await tool.run(args("executive_brief", sections=secs))
    data = ReportGeneratorData.model_validate(result.data)
    md = data.report.markdown or ""
    assert "chart could not be drawn; values shown as a table" in md
    assert "| Revenue | 100 | 110 |" in md
    assert any("shown as a table" in w for w in data.warnings)
    assert not data.chart_files


async def test_a_rendered_chart_is_referenced_relative_to_results(tmp_path: Path) -> None:
    secs = [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY,
            blocks=(para(fact("Kept.", "E1")), chart("Revenue trend")),
        )
    ]
    tool = ReportGeneratorTool(assets_dir=tmp_path / "assets", clock=FakeClock())
    data = ReportGeneratorData.model_validate(
        (await tool.run(args("executive_brief", sections=secs))).data
    )
    (file,) = data.chart_files
    assert file.startswith("assets/chart-")
    assert (tmp_path / file).is_file()
    assert f"![Revenue trend]({file})" in (data.report.markdown or "")
    assert "_Figure: Revenue trend. Source: [E1]_" in (data.report.markdown or "")
