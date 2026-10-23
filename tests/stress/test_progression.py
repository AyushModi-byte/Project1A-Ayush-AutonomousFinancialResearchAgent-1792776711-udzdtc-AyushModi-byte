"""Progression mode: tools unlock as challenges are completed, from the manifest alone (P50; B4.4).

The default run enables every tool so each challenge is satisfiable as written (ADR-012, ERROR_LOG
E7). ``--progression`` is the mode that demonstrates the source's unlock ladder, and the only
ladder the project can evidence is the three rules the Error Audit found in the manifest. The
expected unlock points are written out here from ERROR_LOG E7, so a changed manifest disagrees
with the table.
"""

from __future__ import annotations

from typing import Any

import pytest
from typer.testing import CliRunner

import scripts.cli as cli
from ara.errors import AraError, ToolNotFoundError
from ara.models.enums import ToolStatus
from graph.runtime import RunOptions
from graph.wiring_tools import new_registry
from tests.fixtures.tools import echo_class
from tests.unit.test_tool_executor_support import ARGS, Harness
from tools.base import RunMode
from tools.manifest import load_manifest
from tools.tool_registry import ToolRegistry

pytestmark = pytest.mark.stress

#: Tool -> challenges that must have completed before it unlocks (ERROR_LOG E7).
LADDER = {"earnings_transcript": 2, "peer_comparison": 4, "calculation_engine": 6}
TOOLS = tuple(load_manifest().tools)


def populated(registry: ToolRegistry) -> ToolRegistry:
    """Register a stand-in under every manifest name, so the manifest alone decides availability."""
    for name in TOOLS:
        registry.register(echo_class(name=name, cache_class=None)())
    return registry


def test_the_manifest_carries_exactly_the_audited_unlock_rules() -> None:
    rules = {
        name: entry.unlock_after.challenge
        for name, entry in load_manifest().tools.items()
        if entry.unlock_after is not None
    }
    assert rules == LADDER


def test_the_default_mode_enables_every_tool_before_any_challenge_completes() -> None:
    registry = populated(new_registry())
    assert registry.run_mode is RunMode.ALL_ENABLED
    assert set(registry.available_names()) == set(TOOLS)


@pytest.mark.parametrize("done", range(0, 9))
def test_progression_mode_unlocks_each_tool_exactly_when_its_challenge_is_done(done: int) -> None:
    registry = populated(new_registry(done))
    assert registry.run_mode is RunMode.PROGRESSION
    for name in TOOLS:
        wanted = done >= LADDER.get(name, 0)
        assert registry.available(name) is wanted, (name, done)
    assert set(registry.available_names()) == {n for n in TOOLS if done >= LADDER.get(n, 0)}


def test_completing_a_challenge_unlocks_tools_without_rebuilding_the_registry() -> None:
    registry = populated(new_registry(0))
    seen: list[tuple[str, ...]] = []
    for done in range(0, 9):
        registry.set_progress(done)  # a simulated challenge completion
        seen.append(tuple(sorted(set(TOOLS) - set(registry.available_names()))))
    locked_at = {done: set(names) for done, names in enumerate(seen)}
    assert locked_at[0] == set(LADDER)
    assert locked_at[2] == {"peer_comparison", "calculation_engine"}  # transcript unlocks at 2
    assert locked_at[4] == {"calculation_engine"}
    assert locked_at[6] == set()
    assert all(
        a >= b for a, b in zip(locked_at.values(), list(locked_at.values())[1:], strict=False)
    )


def test_a_locked_tool_is_refused_with_the_reason_and_unlocking_it_lets_the_call_through() -> None:
    registry = populated(new_registry(1))
    with pytest.raises(ToolNotFoundError, match="unlocks after challenge 2") as locked:
        registry.get("earnings_transcript")
    assert locked.value.context["reason"] == "locked"
    registry.set_progress(2)
    assert registry.get("earnings_transcript").name == "earnings_transcript"


async def test_the_executor_refuses_a_locked_tool_before_any_work_and_serves_it_once_unlocked() -> (
    None
):
    harness = Harness(
        echo_class(name="echo", unlock_after_challenge=3)(),
        with_cache=False,
        with_governor=False,
        run_mode=RunMode.PROGRESSION,
    )
    try:
        with pytest.raises(ToolNotFoundError, match="unlocks after challenge 3"):
            await harness.executor.execute("echo", ARGS)
        assert not harness.registry.available("echo")  # so a plan is never offered the tool
        harness.registry.set_progress(3)
        assert (await harness.executor.execute("echo", ARGS)).status is ToolStatus.OK
    finally:
        harness.close()


def test_run_options_default_to_all_tools_enabled() -> None:
    assert RunOptions().challenges_completed is None


def fake_run(seen: list[RunOptions]) -> Any:
    """A stand-in for ``run_research`` that records the options and stops the command there."""

    async def run(query: str, *, options: RunOptions, **_: object) -> object:
        seen.append(options)
        raise AraError("stop here: the options were captured")

    return run


@pytest.mark.parametrize(
    ("flags", "expected"),
    [([], None), (["--progression"], 0), (["--progression", "--completed", "3"], 3)],
)
def test_the_cli_flag_reaches_the_run_options(
    monkeypatch: pytest.MonkeyPatch, flags: list[str], expected: int | None
) -> None:
    seen: list[RunOptions] = []
    monkeypatch.setattr(cli, "run_research", fake_run(seen))
    CliRunner().invoke(
        cli.app,
        ["research", "Describe Microsoft.", "--offline-replay", "--non-interactive", *flags],
    )
    assert len(seen) == 1
    assert seen[0].challenges_completed == expected
