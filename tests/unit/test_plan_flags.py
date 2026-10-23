"""A long plan-flag detail is cut, not refused (P57; found by replaying Challenge 4 offline)."""

from __future__ import annotations

from agent.plan_models import MAX_FLAG_DETAIL, PlanFlag, PlanFlagCode


def test_a_short_detail_is_kept_as_written() -> None:
    flag = PlanFlag(code=PlanFlagCode.TOOL_EXCLUDED, detail="s1: removed web_search")
    assert flag.detail == "s1: removed web_search"


def test_a_detail_over_the_limit_is_cut_with_an_ellipsis_instead_of_stopping_the_run() -> None:
    flag = PlanFlag(code=PlanFlagCode.HINTS_APPLIED, detail="tool_a, " * 200)
    assert len(flag.detail) == MAX_FLAG_DETAIL
    assert flag.detail.endswith("…")
    assert flag.detail.startswith("tool_a, tool_a")
