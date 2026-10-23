"""The generic challenge runner and its challenge table (P37)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from agent.fault_injection import load_fault_config
from ara.config import project_root
from ara.errors import ConfigError
from ara.models.enums import SpanKind
from ara.tracing import Span
from graph.challenges import load_challenge, load_challenges
from scripts.run_challenge import app

pytestmark = pytest.mark.slow  # full runs, 3 minutes between them; excluded from `make test-fast`

runner = CliRunner()
PROMPTS = project_root() / "docs" / "IMPLEMENTATION_PROMPTS_PART3.md"


def ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def run(*args: str) -> tuple[int, str]:
    result = runner.invoke(app, list(args))
    return result.exit_code, ansi(result.output + (result.stderr or ""))


# ------------------------------------------------------------------ the challenge table
def test_the_table_holds_the_eight_challenges() -> None:
    table = load_challenges()
    assert sorted(table) == list(range(1, 9))
    assert all(c.number == n and c.title and c.query for n, c in table.items())


def test_every_query_is_the_one_the_challenge_prompt_gives_verbatim() -> None:
    queries = re.findall(r'^QUERY[^:\n]*: "(.+)"$', PROMPTS.read_text("utf-8"), re.MULTILINE)
    assert [c.query for _, c in sorted(load_challenges().items())] == queries


def test_every_default_fault_profile_exists_and_only_challenge_eight_injects() -> None:
    for number, challenge in load_challenges().items():
        config = load_fault_config(challenge.faults)
        assert config.active is (number == 8), number


def test_an_unknown_challenge_is_a_configuration_error() -> None:
    with pytest.raises(ConfigError, match="no challenge 99"):
        load_challenge(99)


def test_a_malformed_table_is_a_configuration_error(tmp_path: Path) -> None:
    (tmp_path / "challenges.yaml").write_text(
        yaml.safe_dump({"version": 1, "challenges": {1: {"title": "x", "query": "short"}}}),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="invalid"):
        load_challenges(tmp_path)
    (tmp_path / "challenges.yaml").write_text("not: [valid", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read"):
        load_challenges(tmp_path)


# ------------------------------------------------------------------ the command
def test_a_challenge_or_a_query_is_required_but_not_both(tmp_path: Path) -> None:
    code, text = run("--offline-replay", "--output-dir", str(tmp_path))
    assert code == 2
    assert "exactly one of --challenge and --query" in text
    code, text = run("--challenge", "1", "--query", "Describe Acme.", "--offline-replay")
    assert code == 2
    assert "exactly one of --challenge and --query" in text


def test_a_mode_is_required_and_nothing_defaults_to_the_network(tmp_path: Path) -> None:
    code, text = run("--challenge", "1", "--output-dir", str(tmp_path))
    assert code == 2
    assert "exactly one of --live" in text
    assert not list(tmp_path.iterdir())


def test_an_unknown_challenge_exits_with_an_error_not_a_traceback(tmp_path: Path) -> None:
    code, text = run("--challenge", "99", "--offline-replay", "--output-dir", str(tmp_path))
    assert code == 1
    assert "no challenge 99" in text


def test_a_free_query_runs_and_the_seed_reaches_the_fault_injector(tmp_path: Path) -> None:
    """Every call times out under ``always_timeout``; the injected spans carry the chosen seed."""
    code, text = run(
        "--query",
        "Describe Microsoft.",
        "--offline-replay",
        "--no-memory",
        "--quiet",
        "--inject-faults",
        "always_timeout",
        "--seed",
        "7",
        "--output-dir",
        str(tmp_path),
    )
    assert code == 0, text
    for name in ("report.md", "trace.jsonl", "state.json", "run_summary.md"):
        assert (tmp_path / name).exists(), name
    spans = [Span.from_line(x) for x in (tmp_path / "trace.jsonl").read_text("utf-8").splitlines()]
    injected = [s for s in spans if s.kind is SpanKind.INJECTED_FAULT]
    assert injected
    assert {s.attrs["seed"] for s in injected} == {7}
    assert {s.attrs["profile"] for s in injected} == {"always_timeout"}
    assert "_Not completed:" in (tmp_path / "report.md").read_text("utf-8")
