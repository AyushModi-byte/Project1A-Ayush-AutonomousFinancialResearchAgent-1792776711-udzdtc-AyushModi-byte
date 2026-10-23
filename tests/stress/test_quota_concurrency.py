"""Concurrent calls share one provider allowance without overshooting it (P50; stress).

The governor's ``check`` ran at admission but the attempt's ``consume`` ran only after the tool
returned. Five tasks that arrived together all saw the same remaining allowance and all went on, so
a provider with two requests left received five. The regression tests below hold the allowance
exactly, with the calls overlapping on the event loop.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from pydantic import BaseModel

from ara.models.enums import ToolStatus
from ara.models.evidence import ToolResult
from tests.fixtures.tools import echo_class
from tests.unit.test_tool_executor_support import Harness
from tools.manifest import ManifestEntry

pytestmark = pytest.mark.stress

LIMIT = 250  # fmp: requests_per_day in the harness's budgets
CALLERS = 5


def overlapping_class() -> Any:
    """An fmp tool that yields to the loop mid-call, so callers genuinely overlap."""
    base = echo_class(provider="fmp", cache_class="calculation")

    class Overlapping(base):  # type: ignore[valid-type, misc]
        async def run(self, args: BaseModel) -> ToolResult:
            for _ in range(5):
                await asyncio.sleep(0)
            result: ToolResult = await super().run(args)
            return result

    return Overlapping


async def burst(harness: Harness, count: int) -> list[ToolResult]:
    calls = [
        harness.executor.execute("echo", {"message": f"m{i}", "repeat": 1}) for i in range(count)
    ]
    return list(await asyncio.gather(*calls))


async def test_concurrent_callers_cannot_overspend_the_last_requests_of_an_allowance() -> None:
    tool = overlapping_class()()
    harness = Harness(tool, entries={"echo": ManifestEntry(cost_requests=1)})
    try:
        harness.store.add("fmp", "requests", "day", LIMIT - 2)
        results = await burst(harness, CALLERS)
        served = [r for r in results if r.status is ToolStatus.OK]
        refused = [r for r in results if r.status is not ToolStatus.OK]
        assert len(tool.calls) == 2
        assert len(served) == 2
        assert len(refused) == CALLERS - 2
        assert all("allowance" in (r.error or "") for r in refused)
        assert harness.store.used("fmp", "requests", "day") == LIMIT
    finally:
        harness.close()


async def test_an_allowance_with_room_for_everyone_is_spent_exactly_once_per_call() -> None:
    tool = overlapping_class()()
    harness = Harness(tool, entries={"echo": ManifestEntry(cost_requests=1)})
    try:
        results = await burst(harness, CALLERS)
        assert all(r.status is ToolStatus.OK for r in results)
        assert harness.store.used("fmp", "requests", "day") == CALLERS
    finally:
        harness.close()
