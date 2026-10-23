"""The trace gallery is built from real traces, cites real spans and contains no secret (P52)."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from ara.config import project_root
from ara.logging import clear_secrets, register_secret
from scripts.build_trace_gallery import (
    CURATED,
    DRAFT,
    GALLERY,
    SECRET_PATTERNS,
    assert_clean,
    build,
    render,
    write_curated,
)
from scripts.trace_select import CRITERIA, Pick, RunTrace, Selection, load_traces, select

ROOT = project_root()
TEXT = (ROOT / GALLERY).read_text(encoding="utf-8")
CURATED_FILES = sorted((ROOT / CURATED).glob("*.trace.jsonl"))
SPAN_ID = re.compile(r"sp_[0-9a-f]{8}")


def span(kind: str, name: str, n: int, **attrs: object) -> dict[str, object]:
    return {
        "attrs": attrs,
        "component": "test",
        "kind": kind,
        "latency_ms": 1,
        "name": name,
        "span_id": f"sp_{n:08x}",
        "status": "ok",
        "trace_id": "tr_test",
        "ts_end": f"2026-01-01T00:00:{n:02d}Z",
        "ts_start": f"2026-01-01T00:00:{n:02d}Z",
    }


def run_trace(name: str, *spans: dict[str, object]) -> RunTrace:
    return RunTrace(
        name=name, spans=tuple(spans), run={"session_id": "ses_t"}, generated_at="", challenge=None
    )


def test_the_gallery_shows_five_to_eight_traces() -> None:
    assert 5 <= len(CURATED_FILES) <= 8
    assert TEXT.count("**Timeline (Thought → Action → Observation)**") == len(CURATED_FILES)


def test_every_trace_has_a_run_identity() -> None:
    assert len(re.findall(r"- Trace ID `tr_[0-9a-f]+`; session `ses_[0-9a-f]+`", TEXT)) == len(
        CURATED_FILES
    )
    assert TEXT.count("- Recorded 20") == len(CURATED_FILES)
    assert "fault-injection seed 80000008" in TEXT


def test_every_span_the_gallery_cites_is_in_a_curated_trace() -> None:
    known = {
        json.loads(line)["span_id"]
        for path in CURATED_FILES
        for line in path.read_text(encoding="utf-8").splitlines()
    }
    cited = set(SPAN_ID.findall(TEXT))
    assert len(cited) > 50
    assert cited <= known, sorted(cited - known)[:5]


def test_each_section_cites_spans_from_its_own_trace() -> None:
    sections = re.split(r"^## \d+\. ", TEXT, flags=re.M)[1:]
    assert len(sections) == len(CURATED_FILES)
    for section in sections:
        name = re.search(r"results/traces/curated/(\w+)\.trace\.jsonl", section)
        assert name is not None
        own = {
            json.loads(x)["span_id"]
            for x in (ROOT / CURATED / f"{name.group(1)}.trace.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        }
        assert set(SPAN_ID.findall(section)) <= own


def test_the_commentary_is_marked_as_a_draft_for_the_author() -> None:
    assert TEXT.count(DRAFT) == len(CURATED_FILES)


def test_the_unmet_breaker_criterion_is_reported_not_filled() -> None:
    assert "**none of the recorded traces shows it**" in TEXT
    assert "Circuit-breaker trip" in TEXT


def test_no_secret_pattern_is_in_the_gallery_or_the_curated_traces() -> None:
    assert not SECRET_PATTERNS.search(TEXT)
    for path in CURATED_FILES:
        assert not SECRET_PATTERNS.search(path.read_text(encoding="utf-8")), path.name


def test_the_committed_gallery_is_current() -> None:
    text, _ = build(ROOT)
    assert text == TEXT


def test_the_gallery_builds_from_the_curated_copies_alone(tmp_path: Path) -> None:
    for name in ("results/traces/curated",):
        shutil.copytree(ROOT / name, tmp_path / name)
    for path in (ROOT / "results").glob("challenge_*.metrics.json"):
        (tmp_path / "results").mkdir(exist_ok=True)
        shutil.copy(path, tmp_path / "results" / path.name)
    traces = load_traces(tmp_path)
    assert {t.name for t in traces} == {p.name.removesuffix(".trace.jsonl") for p in CURATED_FILES}


def test_a_registered_secret_is_removed_from_the_curated_copy(tmp_path: Path) -> None:
    secret = "correct-horse-battery-staple-9f31"  # noqa: S105 - a fake value, registered to prove it is masked
    register_secret(secret)
    try:
        trace = run_trace(
            "leaky",
            span(
                "tool_call",
                "web_search",
                1,
                tool="web_search",
                note=f"url?key={secret}",
                api_key="x",
            ),
        )
        selection = Selection(picks=[Pick("memory", trace, ("sp_00000001",), 1.0)])
        (path,) = write_curated(selection, tmp_path)
    finally:
        clear_secrets()
    body = path.read_text(encoding="utf-8")
    assert secret not in body
    assert '"api_key": "x"' not in body


def test_a_key_shaped_string_stops_the_build(tmp_path: Path) -> None:
    key = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2"
    trace = run_trace("leaky", span("tool_call", "web_search", 1, note=key))
    selection = Selection(picks=[Pick("memory", trace, ("sp_00000001",), 1.0)])
    with pytest.raises(ValueError, match="possible secret"):
        write_curated(selection, tmp_path)
    with pytest.raises(ValueError, match="possible secret"):
        assert_clean(f"x {key} y")


def test_a_breaker_trip_in_a_trace_is_picked_and_its_absence_is_reported() -> None:
    plain = run_trace("plain", span("tool_call", "web_search", 1, breaker_state="closed"))
    tripped = run_trace("tripped", span("tool_call", "web_search", 2, breaker_state="open"))
    keys = {c.key for c in select([plain]).unmet}
    assert "breaker" in keys
    picks = {p.criterion: p.trace.name for p in select([plain, tripped]).picks}
    assert picks["breaker"] == "tripped"


def test_one_trace_showing_two_behaviours_appears_once() -> None:
    both = run_trace(
        "both",
        span("injected_fault", "financial_data_api", 1, seed=7),
        span("fallback", "financial_data_api", 2, outcome="served", primary="financial_data_api"),
        span("disambiguation", "disambiguator", 3, delta={"assumptions": 2, "entities": 1}),
    )
    selection = select([both])
    assert {p.criterion for p in selection.picks} == {"fallback", "disambiguation"}
    assert len(selection.by_trace()) == 1
    text = render(selection)
    assert text.count("**Timeline") == 1
    assert "fault-injection seed 7" in text


def test_every_criterion_has_a_distinct_rank_and_title() -> None:
    assert len({c.rank for c in CRITERIA}) == len(CRITERIA)
    assert len({c.title for c in CRITERIA}) == len(CRITERIA)
