"""Change cues in tool results: restatement, segment change, new entity (P26; PRD §57)."""

from __future__ import annotations

from ara.models.enums import ToolStatus
from graph.gap_signals import ChangeSignal, detect_signals, table_resolver
from tests.unit.gap_support import CFG, company, record, resolver

SIG = CFG.signals
APPLE = company("AAPL", "Apple Inc.")
KNOWN = {"apple": APPLE, "northwind systems": company("NWS", "Northwind Systems Inc")}


def kinds(signals: tuple[ChangeSignal, ...]) -> list[str]:
    return [s.kind for s in signals]


def test_ordinary_prose_raises_no_signal() -> None:
    assert detect_signals([record()], SIG, in_scope=frozenset(), resolve=resolver(KNOWN)) == ()


def test_a_structured_restated_flag_is_a_restatement_cue() -> None:
    call = record("financial_data_api", {"points": [{"metric": "revenue", "restated": True}]})
    (signal,) = detect_signals([call], SIG, in_scope=frozenset())
    assert (signal.kind, signal.cue, signal.call_id) == ("restatement", "restated=true", "call_1")


def test_restated_false_is_not_a_cue() -> None:
    call = record("financial_data_api", {"points": [{"restated": False}]})
    assert detect_signals([call], SIG, in_scope=frozenset()) == ()


def test_restatement_prose_is_a_cue_once_per_call() -> None:
    call = record(data={"text": "The company restated its results. Restatement of 2023."})
    signals = detect_signals([call], SIG, in_scope=frozenset())
    assert kinds(signals) == ["restatement"]


def test_segment_realignment_prose_is_a_segment_change_cue() -> None:
    call = record(data={"text": "In Q2 we Realigned our reportable segments to three."})
    (signal,) = detect_signals([call], SIG, in_scope=frozenset())
    assert signal.kind == "segment_change"
    assert signal.step_id == "s1"


def test_both_cues_in_one_result_are_both_reported() -> None:
    text = "We restated prior periods and made a change in reportable segments."
    signals = detect_signals([record(data={"text": text})], SIG, in_scope=frozenset())
    assert sorted(kinds(signals)) == ["restatement", "segment_change"]


def test_a_discovered_company_resolved_through_the_table_is_a_new_entity() -> None:
    text = "Contoso agreed to acquire Northwind Systems, Inc. for cash."
    call = record("news_sentiment", {"text": text})
    (signal,) = detect_signals([call], SIG, in_scope=frozenset({"CTSO"}), resolve=resolver(KNOWN))
    assert signal.kind == "new_entity"
    assert signal.entity is not None
    assert signal.entity.ticker == "NWS"
    assert signal.cue == "agreed to acquire"


def test_a_company_already_in_scope_is_not_new() -> None:
    call = record("news_sentiment", {"text": "It agreed to acquire Apple next year."})
    found = detect_signals([call], SIG, in_scope=frozenset({"AAPL"}), resolve=resolver(KNOWN))
    assert found == ()


def test_a_name_the_table_cannot_resolve_is_dropped_not_guessed() -> None:
    call = record("news_sentiment", {"text": "Contoso agreed to acquire Zzyzx Holdings."})
    assert detect_signals([call], SIG, in_scope=frozenset(), resolve=resolver(KNOWN)) == ()


def test_without_a_resolver_new_entity_discovery_is_off() -> None:
    call = record("news_sentiment", {"text": "They agreed to acquire Apple."})
    assert detect_signals([call], SIG, in_scope=frozenset()) == ()


def test_the_longest_resolvable_name_prefix_wins() -> None:
    call = record("web_search", {"text": "It completed its acquisition of Apple Watch Division"})
    (signal,) = detect_signals([call], SIG, in_scope=frozenset(), resolve=resolver(KNOWN))
    assert signal.entity is not None
    assert signal.entity.ticker == "AAPL"


def test_only_successful_results_of_scanned_tools_are_read() -> None:
    text = {"text": "We restated our results."}
    failed = record(status=ToolStatus.ERROR)
    other = record("calculation_engine", text, call_id="call_2")
    assert detect_signals([failed, other], SIG, in_scope=frozenset()) == ()


def test_scanning_is_bounded_by_max_scan_chars() -> None:
    small = SIG.model_copy(update={"max_scan_chars": 1000})
    text = "x" * 2000 + " we restated everything"
    assert detect_signals([record(data={"text": text})], small, in_scope=frozenset()) == ()


def test_a_signal_key_is_stable_and_distinguishes_entities() -> None:
    call = record(
        "news_sentiment", {"text": "agreed to acquire Apple; merger with Northwind Systems"}
    )
    signals = detect_signals([call], SIG, in_scope=frozenset(), resolve=resolver(KNOWN))
    keys = [s.key for s in signals]
    assert len(set(keys)) == len(keys) == 2
    assert keys == [
        s.key for s in detect_signals([call], SIG, in_scope=frozenset(), resolve=resolver(KNOWN))
    ]


class _Match:
    def __init__(self, resolution: str, registrant: object | None) -> None:
        self.resolution, self.registrant = resolution, registrant


class _Registrant:
    name, cik, primary_ticker = "Apple Inc.", "0000320193", "AAPL"


class _Table:
    def match_name(self, name: str) -> _Match:
        return {
            "apple": _Match("exact", _Registrant()),
            "app": _Match("prefix", _Registrant()),
        }.get(name.lower(), _Match("unresolved", None))


def test_the_table_resolver_accepts_only_exact_and_alias_matches() -> None:
    resolve = table_resolver(_Table())  # type: ignore[arg-type]
    ref = resolve("Apple")
    assert ref is not None
    assert ref.ticker == "AAPL"
    assert ref.cik == "0000320193"
    assert resolve("App") is None
    assert resolve("nothing") is None
