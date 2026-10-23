"""The final evaluation report is generated from the metrics files and is current (P53)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from ara.config import project_root
from evaluation.specs import load_specs
from scripts.build_final_report import DOC, build
from scripts.final_report_data import load_final_data, tools_with_data

ROOT = project_root()
TEXT = (ROOT / DOC).read_text(encoding="utf-8")
DATA = load_final_data(ROOT)
SECTION = re.compile(r"^## 2\. .*?(?=^## 3\.)", re.M | re.S)
KEY_PATTERN = r"(sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|gsk_[A-Za-z0-9]{20,})"


def metrics_of(number: int) -> list[dict[str, dict[str, object]]]:
    path = ROOT / "results" / f"challenge_{number}.metrics.json"
    outcomes: list[dict[str, dict[str, object]]] = json.loads(path.read_text(encoding="utf-8"))[
        "outcomes"
    ]
    return outcomes


def matrix_rows() -> dict[str, list[str]]:
    block = SECTION.search(TEXT)
    assert block is not None
    rows = {}
    for line in block.group(0).splitlines():
        cells = [c.strip() for c in line.split("|")]
        if len(cells) > 5 and re.fullmatch(r"[A-Z]{2}-\d", cells[1]):
            rows[cells[1]] = cells[4:-1]
    return rows


def test_the_committed_report_is_current() -> None:
    assert build(ROOT) == TEXT


def test_all_22_metrics_appear_in_the_matrix_for_all_8_challenges() -> None:
    rows = matrix_rows()
    assert set(rows) == {spec.id.value for spec in load_specs().metrics}
    assert len(rows) == 22
    assert all(len(cells) >= 8 for cells in rows.values())


def test_every_matrix_cell_is_the_value_in_the_metrics_file() -> None:
    rows = matrix_rows()
    for number in range(1, 9):
        for outcome in metrics_of(number):
            result = outcome["result"]
            cell = rows[str(result["metric_id"])][number - 1]
            if result["value"] is None:
                assert cell in {"n/a", "pending"}, (number, result["metric_id"], cell)
            else:
                shown = float(cell.split()[0].replace(",", ""))
                key = (number, result["metric_id"])
                assert shown == pytest.approx(float(str(result["value"])), rel=0.01), key


def test_a_missing_value_is_listed_with_the_runners_reason() -> None:
    gaps = TEXT.split("## 8. Metrics with no value")[1].split("## 9.")[0]
    missing = [
        (number, o["result"])
        for number in range(1, 9)
        for o in metrics_of(number)
        if o["result"]["value"] is None
    ]
    assert len(re.findall(r"^\| C\d \| [A-Z]{2}-\d \|", gaps, re.M)) == len(missing)
    for _, result in missing:
        assert str(result["reason_if_none"])[:60] in gaps


def test_the_scores_section_shows_the_700_point_total_and_the_mapping() -> None:
    assert "/700" in TEXT
    for dimension in ("accuracy", "completeness", "insight", "architecture"):
        assert re.search(rf"^\| {dimension} \| [A-Z]{{2}}-\d", TEXT, re.M)
    pattern = r"^\| (?:accuracy|completeness|insight|architecture) \| ([^|]+) \|"
    ids = [i.strip() for cell in re.findall(pattern, TEXT, re.M) for i in cell.split(",")]
    assert sorted(ids) == sorted(spec.id.value for spec in load_specs().metrics)


def test_all_five_badges_are_reported_with_a_status_and_a_reason() -> None:
    titles = (
        "Zero Hallucination",
        "Memory Master",
        "Resilience",
        "Insight Generator",
        "Full Stack",
    )
    for title in titles:
        row = rf"^\| {title} \| (awarded|not_awarded|not_evaluable) \| .{{10,}}"
        assert re.search(row, TEXT, re.M)
    assert len(DATA.badges) == 5


def test_a_tool_counts_as_used_only_when_a_call_returned_data(tmp_path: Path) -> None:
    trace = tmp_path / "t.jsonl"
    spans = [
        {"kind": "tool_call", "attrs": {"tool": "web_search", "status": "ok"}},
        {"kind": "tool_call", "attrs": {"tool": "news_sentiment", "status": "error"}},
        {"kind": "tool_call", "attrs": {"tool": "peer_comparison", "status": "partial"}},
        {"kind": "tool_call", "attrs": {"tool": "earnings_transcript", "status": "fallback"}},
        {"kind": "thought", "attrs": {"chosen_tool": "company_profile"}},
    ]
    trace.write_text("\n".join(json.dumps(s) for s in spans), encoding="utf-8")
    assert tools_with_data(trace) == {"web_search", "peer_comparison", "earnings_transcript"}


def test_a_challenge_without_gold_is_reported_not_substituted() -> None:
    assert re.search(r"^\| C5 \| NO_GOLD \| n/a \| n/a \| n/a \| n/a \| n/a \|", TEXT, re.M)


def test_the_report_names_no_secret_and_is_long_enough_to_be_a_report() -> None:
    assert not re.search(KEY_PATTERN, TEXT)
    assert len(TEXT.split()) > 3000
