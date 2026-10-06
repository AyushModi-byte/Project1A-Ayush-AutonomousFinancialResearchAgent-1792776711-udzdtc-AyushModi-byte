"""FMP's peer endpoints, SEC validation, model suggestions and the selection driver (P13).

FMP bodies are **synthetic**, shaped like the recordings in ``tests/fixtures/peer_comparison``; SEC
and the model are scripted doubles returning the real result types. What the real services answered
is replayed in ``tests/component/test_peer_comparison_component.py``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from ara.config import Settings
from ara.errors import (
    ConfigError,
    DataQualityError,
    EntityNotFoundError,
    LLMUnavailableError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolUnavailableError,
)
from tests.fixtures.tools import FakeClock
from tools.peer_candidates import (
    LlmPeerProposer,
    PeerProposal,
    build_evidence,
    validate_proposals,
)
from tools.peer_choose import Chosen, choose_peers
from tools.peer_config import load_peer_policy
from tools.peer_fmp import FmpPeerAdapter, MarketCaps
from tools.peer_models import SubjectInfo
from tools.profile_fmp import BASE_URL, TOOL_NAME
from tools.profile_models import Origin, SicInfo, Sourced
from tools.provider_http import ProviderGuard, ProviderHttp
from tools.sec_index import CompanyRef, Submissions

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)
POLICY = load_peer_policy()


# ======================================================================================= FMP
def adapter(key: bool = True) -> FmpPeerAdapter:
    http = ProviderHttp(
        "fmp", ProviderGuard("fmp"), httpx.AsyncClient(), tool=TOOL_NAME, headers={}
    )
    settings = Settings(
        sec_contact_email="t@example.com", fmp_api_key=SecretStr("k") if key else None
    )
    return FmpPeerAdapter(http, settings, clock=FakeClock(NOW))


PEERS = [
    {"symbol": "AAPL", "companyName": "Apple Inc.", "price": 1.0, "mktCap": 4.8e12},
    {"symbol": "MSFT", "companyName": "Microsoft", "mktCap": 3.9e12},  # the subject itself
    {"symbol": "dosn", "companyName": None, "mktCap": "n/a"},
    {"symbol": "", "companyName": "No Symbol"},
    "garbage",
]


@respx.mock
async def test_the_peer_list_drops_the_subject_blank_rows_and_bad_numbers() -> None:
    respx.get(f"{BASE_URL}/stock-peers").mock(return_value=httpx.Response(200, json=PEERS))
    rows, when, url = await adapter().peers("MSFT")
    assert [(r.ticker, r.name, r.market_cap) for r in rows] == [
        ("AAPL", "Apple Inc.", 4.8e12),
        ("DOSN", None, None),
    ]
    assert when == NOW
    assert url == f"{BASE_URL}/stock-peers?symbol=MSFT"


@respx.mock
async def test_an_empty_peer_list_is_an_empty_result_not_an_error() -> None:
    respx.get(f"{BASE_URL}/stock-peers").mock(return_value=httpx.Response(200, json=[]))
    assert (await adapter().peers("MSFT"))[0] == []


@respx.mock
async def test_a_non_list_peer_payload_is_a_schema_error() -> None:
    respx.get(f"{BASE_URL}/stock-peers").mock(return_value=httpx.Response(200, json={"Error": "x"}))
    with pytest.raises(SchemaValidationError, match="stock-peers"):
        await adapter().peers("MSFT")


@respx.mock
async def test_batch_market_caps_are_dated_and_unknown_symbols_are_simply_absent() -> None:
    body = [
        {"symbol": "GOOGL", "date": "2026-10-06", "marketCap": 4.2e12},
        {"symbol": "aapl", "date": "not a date", "marketCap": 4.8e12},
        {"symbol": "BAD", "date": "2026-10-06", "marketCap": 0},
        "junk",
    ]
    route = respx.get(f"{BASE_URL}/market-capitalization-batch").mock(
        return_value=httpx.Response(200, json=body)
    )
    caps = await adapter().market_caps(["googl", "AAPL", "ORCL", "GOOGL"])
    assert caps.caps == {"GOOGL": (4.2e12, date(2026, 10, 6)), "AAPL": (4.8e12, None)}
    assert (
        route.calls[0].request.url.params["symbols"] == "GOOGL,AAPL,ORCL"
    )  # upper-cased, de-duplicated
    assert caps.url == f"{BASE_URL}/market-capitalization-batch?symbols=GOOGL,AAPL,ORCL"


@respx.mock
async def test_at_most_forty_symbols_are_asked_about_in_one_request() -> None:
    route = respx.get(f"{BASE_URL}/market-capitalization-batch").mock(
        return_value=httpx.Response(200, json=[])
    )
    await adapter().market_caps([f"T{i}" for i in range(60)])
    assert len(route.calls[0].request.url.params["symbols"].split(",")) == 40


@respx.mock
async def test_a_plan_that_excludes_the_batch_request_is_an_entity_not_found() -> None:
    body = "Premium Query Parameter: 'symbols' is not available under your current subscription"
    respx.get(f"{BASE_URL}/market-capitalization-batch").mock(
        return_value=httpx.Response(402, text=body)
    )
    with pytest.raises(EntityNotFoundError):
        await adapter().market_caps(["ORCL"])


@respx.mock
async def test_the_daily_limit_is_quota_exhausted() -> None:
    respx.get(f"{BASE_URL}/stock-peers").mock(return_value=httpx.Response(429))
    with pytest.raises(QuotaExhaustedError):
        await adapter().peers("MSFT")


@respx.mock
async def test_a_non_list_batch_payload_is_a_schema_error() -> None:
    respx.get(f"{BASE_URL}/market-capitalization-batch").mock(
        return_value=httpx.Response(200, json={"x": 1})
    )
    with pytest.raises(SchemaValidationError, match="market-capitalization-batch"):
        await adapter().market_caps(["A"])


async def test_a_missing_key_is_a_configuration_error_before_any_request() -> None:
    with pytest.raises(ConfigError, match="FMP_API_KEY"):
        await adapter(key=False).peers("MSFT")


# ===================================================================================== SEC
class FakeSec:
    """SEC's registry and submissions, scripted per ticker."""

    def __init__(
        self, companies: dict[str, tuple[str, str | None]], broken: set[str] | None = None
    ) -> None:
        self.companies = companies  # ticker -> (name, sic)
        self.broken = broken or set()
        self.resolved: list[str] = []

    async def resolve_ticker(self, ticker: str) -> CompanyRef:
        self.resolved.append(ticker)
        if ticker not in self.companies:
            raise EntityNotFoundError("none", tool="sec_filing_search")
        return CompanyRef(
            ticker=ticker, cik=f"{abs(hash(ticker)) % 10**9:010d}", name=self.companies[ticker][0]
        )

    async def submissions(self, cik: str) -> Submissions:
        ticker = next(t for t in self.companies if f"{abs(hash(t)) % 10**9:010d}" == cik)
        if ticker in self.broken:
            raise ToolUnavailableError("503", tool="sec_filing_search")
        name, sic = self.companies[ticker]
        return Submissions(
            cik=cik, name=name, sic=sic, sic_description="desc", fiscal_year_end="1231"
        )


def caps(**values: float) -> MarketCaps:
    return MarketCaps(
        retrieved_at=NOW,
        url="https://fmp.example/caps",
        caps={k: (v, date(2026, 10, 6)) for k, v in values.items()},
    )


async def test_evidence_carries_sec_identity_sic_fiscal_year_end_and_a_dated_market_cap() -> None:
    sec = FakeSec({"ORCL": ("ORACLE CORP", "7372")})
    [e] = await build_evidence(
        {"ORCL": ("fmp_peers",)}, sec, caps(ORCL=4.2e11), subject="MSFT", now=NOW
    )
    assert (e.name, e.fiscal_year_end, e.rejection) == ("ORACLE CORP", "1231", None)
    assert e.sic is not None
    assert e.sic.value.code == "7372"
    assert e.sic.origin.source == "sec_submissions"
    assert e.market_cap is not None
    assert e.market_cap.value == 4.2e11
    assert e.market_cap.origin.as_of == date(2026, 10, 6)


async def test_the_subject_is_never_its_own_peer() -> None:
    sec = FakeSec({"MSFT": ("MICROSOFT CORP", "7372"), "ORCL": ("ORACLE CORP", "7372")})
    found = await build_evidence(
        {"MSFT": ("fmp_peers",), "ORCL": ("fmp_peers",)}, sec, None, subject="MSFT", now=NOW
    )
    assert [e.ticker for e in found] == ["ORCL"]


async def test_a_ticker_sec_does_not_list_is_rejected_with_the_reason() -> None:
    [e] = await build_evidence({"PRIV": ("user",)}, FakeSec({}), None, subject="MSFT", now=NOW)
    assert e.rejection == "not in SEC's registry: private, mistyped, or too new"
    assert e.sic is None


async def test_a_candidate_whose_submissions_cannot_be_read_is_rejected_naming_the_error() -> None:
    sec = FakeSec({"ORCL": ("ORACLE CORP", "7372")}, broken={"ORCL"})
    [e] = await build_evidence({"ORCL": ("fmp_peers",)}, sec, None, subject="MSFT", now=NOW)
    assert e.rejection == "SEC's filing record could not be read (ToolUnavailableError)"
    assert e.name == "ORACLE CORP"


@pytest.mark.parametrize("sic", [None, "", "73", "abcd"])
async def test_a_sic_that_is_not_four_digits_is_no_sic(sic: str | None) -> None:
    [e] = await build_evidence(
        {"X": ("llm",)}, FakeSec({"X": ("X CORP", sic)}), None, subject="M", now=NOW
    )
    assert e.sic is None


async def test_a_cap_fmp_did_not_date_is_dated_by_retrieval_and_labelled() -> None:
    undated = MarketCaps(retrieved_at=NOW, url="u", caps={"ORCL": (4.2e11, None)})
    [e] = await build_evidence(
        {"ORCL": ("fmp_peers",)},
        FakeSec({"ORCL": ("ORACLE CORP", "7372")}),
        undated,
        subject="MSFT",
        now=NOW,
    )
    assert e.market_cap is not None
    assert e.market_cap.origin.as_of == NOW.date()
    assert e.market_cap.origin.note == "FMP stated no date; dated by retrieval"


async def test_no_market_cap_for_a_candidate_is_no_market_cap_evidence() -> None:
    [e] = await build_evidence(
        {"ORCL": ("fmp_peers",)},
        FakeSec({"ORCL": ("ORACLE CORP", "7372")}),
        caps(OTHER=1.0),
        subject="MSFT",
        now=NOW,
    )
    assert e.market_cap is None


# ============================================================================ model suggestions
def proposals(*items: tuple[str, str]) -> list[PeerProposal]:
    return [PeerProposal(t, n, "because") for t, n in items]


async def test_a_suggestion_sec_confirms_by_ticker_and_name_is_accepted() -> None:
    sec = FakeSec({"ORCL": ("ORACLE CORP", "7372"), "CRM": ("Salesforce, Inc.", "7372")})
    accepted, report = await validate_proposals(
        proposals(("ORCL", "Oracle"), ("CRM", "Salesforce")), sec, exclude=frozenset({"MSFT"})
    )
    assert accepted == ["ORCL", "CRM"]
    assert report.accepted == ("ORCL", "CRM")
    assert report.rejected == {}
    assert report.asked
    assert report.proposed == ("ORCL", "CRM")


async def test_an_invented_ticker_is_rejected() -> None:
    _, report = await validate_proposals(
        proposals(("ZZZZ", "Zed Corp")), FakeSec({}), exclude=frozenset()
    )
    assert report.rejected == {
        "ZZZZ": "not in SEC's registry (a mistyped, private or delisted ticker)"
    }


async def test_a_real_ticker_under_the_wrong_company_name_is_rejected() -> None:
    sec = FakeSec({"GOOGL": ("Alphabet Inc.", "7370")})
    accepted, report = await validate_proposals(
        proposals(("GOOGL", "Google")), sec, exclude=frozenset()
    )
    assert accepted == []
    assert (
        report.rejected["GOOGL"]
        == "SEC lists GOOGL as 'Alphabet Inc.', not 'Google': wrong company"
    )


async def test_a_name_that_is_part_of_the_sec_name_is_accepted() -> None:
    sec = FakeSec({"META": ("Meta Platforms, Inc.", "7370")})
    accepted, _ = await validate_proposals(proposals(("META", "Meta")), sec, exclude=frozenset())
    assert accepted == ["META"]


async def test_the_subject_and_repeats_are_dropped() -> None:
    sec = FakeSec({"MSFT": ("MICROSOFT CORP", "7372"), "ORCL": ("ORACLE CORP", "7372")})
    accepted, report = await validate_proposals(
        proposals(("MSFT", "Microsoft"), ("ORCL", "Oracle"), ("ORCL", "Oracle")),
        sec,
        exclude=frozenset({"MSFT"}),
    )
    assert accepted == ["ORCL"]
    assert set(report.rejected) == {"MSFT", "ORCL"}
    assert report.rejected["MSFT"] == "the subject itself or already proposed"


class Router:
    def __init__(self, peers: list[dict[str, str]] | Exception) -> None:
        self.peers, self.calls = peers, []  # type: ignore[var-annotated]

    async def generate_model(self, task: str, prompt: str, schema: Any, **kwargs: Any) -> Any:
        self.calls.append((task, prompt, schema, kwargs))
        if isinstance(self.peers, Exception):
            raise self.peers
        return type("R", (), {"value": schema.model_validate({"peers": self.peers})})()


async def test_the_proposer_asks_the_reason_task_with_a_flat_schema_and_cleans_the_answer() -> None:
    router = Router(
        [
            {"ticker": " orcl ", "name": " Oracle ", "reason": "x" * 500},
            {"ticker": "", "name": "Blank", "reason": "no ticker"},
            {"ticker": "CRM", "name": "Salesforce", "reason": "crm"},
        ]
    )
    out = await LlmPeerProposer(router).propose("MSFT", "Microsoft", "Software", 8)
    task, prompt, schema, kwargs = router.calls[0]
    assert task == "reason"
    assert "Microsoft (MSFT) in the Software industry" in prompt
    assert "up to 8" in prompt
    assert "ignore" not in kwargs.get("system", "").lower()
    assert kwargs["max_output_tokens"] == 600
    assert [(p.ticker, p.name, len(p.reason)) for p in out] == [
        ("ORCL", "Oracle", 200),
        ("CRM", "Salesforce", 3),
    ]
    text = str(schema.model_json_schema())
    assert "maxLength" not in text
    assert "maxItems" not in text


async def test_the_proposer_caps_the_suggestions_it_returns() -> None:
    router = Router([{"ticker": f"T{i}", "name": "n", "reason": "r"} for i in range(12)])
    assert len(await LlmPeerProposer(router).propose("MSFT", "Microsoft", None, 5)) == 5


# =================================================================================== the driver
SUBJECT = SubjectInfo(
    ticker="MSFT",
    name="MICROSOFT CORP",
    cik="0000789019",
    sic=SicInfo(code="7372"),
    market_cap=Sourced[float](
        value=3.9e12,
        origin=Origin(source="fmp", as_of=date(2026, 10, 6), url="u", retrieved_at=NOW),
    ),
    industry="Software - Infrastructure",
)


class FakeFmp:
    def __init__(
        self,
        peers: list[tuple[str, float | None]] | Exception,
        cap_values: dict[str, float] | Exception | None = None,
    ) -> None:
        self._peers, self._caps = peers, cap_values
        self.cap_calls: list[list[str]] = []

    async def peers(self, symbol: str) -> tuple[list[Any], datetime, str]:
        if isinstance(self._peers, Exception):
            raise self._peers
        rows = [
            type("Row", (), {"ticker": t, "name": None, "market_cap": c})() for t, c in self._peers
        ]
        return rows, NOW, "https://fmp.example/stock-peers"

    async def market_caps(self, symbols: Sequence[str]) -> MarketCaps:
        self.cap_calls.append(list(symbols))
        if isinstance(self._caps, Exception):
            raise self._caps
        return caps(**(self._caps or {}))


class Proposer:
    def __init__(self, items: list[PeerProposal] | Exception) -> None:
        self.items, self.calls = items, 0

    async def propose(
        self, ticker: str, name: str, industry: str | None, limit: int
    ) -> list[PeerProposal]:
        self.calls += 1
        if isinstance(self.items, Exception):
            raise self.items
        return self.items


SEC: dict[str, tuple[str, str | None]] = {
    "ORCL": ("ORACLE CORP", "7372"),
    "CRM": ("Salesforce, Inc.", "7372"),
    "ADBE": ("Adobe Inc.", "7372"),
    "AAPL": ("Apple Inc.", "3571"),
    "GOOGL": ("Alphabet Inc.", "7370"),
    "PLTR": ("Palantir", "7372"),
}


async def run(
    fmp: Any,
    *,
    user: list[str] | None = None,
    proposer: Any = None,
    n: int = 3,
    sec: FakeSec | None = None,
) -> Chosen:
    return await choose_peers(
        SUBJECT,
        num_peers=n,
        user_peers=user,
        fmp=fmp,
        sec=sec or FakeSec(SEC),
        proposer=proposer,
        policy=POLICY,
        now=NOW,
    )


async def test_fmps_candidates_are_scored_and_the_selection_records_how() -> None:
    fmp = FakeFmp(
        [("ORCL", 4.2e11), ("AAPL", 4.8e12), ("GOOGL", 4.2e12), ("CRM", 2.0e11)],
        {"ORCL": 4.2e11, "AAPL": 4.8e12},
    )
    chosen = await run(fmp, n=2)
    s = chosen.selection
    assert s.method == "sic_market_cap"
    assert s.llm.asked is False
    assert not chosen.used_llm
    assert len(s.selected) == 2
    assert "AAPL" not in s.selected
    assert {c.ticker for c in s.candidates} == {"ORCL", "AAPL", "GOOGL", "CRM"}
    assert all(r.split(":")[0] in s.selected for r in s.rationale)


async def test_the_peer_lists_own_market_cap_fills_in_where_the_batch_had_none() -> None:
    """Found live: FMP's free batch covers a few large symbols; the peer list has all caps."""
    fmp = FakeFmp([("ORCL", 4.2e11), ("CRM", 2.0e11)], {})  # the batch returns nothing
    chosen = await run(fmp, n=2)
    by = {c.ticker: c for c in chosen.selection.candidates}
    assert by["ORCL"].market_cap is not None
    assert by["ORCL"].market_cap.value == 4.2e11
    assert by["ORCL"].market_cap.origin.note == "FMP stated no date; dated by retrieval"
    assert by["ORCL"].market_cap_ratio == pytest.approx(4.2e11 / 3.9e12)


async def test_a_dated_batch_cap_wins_over_the_peer_lists_undated_one() -> None:
    fmp = FakeFmp([("ORCL", 1.0)], {"ORCL": 4.2e11})
    by = {c.ticker: c for c in (await run(fmp)).selection.candidates}
    assert by["ORCL"].market_cap is not None
    assert by["ORCL"].market_cap.value == 4.2e11
    assert by["ORCL"].market_cap.origin.as_of == date(2026, 10, 6)
    assert by["ORCL"].market_cap.origin.note is None


async def test_when_the_batch_fails_the_peer_lists_caps_are_used_and_the_failure_is_noted() -> None:
    fmp = FakeFmp([("ORCL", 4.2e11)], EntityNotFoundError("402", tool="company_profile"))
    chosen = await run(fmp, n=1)
    assert any("market caps unavailable (EntityNotFoundError)" in n for n in chosen.selection.notes)
    assert chosen.selection.candidates[0].market_cap is not None


async def test_caller_named_peers_skip_fmps_peer_list_entirely() -> None:
    fmp = FakeFmp(RuntimeError("must not be asked"))
    chosen = await run(fmp, user=["AAPL", "ORCL"])
    assert chosen.selection.method == "user_supplied"
    assert chosen.selection.selected == (
        "AAPL",
        "ORCL",
    )
    assert all(c.sources == ("user",) for c in chosen.selection.candidates)


async def test_a_caller_named_private_company_is_rejected_but_the_rest_survive() -> None:
    chosen = await run(FakeFmp([]), user=["PRIVATE", "ORCL"])
    by = {c.ticker: c for c in chosen.selection.candidates}
    assert by["PRIVATE"].status == "rejected"
    assert "not in SEC's registry" in by["PRIVATE"].reason
    assert chosen.selection.selected == ("ORCL",)


async def test_fmp_failing_is_a_note_and_a_model_can_still_supply_peers() -> None:
    fmp = FakeFmp(QuotaExhaustedError("spent", tool="company_profile"))
    proposer = Proposer(proposals(("ORCL", "Oracle"), ("CRM", "Salesforce")))
    chosen = await run(fmp, proposer=proposer, n=2)
    assert any(
        "FMP peer list unavailable (QuotaExhaustedError" in n for n in chosen.selection.notes
    )
    assert chosen.selection.method == "sic_market_cap_llm"
    assert chosen.used_llm
    assert chosen.selection.llm.accepted == ("ORCL", "CRM")
    assert set(chosen.selection.selected) == {
        "ORCL",
        "CRM",
    }
    assert {c.sources for c in chosen.selection.candidates} == {("llm",)}


async def test_the_model_is_asked_only_when_fewer_peers_qualified_than_requested() -> None:
    proposer = Proposer(proposals(("ADBE", "Adobe")))
    await run(
        FakeFmp([("ORCL", 4.2e11), ("CRM", 2.0e11), ("PLTR", 1.0e11)], {}), proposer=proposer, n=3
    )
    assert proposer.calls == 0
    await run(FakeFmp([("ORCL", 4.2e11)], {}), proposer=proposer, n=3)
    assert proposer.calls == 1


async def test_model_suggestions_sec_rejects_are_reported_and_never_selected() -> None:
    proposer = Proposer(proposals(("FAKE", "Fake Corp"), ("GOOGL", "Google"), ("ADBE", "Adobe")))
    chosen = await run(FakeFmp([("ORCL", 4.2e11)], {}), proposer=proposer, n=3)
    assert set(chosen.selection.llm.rejected) == {
        "FAKE",
        "GOOGL",
    }
    assert chosen.selection.llm.accepted == ("ADBE",)
    assert set(chosen.selection.selected) == {"ORCL", "ADBE"}


async def test_a_suggestion_fmp_already_proposed_is_not_added_twice() -> None:
    proposer = Proposer(proposals(("ORCL", "Oracle")))
    chosen = await run(FakeFmp([("ORCL", 4.2e11)], {}), proposer=proposer, n=3)
    assert [c.ticker for c in chosen.selection.candidates].count("ORCL") == 1
    assert chosen.selection.candidates[0].sources == ("fmp_peers",)


async def test_a_model_failure_is_a_note_not_an_error() -> None:
    proposer = Proposer(LLMUnavailableError("503", provider="gemini"))
    chosen = await run(FakeFmp([("ORCL", 4.2e11)], {}), proposer=proposer, n=3)
    assert any(
        "model peer suggestions unavailable (LLMUnavailableError)" in n
        for n in chosen.selection.notes
    )
    assert chosen.selection.selected == ("ORCL",)
    assert chosen.selection.llm.asked
    assert not chosen.used_llm


async def test_no_model_and_too_few_peers_is_noted() -> None:
    chosen = await run(FakeFmp([("ORCL", 4.2e11)], {}), n=3)
    assert any("no language model is configured" in n for n in chosen.selection.notes)


async def test_no_selectable_peer_is_a_data_quality_error_saying_what_was_tried() -> None:
    with pytest.raises(DataQualityError) as excinfo:
        await run(FakeFmp([("AAPL", 4.8e12)], {}), n=3)
    message = str(excinfo.value)
    assert "no peer could be selected for MSFT" in message
    assert "AAPL: different industry" in message
    assert "Name peers with the 'peers' argument. No peer is invented." in message


async def test_no_candidates_at_all_names_each_source_that_failed() -> None:
    with pytest.raises(
        DataQualityError,
        match=r"no candidates were found; FMP peer list unavailable.*No peer is invented",
    ):
        await run(FakeFmp(ToolUnavailableError("down", tool="company_profile")))


async def test_without_an_fmp_adapter_the_note_says_so() -> None:
    with pytest.raises(DataQualityError, match="no FMP adapter is configured"):
        await run(None)
