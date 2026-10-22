"""The fallback-chain walker (P34; PRD §52; Blueprint §9; ERR-002; metric AB-2)."""

from __future__ import annotations

from typing import Any

import pytest

from agent.error_handler import ErrorHandler
from agent.fallback_chains import ChainFallbackHook, ChainWalker
from ara.error_policy import ErrorKind
from ara.errors import BudgetExhaustedError
from ara.fallbacks import FallbacksConfig, load_fallbacks
from ara.ids import IdFactory
from ara.models.enums import SpanKind, ToolStatus
from ara.tracing import Tracer
from tests.unit.fallback_support import FDA, ScriptedRunner, failed, ok, registry
from tests.unit.query_support import FixedClock

CONFIG = load_fallbacks()


def walker(
    runner: ScriptedRunner, *, config: FallbacksConfig = CONFIG, tracer: Tracer | None = None
) -> ChainWalker:
    return ChainWalker(runner, registry(), config=config, tracer=tracer, clock=FixedClock())


def serves(*working: str) -> ScriptedRunner:
    """A runner whose call succeeds only when it asks for one of the ``working`` providers."""

    def respond(name: str, args: dict[str, Any]) -> Any:
        wanted = args.get("providers") or args.get("sources") or []
        if any(p in working for p in wanted):
            return ok(name)
        return failed(name, "outage", tries=2)

    return ScriptedRunner(respond)


# ---------------------------------------------------------------------------- pass-through
async def test_a_call_that_succeeds_is_returned_untouched() -> None:
    runner = ScriptedRunner(lambda name, args: ok(name))
    w = walker(runner)
    result = await w.execute("financial_data_api", FDA)
    assert result.status is ToolStatus.OK
    assert result.served_by is None
    assert len(runner.calls) == 1
    assert w.events == ()


async def test_a_tool_without_a_variant_step_is_returned_as_it_failed() -> None:
    runner = ScriptedRunner(lambda name, args: failed(name))
    result = await walker(runner).execute("calculation_engine", {})
    assert result.status is ToolStatus.ERROR
    assert len(runner.calls) == 1


async def test_a_stale_failure_with_no_data_walks_the_chain_because_there_is_nothing_to_flag() -> (
    None
):
    """ "Use it, flagged" needs a payload; an injected or real stale failure returns none (P49)."""

    def respond(name: str, args: dict[str, Any]) -> Any:
        wanted = args.get("providers") or []
        return ok(name) if "sec_xbrl" in wanted else failed(name, "stale")

    runner = ScriptedRunner(respond)
    result = await walker(runner).execute("financial_data_api", FDA)
    assert result.status is not ToolStatus.ERROR
    assert result.served_by == "financial_data_api:sec_xbrl"
    assert len(runner.calls) == 2


# ---------------------------------------------------------------------------- a served fallback
async def test_the_first_step_that_answers_serves_the_call_and_says_so() -> None:
    runner = serves("sec_xbrl")
    result = await walker(runner).execute("financial_data_api", FDA)
    assert list(runner.providers) == [["fmp"], ["sec_xbrl"]]
    assert result.tool == "financial_data_api"
    assert result.status is ToolStatus.FALLBACK
    assert result.served_by == "financial_data_api:sec_xbrl"
    assert result.data == {"rows": 3}
    assert "sec_xbrl" in (result.disclosure or "")
    assert "outage" in (result.disclosure or "")
    assert result.material is False


async def test_the_penalty_is_the_larger_of_the_step_and_the_failure_never_their_sum() -> None:
    # sec_xbrl costs 0.05 and an outage 0.10: the call pays 0.10 once.
    result = await walker(serves("sec_xbrl")).execute("financial_data_api", FDA)
    assert result.confidence_penalty == pytest.approx(0.10)
    # yahoo costs 0.10 and is material; the outage also 0.10.
    yahoo = await walker(serves("yahoo")).execute("financial_data_api", FDA)
    assert yahoo.confidence_penalty == pytest.approx(0.10)
    assert yahoo.material is True
    # a step dearer than the failure wins: the SEC release for a transcript costs 0.30.
    args = {"ticker": "MSFT", "quarter": "Q4", "year": 2026, "sources": ["fmp"]}
    out = await walker(serves("sec_filings")).execute("earnings_transcript", args)
    assert out.confidence_penalty == pytest.approx(0.30)
    assert out.material is True


async def test_the_failure_that_caused_the_fallback_stays_on_the_attempt_trail() -> None:
    result = await walker(serves("sec_xbrl")).execute("financial_data_api", FDA)
    assert [a.tool for a in result.attempts] == ["financial_data_api"] * 3
    assert [a.attempt for a in result.attempts] == [1, 2, 3]
    assert [a.outcome.value for a in result.attempts] == ["server_error", "server_error", "success"]


@pytest.mark.parametrize(
    ("working", "expected"),
    [
        ("sec_xbrl", [["fmp"], ["sec_xbrl"]]),
        ("yahoo", [["fmp"], ["sec_xbrl"], ["yahoo"]]),
        ("alphavantage", [["fmp"], ["sec_xbrl"], ["yahoo"], ["alphavantage"]]),
    ],
)
async def test_steps_are_tried_in_the_configured_order_and_the_walk_stops_at_the_first_answer(
    working: str, expected: list[list[str]]
) -> None:
    runner = serves(working)
    result = await walker(runner).execute("financial_data_api", FDA)
    assert runner.providers == expected
    assert result.served_by == f"financial_data_api:{working}"


async def test_a_served_fallback_validates_as_the_primary_tools_own_output() -> None:
    result = await walker(serves("sec_xbrl")).execute("financial_data_api", FDA)
    # `data` is the variant's own output (same tool, same model), carried under the primary's name.
    assert result.tool == "financial_data_api"
    assert result.provenance[0].tool == "financial_data_api"


async def test_a_substitute_served_from_cache_is_disclosed_as_such() -> None:
    def respond(name: str, args: dict[str, Any]) -> Any:
        return ok(name, cache_hit=True) if args.get("providers") == ["sec_xbrl"] else failed(name)

    result = await walker(ScriptedRunner(respond)).execute("financial_data_api", FDA)
    assert result.status is ToolStatus.FALLBACK
    assert result.cache_hit is False
    assert "from cache" in (result.disclosure or "")


# ---------------------------------------------------------------------------- redundant steps
async def test_a_step_that_would_repeat_the_call_is_skipped_not_attempted() -> None:
    runner = ScriptedRunner(lambda name, args: failed(name, "outage"))
    w = walker(runner)
    result = await w.execute("web_search", {"query": "msft earnings"})  # all providers by default
    assert len(runner.calls) == 1
    assert result.status is ToolStatus.ERROR
    (event,) = w.events
    assert event.outcome == "skipped"
    assert "already tried" in event.reason


async def test_a_restricted_web_search_tries_the_providers_it_did_not_name() -> None:
    runner = ScriptedRunner(
        lambda name, args: ok(name) if len(args["providers"]) == 2 else failed(name, "outage")
    )
    result = await walker(runner).execute("web_search", {"query": "msft", "providers": ["tavily"]})
    assert runner.calls[1][1]["providers"] == ["duckduckgo", "gdelt"]
    assert result.served_by == "web_search:other_providers"


async def test_a_transcript_call_naming_every_source_has_nothing_left_to_try() -> None:
    runner = ScriptedRunner(lambda name, args: failed(name, "outage"))
    args = {"ticker": "MSFT", "quarter": "Q4", "year": 2026}
    result = await walker(runner).execute("earnings_transcript", args)
    assert len(runner.calls) == 1
    assert result.status is ToolStatus.ERROR


async def test_a_step_that_requires_an_argument_the_call_lacks_does_not_apply() -> None:
    runner = ScriptedRunner(lambda name, args: failed(name, "outage"))
    w = walker(runner)
    await w.execute("sec_filing_search", {"ticker": "MSFT", "filing_type": "10-K"})
    assert len(runner.calls) == 1
    assert "no concepts" in w.events[0].reason


async def test_the_xbrl_step_keeps_the_concepts_and_drops_the_document() -> None:
    def respond(name: str, args: dict[str, Any]) -> Any:
        return failed(name, "timeout") if args["section"] else ok(name)

    args = {
        "ticker": "MSFT",
        "filing_type": "10-K",
        "section": "mdna",
        "concepts": ["Revenues"],
        "chunk_offset": 2,
    }
    runner = ScriptedRunner(respond)
    result = await walker(runner).execute("sec_filing_search", args)
    sent = runner.calls[1][1]
    assert sent["section"] is None
    assert sent["concepts"] == ["Revenues"]
    assert sent["chunk_offset"] == 0
    assert result.served_by == "sec_filing_search:xbrl_facts"
    assert result.material is True


# ---------------------------------------------------------------------------- exhaustion
async def test_when_every_step_fails_the_original_failure_is_returned_with_what_was_tried() -> None:
    runner = ScriptedRunner(lambda name, args: failed(name, "outage", message="upstream 503"))
    w = walker(runner)
    result = await w.execute("financial_data_api", FDA)
    assert result.status is ToolStatus.ERROR
    assert result.data == {}
    assert result.served_by is None
    assert "fallback chain exhausted" in (result.error or "")
    for step in ("sec_xbrl", "yahoo", "alphavantage"):
        assert step in (result.error or "")
    assert len(runner.calls) == 4
    assert (result.disclosure or "").startswith("financial_data_api failed")
    assert [e.outcome for e in w.events] == ["failed", "failed", "failed"]


async def test_exhaustion_adds_nothing_when_no_step_was_attempted() -> None:
    runner = ScriptedRunner(lambda name, args: failed(name, "outage"))
    result = await walker(runner).execute("web_search", {"query": "msft earnings"})
    assert result.error == "503"
    assert result.disclosure is None


async def test_a_long_trail_keeps_its_most_recent_attempts_numbered_from_one() -> None:
    runner = ScriptedRunner(
        lambda name, args: failed(name, "outage", tries=6, message=str(args["providers"]))
    )
    result = await walker(runner).execute("financial_data_api", FDA)
    assert len(result.attempts) == 20
    assert [a.attempt for a in result.attempts] == list(range(1, 21))
    messages = [a.message for a in result.attempts]
    assert messages.count("['alphavantage']") == 6  # the newest are whole
    assert messages.count("['fmp']") == 2  # the oldest were dropped


async def test_a_variant_identical_to_the_call_is_skipped() -> None:
    # The call already has the XBRL-only shape: the step would repeat it.
    args = {"ticker": "MSFT", "filing_type": "10-K", "concepts": ["Revenues"]}
    runner = ScriptedRunner(lambda name, a: failed(name, "outage"))
    w = walker(runner)
    await w.execute("sec_filing_search", args)
    assert len(runner.calls) == 1
    assert w.events[0].outcome == "skipped"
    assert "identical" in w.events[0].reason


async def test_a_value_an_earlier_step_used_is_not_tried_again_by_a_later_one() -> None:
    config = FallbacksConfig.model_validate(
        {
            "version": 2,
            "chains": {"x": {"s": {"penalty": 0.0, "note": "n"}}},
            "tool_chains": {
                "financial_data_api": {
                    "steps": [
                        {
                            "id": "first",
                            "kind": "variant",
                            "minus_tried": ["providers"],
                            "override": {"providers": ["yahoo"]},
                            "penalty": 0.1,
                            "note": "n",
                        },
                        {
                            "id": "second",
                            "kind": "variant",
                            "minus_tried": ["providers"],
                            "override": {"providers": ["yahoo", "sec_xbrl"]},
                            "penalty": 0.1,
                            "note": "n",
                        },
                    ]
                }
            },
        }
    )
    runner = ScriptedRunner(lambda name, args: failed(name, "outage"))
    await walker(runner, config=config).execute("financial_data_api", FDA)
    assert runner.providers == [["fmp"], ["yahoo"], ["sec_xbrl"]]


# ---------------------------------------------------------------------------- when not to walk
async def test_a_failure_whose_recovery_is_a_run_stop_never_walks() -> None:
    runner = ScriptedRunner(lambda name, args: failed(name, "budget_exhausted"))
    result = await walker(runner).execute("financial_data_api", FDA)
    assert len(runner.calls) == 1
    assert result.status is ToolStatus.ERROR


async def test_a_missing_entity_is_tried_once_elsewhere_then_the_walk_stops() -> None:
    runner = ScriptedRunner(lambda name, args: failed(name, "missing", message="no such ticker"))
    await walker(runner).execute("financial_data_api", FDA)
    assert runner.providers == [["fmp"], ["sec_xbrl"]]


async def test_a_malformed_call_has_nothing_to_vary() -> None:
    runner = ScriptedRunner(lambda name, args: failed(name, "outage"))
    bad = {"ticker": "MSFT", "statement_type": "nonsense", "period": "annual", "years": 3}
    result = await walker(runner).execute("financial_data_api", bad)
    assert len(runner.calls) == 1
    assert result.status is ToolStatus.ERROR


async def test_the_run_budget_ending_mid_walk_stops_it_and_returns_the_failure() -> None:
    def respond(name: str, args: dict[str, Any]) -> Any:
        if args["providers"] == ["fmp"]:
            return failed(name, "outage")
        return BudgetExhaustedError("the run's logical-call budget is spent")

    w = walker(ScriptedRunner(respond))
    result = await w.execute("financial_data_api", FDA)
    assert result.status is ToolStatus.ERROR
    assert [e.outcome for e in w.events] == ["stopped"]


async def test_an_ara_error_raised_by_a_variant_is_one_more_failed_step() -> None:
    from ara.errors import ToolUnavailableError

    def respond(name: str, args: dict[str, Any]) -> Any:
        if args["providers"] == ["yahoo"]:
            return ok(name)
        if args["providers"] == ["sec_xbrl"]:
            return ToolUnavailableError("sec down", tool=name, status_code=503)
        return failed(name, "outage")

    result = await walker(ScriptedRunner(respond)).execute("financial_data_api", FDA)
    assert result.served_by == "financial_data_api:yahoo"


# ---------------------------------------------------------------------------- the re-fetch
async def test_a_malformed_response_is_asked_for_once_more_and_the_second_is_used() -> None:
    answers = iter([failed("financial_data_api", "malformed"), ok("financial_data_api")])
    runner = ScriptedRunner(lambda name, args: next(answers))
    w = walker(runner)
    result = await w.execute("financial_data_api", FDA)
    assert len(runner.calls) == 2
    assert result.status is ToolStatus.OK
    assert result.served_by is None
    assert result.confidence_penalty == 0.0
    assert "asked once more" in (result.disclosure or "")
    assert [a.outcome.value for a in result.attempts] == ["malformed", "success"]
    assert [(e.step, e.outcome) for e in w.events] == [("refetch", "served")]


async def test_a_failed_refetch_goes_on_to_the_chain_and_keeps_both_failures() -> None:
    def respond(name: str, args: dict[str, Any]) -> Any:
        return ok(name) if args["providers"] == ["sec_xbrl"] else failed(name, "malformed")

    runner = ScriptedRunner(respond)
    w = walker(runner)
    result = await w.execute("financial_data_api", FDA)
    assert runner.providers == [["fmp"], ["fmp"], ["sec_xbrl"]]  # one re-fetch, never two
    assert result.served_by == "financial_data_api:sec_xbrl"
    assert result.confidence_penalty >= 0.15  # the malformed kind's cost, once
    assert [a.outcome.value for a in result.attempts] == ["malformed", "malformed", "success"]
    assert [(e.step, e.outcome) for e in w.events] == [
        ("refetch", "failed"),
        ("sec_xbrl", "served"),
    ]


async def test_a_tool_with_no_variant_still_gets_its_one_refetch() -> None:
    answers = iter([failed("calculation_engine", "malformed"), ok("calculation_engine")])
    runner = ScriptedRunner(lambda name, args: next(answers))
    result = await walker(runner).execute("calculation_engine", {})
    assert result.status is ToolStatus.OK
    assert len(runner.calls) == 2


async def test_a_refetch_the_run_budget_cannot_afford_leaves_the_failure() -> None:
    answers: list[Any] = [failed("financial_data_api", "malformed"), BudgetExhaustedError("spent")]
    runner = ScriptedRunner(lambda name, args: answers.pop(0))
    result = await walker(runner).execute("financial_data_api", FDA)
    assert result.status is ToolStatus.ERROR


# ---------------------------------------------------------------------------- open circuit
async def test_an_open_circuit_is_not_walked_because_the_variants_share_it() -> None:
    runner = ScriptedRunner(lambda name, args: failed(name, "circuit_open"))
    w = walker(runner)
    result = await w.execute("financial_data_api", FDA)
    assert len(runner.calls) == 1
    assert result.status is ToolStatus.ERROR
    assert [(e.step, e.outcome) for e in w.events] == [("(chain)", "skipped")]


# ---------------------------------------------------------------------------- logging and traces
async def test_every_link_considered_is_logged_and_traced() -> None:
    tracer = Tracer(trace_id="tr_fb", clock=FixedClock())
    runner = serves("yahoo")
    w = walker(runner, tracer=tracer)
    await w.execute("financial_data_api", FDA)
    spans = [s for s in tracer.spans if s.kind is SpanKind.FALLBACK]
    assert [(s.attrs["step"], s.attrs["outcome"]) for s in spans] == [
        ("sec_xbrl", "failed"),
        ("yahoo", "served"),
    ]
    assert spans[1].attrs["penalty"] == pytest.approx(0.10)


# ---------------------------------------------------------------------------- AB-2 accounting
def _handler() -> ErrorHandler:
    return ErrorHandler(IdFactory(), FixedClock())


async def test_a_served_fallback_leaves_a_recovered_error_naming_the_step() -> None:
    result = await walker(serves("sec_xbrl")).execute("financial_data_api", FDA)
    (record,) = _handler().recovered_in_call("financial_data_api", result)
    assert record.recovered
    assert record.recovery_method == "fallback:financial_data_api:sec_xbrl"
    assert record.error_kind == "outage"
    assert record.attempts == 2
    assert record.disclosed


async def test_a_retry_that_worked_is_recorded_as_recovered_by_retry() -> None:
    result = ok("web_search").model_copy(
        update={
            "attempts": (
                *failed("web_search", "timeout", tries=2).attempts,
                *ok("web_search").attempts,
            )
        }
    )
    (record,) = _handler().recovered_in_call("web_search", result)
    assert record.recovery_method == "retry:web_search"
    assert record.error_kind == "timeout"
    assert record.disclosed is False  # a timeout is disclosed only if a fallback served


async def test_a_clean_success_and_a_failure_record_no_recovered_error() -> None:
    h = _handler()
    assert h.recovered_in_call("web_search", ok("web_search")) == ()
    assert h.recovered_in_call("web_search", failed("web_search")) == ()


# ---------------------------------------------------------------------------- the hook
def test_the_chain_hook_knows_which_tools_have_a_variant_to_try() -> None:
    hook = ChainFallbackHook(CONFIG)
    assert hook.has_fallback("financial_data_api", ErrorKind.OUTAGE)
    assert not hook.has_fallback("calculation_engine", ErrorKind.OUTAGE)
    assert not hook.has_fallback("not_a_tool", ErrorKind.OUTAGE)
