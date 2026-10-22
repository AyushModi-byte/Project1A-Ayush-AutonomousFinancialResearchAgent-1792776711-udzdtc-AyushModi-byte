"""Scoping a request to the companies memory holds, and reading them back (P48; ADR-135)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from agent.entity_resolver import Registrant, TickerTable
from agent.exec_recall import RecallScript, is_recall_step, recall_intents, recalled_hits
from agent.sector_scope import SectorScoper, SicInfo, load_sector_config
from ara.models.enums import DocType, ToolStatus
from ara.models.recall import MemoryFilter
from memory.brief import held_companies
from tests.unit.memory_support import make_rig, meta
from tests.unit.norm_support import call_record, make_normalizer
from tests.unit.plan_support import step

REGISTRANTS = {
    "AAA": Registrant("0000000001", "ALPHA SOFTWARE INC", ("AAA",)),
    "BBB": Registrant("0000000002", "BETA CHIPS INC", ("BBB",)),
    "CAR": Registrant("0000000003", "CARCO INC", ("CAR",)),
    "BNK": Registrant("0000000004", "BANKCO INC", ("BNK",)),
    "ONE": Registrant("0000000005", "ONCE INC", ("ONE",)),
}
SIC = {
    "0000000001": SicInfo(7372, "Services-Prepackaged Software"),
    "0000000002": SicInfo(3674, "Semiconductors & Related Devices"),
    "0000000003": SicInfo(3711, "Motor Vehicles & Passenger Car Bodies"),
    "0000000004": SicInfo(6021, "National Commercial Banks"),
    "0000000005": SicInfo(7372, "Services-Prepackaged Software"),
}


class _Table:
    def by_ticker(self, ticker: str) -> Registrant | None:
        return REGISTRANTS.get(ticker)


async def _sic(cik: str) -> SicInfo | None:
    return SIC.get(cik)


def scoper() -> SectorScoper:
    return SectorScoper(load_sector_config(), cast(TickerTable, _Table()), _sic)


async def fill(tmp_path: Path) -> object:
    rig = make_rig(tmp_path)
    when = datetime(2026, 7, 1, tzinfo=UTC)
    for ticker, count in (("AAA", 4), ("BBB", 3), ("CAR", 3), ("BNK", 5), ("ONE", 1)):
        for i in range(count):
            await rig.memory.store(
                f"{ticker} discloses risk number {i} about regulation and competition.",
                meta(ticker=ticker, date=when, source_url=f"https://sec.example.test/{ticker}/{i}"),
            )
    return rig


async def test_held_companies_lists_each_ticker_with_its_record_count(tmp_path: Path) -> None:
    rig = await fill(tmp_path)
    held = await held_companies(rig.memory)  # type: ignore[attr-defined]
    assert {t: h.records for t, h in held.items()} == {
        "AAA": 4,
        "BBB": 3,
        "CAR": 3,
        "BNK": 5,
        "ONE": 1,
    }
    assert held["AAA"].source_types == ("10-K",)


async def test_the_sector_is_decided_by_sic_not_by_name(tmp_path: Path) -> None:
    rig = await fill(tmp_path)
    held = await held_companies(rig.memory)  # type: ignore[attr-defined]
    result = await scoper().scope("Technology", held)
    assert result is not None
    members = {m.entity.ticker: m for m in result.members}
    assert set(members) == {"AAA", "BBB", "CAR"}
    assert members["AAA"].adjacent_reason is None  # SIC 7372 is core
    assert members["CAR"].adjacent_reason is not None  # SIC 3711 is adjacent, and says why
    left = {e.ticker: e.reason for e in result.excluded}
    assert "outside technology" in left["BNK"]
    assert "only 1 record" in left["ONE"]


async def test_a_sector_with_no_rule_is_not_scoped(tmp_path: Path) -> None:
    rig = await fill(tmp_path)
    held = await held_companies(rig.memory)  # type: ignore[attr-defined]
    assert await scoper().scope("Underwater basket weaving", held) is None
    assert scoper().knows("tech")


async def test_a_company_the_sec_gives_no_sic_is_left_out_with_the_reason(tmp_path: Path) -> None:
    rig = await fill(tmp_path)
    held = await held_companies(rig.memory)  # type: ignore[attr-defined]

    async def none(_: str) -> SicInfo | None:
        return None

    result = await SectorScoper(load_sector_config(), cast(TickerTable, _Table()), none).scope(
        "technology", held
    )
    assert result is not None
    assert not result.members
    assert any("no SIC code" in e.reason for e in result.excluded)


async def test_recalled_passages_become_evidence_that_cites_the_original_source(
    tmp_path: Path,
) -> None:
    rig = await fill(tmp_path)
    found = await rig.memory.search(  # type: ignore[attr-defined]
        "AAA risk regulation", top_k=3, memory_filter=MemoryFilter(ticker="AAA")
    )
    assert found.hits
    data = {"hits": [h.model_dump(mode="json") for h in found.hits]}
    new, report = await make_normalizer().normalize(call_record("vector_db_search", data))
    assert len(new) == len(found.hits)
    assert not report.rejections
    first = new[0]
    assert first.entity_id == "AAA"
    assert first.source.doc_type is DocType.FILING_10K
    assert first.source.url
    assert first.source.url.startswith("https://sec.example.test/AAA/")
    assert first.as_of is not None
    assert first.as_of.year == 2026


async def test_a_recalled_passage_is_never_offered_back_to_memory(tmp_path: Path) -> None:
    from memory.evidence_records import Rejected, prepare_write

    rig = await fill(tmp_path)
    found = await rig.memory.search("AAA risk", top_k=1, memory_filter=MemoryFilter(ticker="AAA"))  # type: ignore[attr-defined]
    data = {"hits": [h.model_dump(mode="json") for h in found.hits]}
    new, _ = await make_normalizer().normalize(call_record("vector_db_search", data))
    from memory.recall_policy import load_recall_policy

    outcome = prepare_write(
        new[0], session="ses_test", rules=load_recall_policy().write, cik_to_ticker={}
    )
    assert isinstance(outcome, Rejected)
    assert outcome.code == "from_memory"


def test_a_step_that_only_reads_memory_for_named_companies_is_a_recall_step() -> None:
    plain = step("s1", ("vector_db_search",), subject_tickers=("AAA", "BBB"))
    assert is_recall_step(plain)
    assert not is_recall_step(
        step("s2", ("vector_db_search", "web_search"), subject_tickers=("AAA",))
    )
    assert not is_recall_step(step("s3", ("vector_db_search",)))


def test_a_recall_step_puts_each_topic_to_each_company_with_its_ticker_as_a_filter() -> None:
    script = RecallScript(("risk factors", "outlook"), 3)
    intents = recall_intents(
        step("s1", ("vector_db_search",), subject_tickers=("AAA", "BBB")), script
    )
    assert [i.args["filter"] for i in intents] == [
        {"ticker": "AAA"},
        {"ticker": "AAA"},
        {"ticker": "BBB"},
        {"ticker": "BBB"},
    ]
    assert all(i.tool == "vector_db_search" and i.args["top_k"] == 3 for i in intents)


async def test_recalled_hits_are_marked_as_answering_the_step_and_counted_once(
    tmp_path: Path,
) -> None:
    rig = await fill(tmp_path)
    found = await rig.memory.search("AAA risk", top_k=3, memory_filter=MemoryFilter(ticker="AAA"))  # type: ignore[attr-defined]
    data = {"hits": [h.model_dump(mode="json") for h in found.hits]}
    twice = [call_record("vector_db_search", data), call_record("vector_db_search", data)]
    hits = recalled_hits(twice, "s1")
    assert len(hits) == len(found.hits)
    assert {h.satisfied_step for h in hits} == {"s1"}
    failed = call_record("vector_db_search", data, status=ToolStatus.ERROR)
    assert recalled_hits([failed], "s1") == []


async def test_two_tickers_of_one_registrant_are_one_company(tmp_path: Path) -> None:
    rig = await fill(tmp_path)
    when = datetime(2026, 7, 1, tzinfo=UTC)
    for i in range(3):
        await rig.memory.store(  # type: ignore[attr-defined]
            f"AAB discloses risk number {i} about regulation.",
            meta(ticker="AAB", date=when, source_url=f"https://sec.example.test/AAB/{i}"),
        )
    held = await held_companies(rig.memory)  # type: ignore[attr-defined]
    REGISTRANTS["AAB"] = Registrant("0000000001", "ALPHA SOFTWARE INC", ("AAA", "AAB"))
    try:
        result = await scoper().scope("technology", held)
    finally:
        del REGISTRANTS["AAB"]
    assert result is not None
    alpha = [m for m in result.members if m.entity.cik == "0000000001"]
    assert len(alpha) == 1
    assert alpha[0].records == 7
    assert alpha[0].entity.ticker == "AAA"


async def test_companies_beyond_the_cap_are_left_out_and_seeded_ones_rank_last(
    tmp_path: Path,
) -> None:
    rig = await fill(tmp_path)
    held = await held_companies(rig.memory)  # type: ignore[attr-defined]
    seeded = held["BBB"]._replace(seed_records=held["BBB"].records)
    config = load_sector_config().model_copy(update={"max_companies": 2})
    result = await SectorScoper(config, cast(TickerTable, _Table()), _sic).scope(
        "technology", {**held, "BBB": seeded}
    )
    assert result is not None
    assert [m.entity.ticker for m in result.members] == ["AAA", "CAR"]
    assert any(e.ticker == "BBB" and "beyond the cap" in e.reason for e in result.excluded)
