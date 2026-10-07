"""``fact_checker`` (T11): the acceptance scenarios, source handling, qualitative cases (P16)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from ara.config import load_ttl_config
from ara.errors import LLMUnavailableError
from ara.models.enums import Scale, ToolStatus
from tests.unit.fc_support import (
    FY25_END,
    REV25,
    FakeClock,
    FakeFinancial,
    FakeParser,
    FakeSearch,
    FakeStore,
    hit,
    point,
    standard_points,
    store_record,
    text_record,
    wire,
)
from tools.executor import ToolExecutor
from tools.fact_checker import FactCheckerTool
from tools.fc_entail import LlmEntailer, Stance
from tools.fc_models import FactCheckArgs, FactCheckData
from tools.fc_parse import LlmClaimParser, WireClaim
from tools.tool_registry import ToolRegistry

D = Decimal
CLAIM = "Microsoft's FY2025 revenue was $281.7 billion."
SEC_URL = "https://www.sec.gov/Archives/edgar/data/789019/000095017025100235/msft-10k.htm"
FMP_URL = "https://financialmodelingprep.com/api/v3/income-statement/MSFT"


def build(
    reading: WireClaim | None = None,
    financial: FakeFinancial | None = None,
    **kwargs: Any,
) -> tuple[FactCheckerTool, FakeFinancial, FakeParser]:
    parser = FakeParser(reading or wire())
    fin = financial or FakeFinancial([*standard_points("sec_xbrl"), *standard_points("fmp")])
    return FactCheckerTool(parser, fin, clock=FakeClock(), **kwargs), fin, parser


async def check(tool: FactCheckerTool, claim: str = CLAIM, **extra: Any) -> FactCheckData:
    result = await tool.run(FactCheckArgs(claim=claim, **extra))
    return FactCheckData.model_validate(result.data)


# =========================================================================== acceptance
async def test_a_correct_claim_is_verified_by_two_independent_origins() -> None:
    tool, fin, _ = build()
    result = await tool.run(FactCheckArgs(claim=CLAIM))
    data = FactCheckData.model_validate(result.data)
    assert result.status is ToolStatus.OK
    assert data.verdict == "verified"
    assert data.independent_source_count == 2
    assert {e.origin_id for e in data.evidence} == {"sec_edgar", "fmp"}
    assert all(e.relation == "supports" for e in data.evidence)
    assert data.confidence > 0.9
    assert data.discrepancy_pct is not None
    assert data.discrepancy_pct < D(1)
    assert data.assertion is not None
    assert data.assertion.period_label == "FY2025"
    # the claim was resolved through T04, annual statement, only the metric asked about
    (call,) = fin.calls
    assert (call.ticker, call.statement_type, call.period) == ("MSFT", "income", "annual")
    assert call.providers == ["sec_xbrl", "fmp"]
    assert call.metrics == ["Revenue"]
    assert result.provenance  # the SEC accession and the provider URL are cited


async def test_the_seeded_wrong_period_claim_is_rejected() -> None:
    """FY2024's revenue presented as FY2025's: the error a report actually makes."""
    tool, _, _ = build(wire(value=D("245.1")))
    data = await check(tool, "Microsoft's FY2025 revenue was $245.1 billion.")
    assert data.verdict == "contradicted"
    assert data.independent_source_count == 0
    assert {e.relation for e in data.evidence} == {"period_mismatch"}
    assert all("FY2024" in e.detail for e in data.evidence)
    assert data.discrepancy_pct is not None
    assert data.discrepancy_pct > D(10)
    assert data.confidence > 0.75  # two independent origins refute it


async def test_a_thousand_fold_unit_slip_is_caught_and_named() -> None:
    tool, _, _ = build(wire(value=D("281.7"), scale=Scale.MILLIONS))
    data = await check(tool, "Microsoft's FY2025 revenue was $281.7 million.")
    assert data.verdict == "contradicted"
    assert {e.relation for e in data.evidence} == {"scale_mismatch"}


async def test_a_plainly_wrong_figure_is_contradicted_with_its_gap() -> None:
    tool, _, _ = build(wire(value=D("250")))
    data = await check(tool, "Microsoft's FY2025 revenue was $250 billion.")
    assert data.verdict == "contradicted"
    assert data.discrepancy_pct == D("11.26")


# =========================================================================== independence
async def test_naming_one_source_can_only_give_a_single_source_verdict() -> None:
    tool, fin, _ = build()
    data = await check(tool, sources=["sec_edgar"])
    assert data.verdict == "unverifiable_single_source"
    assert data.independent_source_count == 1
    assert fin.calls[0].providers == ["sec_xbrl"]
    assert data.confidence == 0.75  # the primary single-source cap
    assert any("only one origin" in n for n in data.notes)


async def test_one_non_primary_source_is_never_verified() -> None:
    tool, _, _ = build()
    data = await check(tool, sources=["fmp"])
    assert data.verdict == "unverifiable_single_source"
    assert data.confidence == 0.5


async def test_a_provider_outage_is_disclosed_and_cannot_pass_as_corroboration() -> None:
    fin = FakeFinancial([*standard_points("sec_xbrl"), *standard_points("fmp")], down=["fmp"])
    tool, _, _ = build(financial=fin)
    data = await check(tool)
    assert data.verdict == "unverifiable_single_source"
    assert any("Financial Modeling Prep could not be consulted" in n for n in data.notes)


async def test_a_mirror_of_the_same_origin_does_not_corroborate() -> None:
    """Yahoo's feed and a stored Yahoo Finance page are one origin."""
    fin = FakeFinancial(standard_points("yahoo"))
    store = FakeStore([store_record("E1", REV25, url="https://finance.yahoo.com/quote/MSFT")])
    tool, _, _ = build(financial=fin, store=store)
    data = await check(tool, sources=["yahoo"])
    assert data.verdict == "unverifiable_single_source"
    assert len(data.evidence) == 2
    assert {e.origin_id for e in data.evidence} == {"yahoo_finance"}


async def test_the_evidence_store_counts_and_is_cited_by_id() -> None:
    fin = FakeFinancial([], fail=True)
    store = FakeStore(
        [
            store_record("E1", REV25),
            store_record("E2", REV25, url=FMP_URL, tier=2),
        ]
    )
    tool, _, _ = build(financial=fin, store=store)
    data = await check(tool)
    assert data.verdict == "verified"
    assert {e.evidence_id for e in data.evidence} == {"E1", "E2"}
    assert any("financial_data_api failed" in n for n in data.notes)


async def test_a_stored_record_for_another_company_is_ignored_and_said_so() -> None:
    store = FakeStore([store_record("E1", REV25, entity="AAPL")])
    tool, _, _ = build(financial=FakeFinancial([], fail=True), store=store)
    data = await check(tool)
    assert data.verdict == "unverifiable_no_evidence"
    assert any("another company or metric ignored" in n for n in data.notes)


async def test_a_stored_record_with_only_an_accession_is_attributed_to_sec() -> None:
    store = FakeStore([store_record("E1", REV25, url=None, accession="0000950170-25-100235")])
    tool, _, _ = build(financial=FakeFinancial([], fail=True), store=store)
    data = await check(tool)
    assert [e.origin_id for e in data.evidence] == ["sec_edgar"]


async def test_origins_that_disagree_by_more_than_five_percent_are_flagged() -> None:
    fmp_wrong = standard_points("fmp", fy25=REV25 * D("0.9"))
    tool, _, _ = build(financial=FakeFinancial([*standard_points("sec_xbrl"), *fmp_wrong]))
    data = await check(tool)
    assert data.verdict == "sources_disagree"
    assert data.flag_for_review
    assert data.confidence < 0.5


async def test_a_figure_in_another_currency_is_not_compared() -> None:
    eur = [point("sec_xbrl", "FY2025", FY25_END, REV25, currency="EUR")]
    tool, _, _ = build(financial=FakeFinancial(eur))
    data = await check(tool)
    assert data.verdict == "unverifiable_no_evidence"
    assert [e.relation for e in data.evidence] == ["not_comparable"]


# =========================================================================== not checkable
async def test_a_claim_without_a_period_is_unparseable_and_nothing_is_fetched() -> None:
    tool, fin, _ = build(wire(fiscal_year=None))
    result = await tool.run(FactCheckArgs(claim="Microsoft revenue was $281.7 billion."))
    data = FactCheckData.model_validate(result.data)
    assert result.status is ToolStatus.PARTIAL
    assert data.verdict == "unparseable_claim"
    assert data.confidence == 0.0
    assert "no fiscal period" in data.notes[-1]
    assert fin.calls == []


async def test_a_figure_the_model_invented_is_unparseable() -> None:
    tool, fin, _ = build(wire(value=D("300")))
    data = await check(tool)
    assert data.verdict == "unparseable_claim"
    assert fin.calls == []


async def test_no_figure_for_the_period_is_no_evidence_and_partial() -> None:
    tool, _, _ = build(financial=FakeFinancial([*standard_points("sec_xbrl")][:1]))
    result = await tool.run(FactCheckArgs(claim=CLAIM))
    data = FactCheckData.model_validate(result.data)
    assert result.status is ToolStatus.PARTIAL
    assert data.verdict == "unverifiable_no_evidence"
    assert any("had no Revenue figure for FY2025" in n for n in data.notes)


async def test_an_unknown_source_name_is_reported_not_silently_dropped() -> None:
    tool, _, _ = build()
    data = await check(tool, sources=["sec_edgar", "my cousin"])
    assert data.unresolved_sources == ("my cousin",)
    assert any("'my cousin' is not a known origin" in n for n in data.notes)


async def test_the_callers_ticker_governs_the_lookup() -> None:
    tool, fin, _ = build()
    await check(tool, ticker="msft")
    assert fin.calls[0].ticker == "MSFT"
    tool, fin, _ = build()
    await check(tool, ticker="AAPL")
    assert fin.calls[0].ticker == "AAPL"


async def test_a_quarterly_claim_asks_for_quarterly_statements() -> None:
    tool, fin, _ = build(wire(quarter=2))
    await check(tool, "Microsoft's FY2025 Q2 revenue was $281.7 billion.")
    assert fin.calls[0].period == "quarterly"


async def test_a_claim_older_than_the_history_window_still_requests_a_bounded_history() -> None:
    tool, fin, _ = build(wire(fiscal_year=1995))
    await check(tool, "Microsoft's FY1995 revenue was $281.7 billion.")
    assert fin.calls[0].years == 10


async def test_the_model_is_offered_the_catalogue_of_metrics_it_may_choose_from() -> None:
    tool, _, parser = build()
    await check(tool)
    assert "Revenue" in parser.seen_metrics
    assert "GrossMargin" in parser.seen_metrics


# =========================================================================== qualitative
CLAIM_Q = "Microsoft expanded its AI datacenter capacity."
REUTERS = "https://www.reuters.com/technology/microsoft-capacity"
BLOOMBERG = "https://www.bloomberg.com/news/microsoft-ai"
BLOG = "https://random-blog.example/msft"


class RecordedEntailer:
    """Replies as a model recorded for each passage; the tests supply the recorded replies."""

    def __init__(self, replies: dict[str, Stance], *, fail_on: str | None = None) -> None:
        self.replies = replies
        self.fail_on = fail_on
        self.judged: list[str] = []

    async def judge(self, claim: str, passage: str) -> Stance:
        self.judged.append(passage)
        if self.fail_on and self.fail_on in passage:
            raise LLMUnavailableError("model down", provider="groq")
        for key, stance in self.replies.items():
            if key in passage:
                return stance
        return Stance(stance="neutral")


def qual_tool(
    results: Sequence[Any], entailer: RecordedEntailer | None, **kwargs: Any
) -> tuple[FactCheckerTool, FakeSearch]:
    search = FakeSearch(results)
    tool, _, _ = build(
        wire(kind="qualitative", metric=None, value=None, unit=None, fiscal_year=None),
        search=search,
        entailer=entailer,
        **kwargs,
    )
    return tool, search


SUPPORT_R = Stance(stance="supports", quote="added 2 gigawatts of datacenter capacity")
SUPPORT_B = Stance(stance="supports", quote="expanded its AI datacenters")


async def test_two_publishers_that_state_the_claim_verify_it_with_a_capped_confidence() -> None:
    results = [
        hit(
            1, REUTERS, "Microsoft capacity", "Microsoft added 2 gigawatts of datacenter capacity."
        ),
        hit(2, BLOOMBERG, "AI buildout", "Microsoft expanded its AI datacenters this year."),
    ]
    entailer = RecordedEntailer({"gigawatts": SUPPORT_R, "AI datacenters": SUPPORT_B})
    tool, search = qual_tool(results, entailer)
    data = await check(tool, CLAIM_Q)
    assert data.verdict == "verified"
    assert data.independent_source_count == 2
    assert data.confidence == 0.5  # two tier-4 publishers: the weight of the source, under the cap
    assert {e.quote for e in data.evidence} == {SUPPORT_R.quote, SUPPORT_B.quote}
    assert "Microsoft" in search.queries[0]


async def test_one_publisher_saying_it_twice_is_one_origin() -> None:
    results = [
        hit(1, REUTERS, "a", "Microsoft added 2 gigawatts of datacenter capacity."),
        hit(2, REUTERS + "-2", "b", "Reuters: Microsoft added 2 gigawatts of datacenter capacity."),
    ]
    tool, _ = qual_tool(results, RecordedEntailer({"gigawatts": SUPPORT_R}))
    data = await check(tool, CLAIM_Q)
    assert data.verdict == "unverifiable_single_source"
    assert data.confidence <= 0.5


async def test_a_quote_that_is_not_in_the_passage_is_discarded() -> None:
    made_up = Stance(stance="supports", quote="Microsoft doubled capacity overnight")
    results = [hit(1, REUTERS, "a", "Microsoft discussed datacenter plans.")]
    tool, _ = qual_tool(results, RecordedEntailer({"plans": made_up}))
    data = await check(tool, CLAIM_Q)
    assert data.verdict == "unverifiable_no_evidence"
    assert "discarded" in data.evidence[0].detail


async def test_a_supporting_stance_with_no_quote_is_discarded() -> None:
    results = [hit(1, REUTERS, "a", "Microsoft discussed datacenter plans.")]
    tool, _ = qual_tool(results, RecordedEntailer({"plans": Stance(stance="supports")}))
    assert (await check(tool, CLAIM_Q)).verdict == "unverifiable_no_evidence"


async def test_a_contradicting_passage_with_a_real_quote_contradicts() -> None:
    results = [hit(1, REUTERS, "a", "Microsoft paused some datacenter projects.")]
    stance = Stance(stance="contradicts", quote="paused some datacenter projects")
    tool, _ = qual_tool(results, RecordedEntailer({"paused": stance}))
    data = await check(tool, CLAIM_Q)
    assert data.verdict == "contradicted"
    assert data.evidence[0].quote == "paused some datacenter projects"


async def test_support_and_contradiction_from_different_publishers_disagree() -> None:
    results = [
        hit(1, REUTERS, "a", "Microsoft added 2 gigawatts of datacenter capacity."),
        hit(2, BLOOMBERG, "b", "Microsoft paused some datacenter projects."),
    ]
    stance = Stance(stance="contradicts", quote="paused some datacenter projects")
    tool, _ = qual_tool(results, RecordedEntailer({"gigawatts": SUPPORT_R, "paused": stance}))
    assert (await check(tool, CLAIM_Q)).verdict == "sources_disagree"


async def test_an_unrelated_passage_is_neutral() -> None:
    tool, _ = qual_tool([hit(1, REUTERS, "a", "Weather was mild.")], RecordedEntailer({}))
    data = await check(tool, CLAIM_Q)
    assert data.verdict == "unverifiable_no_evidence"
    assert data.evidence[0].relation == "neutral"


async def test_a_model_outage_on_one_passage_is_disclosed_not_fatal() -> None:
    results = [
        hit(1, REUTERS, "a", "Microsoft added 2 gigawatts of datacenter capacity."),
        hit(2, BLOOMBERG, "b", "Microsoft expanded its AI datacenters this year."),
    ]
    entailer = RecordedEntailer({"gigawatts": SUPPORT_R}, fail_on="AI datacenters")
    tool, _ = qual_tool(results, entailer)
    data = await check(tool, CLAIM_Q)
    assert data.verdict == "unverifiable_single_source"
    assert any("could not be judged" in n for n in data.notes)


async def test_a_qualitative_claim_with_no_model_is_not_guessed() -> None:
    tool, _ = qual_tool([hit(1, REUTERS, "a", "x y z")], None)
    data = await check(tool, CLAIM_Q)
    assert data.verdict == "unverifiable_no_evidence"
    assert any("no entailment model" in n for n in data.notes)


async def test_passages_are_capped_and_strongest_tier_first() -> None:
    results = [
        hit(i, f"https://site{i}.example/p", f"t{i}", f"filler {i}", tier=5) for i in range(1, 9)
    ]
    results.append(
        hit(9, REUTERS, "r", "Microsoft added 2 gigawatts of datacenter capacity.", tier=4)
    )
    entailer = RecordedEntailer({"gigawatts": SUPPORT_R})
    tool, _ = qual_tool(results, entailer)
    await check(tool, CLAIM_Q)
    assert len(entailer.judged) == 6
    assert any("gigawatts" in p for p in entailer.judged)  # the better-tier hit made the cut


async def test_source_restriction_applies_to_passages() -> None:
    results = [
        hit(1, REUTERS, "a", "Microsoft added 2 gigawatts of datacenter capacity."),
        hit(2, BLOOMBERG, "b", "Microsoft expanded its AI datacenters this year."),
    ]
    entailer = RecordedEntailer({"gigawatts": SUPPORT_R, "AI datacenters": SUPPORT_B})
    tool, _ = qual_tool(results, entailer)
    data = await check(tool, CLAIM_Q, sources=["reuters.com"])
    assert data.verdict == "unverifiable_single_source"
    assert [e.origin_id for e in data.evidence] == ["reuters"]


async def test_stored_passages_join_the_web_results() -> None:
    store = FakeStore(
        passages=[text_record("E5", "Microsoft expanded its AI datacenters this year.", BLOOMBERG)]
    )
    results = [hit(1, REUTERS, "a", "Microsoft added 2 gigawatts of datacenter capacity.")]
    entailer = RecordedEntailer({"gigawatts": SUPPORT_R, "AI datacenters": SUPPORT_B})
    tool, _ = qual_tool(results, entailer, store=store)
    data = await check(tool, CLAIM_Q)
    assert data.verdict == "verified"
    assert "E5" in {e.evidence_id for e in data.evidence}


# =========================================================================== registry / executor
async def test_the_tool_runs_through_the_registry_and_executor() -> None:
    tool, _, _ = build()
    registry = ToolRegistry()
    registry.register(tool)
    result = await ToolExecutor(registry).execute("fact_checker", {"claim": CLAIM})
    assert result.status is ToolStatus.OK
    assert result.data["verdict"] == "verified"
    spec = registry.spec("fact_checker")
    assert load_ttl_config().for_class(spec.cache_class or "") is None  # a verdict is never reused
    assert spec.provider is None


def test_the_published_schema_exposes_the_documented_fields() -> None:
    schema = FactCheckerTool.result_schema()
    assert {
        "verdict", "evidence", "confidence", "discrepancy_pct", "independent_source_count", "notes",
    } <= set(schema["properties"])  # fmt: skip
    args = FactCheckerTool.argument_schema()
    assert set(args["properties"]) == {"claim", "sources", "ticker"}
    assert args["required"] == ["claim"]


# =========================================================================== model adapters
class FakeRouter:
    """Records the route a call asked for and returns a canned, schema-valid answer."""

    def __init__(self, value: Any) -> None:
        self.value = value
        self.calls: list[tuple[str, str, type, str | None]] = []

    async def generate_model(
        self, task: str, prompt: str, schema: type, *, system: str | None = None, **_: Any
    ) -> Any:
        self.calls.append((task, prompt, schema, system))

        class Result:
            value = self.value

        return Result()


async def test_the_claim_parser_uses_the_extract_route_and_lists_the_metrics() -> None:
    router = FakeRouter(wire())
    reading = await LlmClaimParser(router).parse(CLAIM, ("Revenue", "NetIncome"))
    ((task, prompt, schema, system),) = router.calls
    assert (task, schema) == ("extract", WireClaim)
    assert "Revenue, NetIncome" in prompt
    assert CLAIM in prompt
    assert system is not None
    assert "never infer" in system
    assert reading.metric == "Revenue"


async def test_the_entailer_uses_the_judge_route_and_bounds_the_passage() -> None:
    router = FakeRouter(Stance(stance="neutral"))
    await LlmEntailer(router).judge(CLAIM_Q, "x" * 10_000)
    ((task, prompt, schema, _),) = router.calls
    assert (task, schema) == ("judge", Stance)
    assert len(prompt) < 4_000


async def test_a_naming_a_source_also_restricts_the_evidence_store() -> None:
    store = FakeStore([store_record("E2", REV25, url=FMP_URL, tier=2)])
    tool, _, _ = build(financial=FakeFinancial(standard_points("sec_xbrl")), store=store)
    data = await check(tool, sources=["sec_edgar"])
    assert {e.origin_id for e in data.evidence} == {"sec_edgar"}
    assert data.verdict == "unverifiable_single_source"


async def test_a_different_metric_in_the_same_response_is_not_evidence() -> None:
    other = point("fmp", "FY2025", FY25_END, REV25 * 2, metric="NetIncome")
    points = [*standard_points("sec_xbrl"), other]
    tool, _, _ = build(financial=FakeFinancial(points))
    data = await check(tool)
    assert [e.origin_id for e in data.evidence] == ["sec_edgar"]
