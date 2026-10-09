"""The ``ara`` command line (P25), driven through typer's test runner over the recordings."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from scripts.cli import app
from tests.unit.disambig_support import MARKETS
from tests.unit.graph_support import MICROSOFT

runner = CliRunner()


def ansi(text: str) -> str:
    """Strip terminal styling so assertions read the words."""
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def research(tmp_path: Path, *args: str, query: str = MICROSOFT, **kw: object) -> Result:
    return runner.invoke(
        app,
        ["research", query, "--output-dir", str(tmp_path), "--no-memory", *args],
        **kw,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------- mode choice
def test_a_run_must_choose_a_mode_and_nothing_defaults_to_the_network(tmp_path: Path) -> None:
    result = research(tmp_path)
    assert result.exit_code == 2
    assert "exactly one of --live" in ansi(result.output + (result.stderr or ""))
    assert not (tmp_path / "run_summary.md").exists()


def test_choosing_both_modes_is_refused(tmp_path: Path) -> None:
    result = research(tmp_path, "--live", "--offline-replay")
    assert result.exit_code == 2


def test_live_without_a_model_key_exits_with_an_error_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("GOOGLE_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "MISTRAL_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    from ara.config import get_settings

    get_settings.cache_clear()
    result = research(tmp_path, "--live", "--non-interactive")
    # The developer's own .env may hold a key; either way there is no traceback.
    assert result.exception is None or isinstance(result.exception, SystemExit)
    if result.exit_code == 1:
        assert "error:" in ansi(result.output + (result.stderr or ""))


# ---------------------------------------------------------------------------- the offline run
def test_an_offline_run_writes_its_artefacts_and_prints_the_summary_path(tmp_path: Path) -> None:
    result = research(tmp_path, "--offline-replay", "--non-interactive", "--quiet")
    assert result.exit_code == 0, result.output
    assert (tmp_path / "run_summary.md").exists()
    assert (tmp_path / "final_state.json").exists()
    assert any((tmp_path / "traces").glob("tr_*.jsonl"))
    assert str(tmp_path / "run_summary.md") in ansi(result.stdout).replace("\n", "")


def test_progress_is_printed_per_node_unless_quiet(tmp_path: Path) -> None:
    loud = research(tmp_path / "a", "--offline-replay", "--non-interactive")
    quiet = research(tmp_path / "b", "--offline-replay", "--non-interactive", "--quiet")
    loud_text = ansi(loud.output + (loud.stderr or ""))
    quiet_text = ansi(quiet.output + (quiet.stderr or ""))
    assert "ok intake" in loud_text
    assert "ok memory_writer" in loud_text
    assert "ok intake" not in quiet_text


def test_the_urgency_and_format_options_reach_the_run(tmp_path: Path) -> None:
    result = research(
        tmp_path,
        "--offline-replay",
        "--non-interactive",
        "--quiet",
        "--urgency",
        "urgent",
        "--format",
        "executive_brief",
        "--stakeholder",
        "portfolio_manager",
    )
    assert result.exit_code == 0, result.output
    text = (tmp_path / "run_summary.md").read_text("utf-8")
    assert "Urgency: urgent; format: executive_brief" in text


def test_a_clarifying_question_is_asked_on_the_terminal_and_the_answer_used(
    tmp_path: Path,
) -> None:
    result = research(tmp_path, "--offline-replay", "--quiet", query=MARKETS, input="2\n")
    assert result.exit_code == 0, result.output
    assert "Clarification needed" in ansi(result.output + (result.stderr or ""))
    assert "Interest rates and bond markets" in (tmp_path / "final_state.json").read_text("utf-8")


def test_non_interactive_mode_never_prompts(tmp_path: Path) -> None:
    result = research(tmp_path, "--offline-replay", "--non-interactive", "--quiet", query=MARKETS)
    assert result.exit_code == 0, result.output
    assert "Clarification needed" not in ansi(result.output + (result.stderr or ""))


def test_fault_injection_is_selectable_and_a_mistyped_profile_is_an_error(tmp_path: Path) -> None:
    ok = research(
        tmp_path / "ok", "--offline-replay", "--non-interactive", "--quiet",
        "--inject-faults", "baseline",
    )  # fmt: skip
    assert ok.exit_code == 0, ok.output
    bad = research(
        tmp_path / "bad", "--offline-replay", "--non-interactive", "--quiet",
        "--inject-faults", "chaos",
    )  # fmt: skip
    assert bad.exit_code == 1
    assert "chaos" in ansi(bad.output + (bad.stderr or ""))


def test_an_empty_query_is_a_clean_error(tmp_path: Path) -> None:
    result = research(tmp_path, "--offline-replay", "--non-interactive", "--quiet", query="  ")
    assert result.exit_code == 1
    assert "empty" in ansi(result.output + (result.stderr or ""))


def test_an_unknown_option_value_is_rejected_by_the_parser(tmp_path: Path) -> None:
    result = research(tmp_path, "--offline-replay", "--urgency", "whenever")
    assert result.exit_code == 2


# ---------------------------------------------------------------------------- resume and help
def test_resume_reopens_a_finished_run_from_its_checkpoint(tmp_path: Path) -> None:
    first = research(tmp_path, "--offline-replay", "--non-interactive", "--quiet")
    assert first.exit_code == 0, first.output
    session = re.search(r"Run (ses_[0-9a-f]+) finished", ansi(first.output + (first.stderr or "")))
    assert session is not None
    again = runner.invoke(
        app,
        [
            "resume", session.group(1), "--output-dir", str(tmp_path),
            "--offline-replay", "--no-memory", "--quiet",
        ],
    )  # fmt: skip
    assert again.exit_code == 0, again.output
    assert "finished" in ansi(again.output + (again.stderr or ""))


def test_resume_without_a_checkpoint_is_a_clean_error(tmp_path: Path) -> None:
    result = runner.invoke(
        app, ["resume", "ses_none", "--output-dir", str(tmp_path), "--offline-replay"]
    )
    assert result.exit_code == 1
    assert "No checkpoint" in ansi(result.output + (result.stderr or ""))


def test_help_lists_the_documented_flags() -> None:
    text = ansi(runner.invoke(app, ["research", "--help"]).output)
    for flag in (
        "--urgency",
        "--format",
        "--non-interactive",
        "--live",
        "--offline-replay",
        "--inject-faults",
        "--output-dir",
    ):
        assert flag in text, flag
    assert "research" in ansi(runner.invoke(app, ["--help"]).output)
