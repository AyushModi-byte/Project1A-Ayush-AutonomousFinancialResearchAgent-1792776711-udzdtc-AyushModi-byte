"""Long-term memory service (P19): freshness, substitution, supersede, entity filter, counters.

Each test runs over a temp-dir Chroma collection and a deterministic hash embedder, so which
passage comes back is predictable and nothing touches the network.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from ara.errors import ConfigError
from ara.models.enums import DocType, EntityKind
from ara.models.primitives import EntityRef
from ara.models.recall import MemoryFilter, RecallResult
from memory.recall_policy import load_recall_policy
from tests.unit.ltm_support import (
    COMPANIES,
    policy,
    profile,
    seed_risk,
    seed_transcript,
    service,
)
from tests.unit.memory_support import NOW, SESSION, Rig, meta
from tests.unit.test_long_term_memory_support import (
    SEC_ARGS,
    rig,  # noqa: F401
)


# ------------------------------------------------------------------ policy and freshness
def test_policy_loads_and_resolves_lifetimes_from_ttl_yaml() -> None:
    p = policy()
    assert p.cache_ttl_seconds["10-K"] == 2_592_000  # sec_filing, 30 d
    assert p.cache_ttl_seconds["news_article"] == 21_600  # news_sentiment, 6 h
    assert p.cache_ttl_seconds["earnings_transcript"] == 7_776_000
    assert p.cache_ttl_seconds["calculation"] is None


def test_an_unknown_cache_class_fails_loudly(tmp_path: Path) -> None:
    import shutil

    from ara.config import project_root

    for name in ("recall.yaml", "ttl.yaml"):
        shutil.copy(project_root() / "config" / name, tmp_path / name)
    text = (tmp_path / "recall.yaml").read_text(encoding="utf-8")
    (tmp_path / "recall.yaml").write_text(
        text.replace("sec_filing\n", "sec_filng\n", 1), encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="sec_filng"):
        load_recall_policy(tmp_path)


async def test_freshness_is_the_tool_cache_lifetime_not_the_retention_lifetime(rig: Rig) -> None:
    await rig.memory.store(
        "Alfa Robotics wins a warehouse contract",
        meta(ticker="ALFA", source_type=DocType.NEWS_ARTICLE, source_url="https://news.test/a"),
    )
    (record,) = await rig.store.list_records(MemoryFilter())
    p = policy()
    assert p.freshness(record, NOW + timedelta(hours=5)).ok
    late = p.freshness(record, NOW + timedelta(hours=7))  # inside the 7 d retention, past 6 h
    assert not late.ok
    assert "reused for at most 6.0 h" in (late.reason or "")
    gone = p.freshness(record, NOW + timedelta(days=8))
    assert not gone.ok
    assert "retention" in (gone.reason or "")


async def test_filing_freshness_boundary(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    (record,) = await rig.store.list_records(MemoryFilter())
    p = policy()
    assert p.freshness(record, NOW + timedelta(days=30)).ok
    assert not p.freshness(record, NOW + timedelta(days=30, seconds=1)).ok


async def test_a_calculation_or_unmapped_type_is_never_substitutable(rig: Rig) -> None:
    await rig.memory.store(
        "Alfa gross margin recomputed",
        meta(ticker="ALFA", source_type=DocType.CALCULATION, source_url=None, accession=None),
    )
    await rig.memory.store(
        "Alfa note",
        meta(ticker="ALFA", source_type=DocType.MEMORY_RECORD, source_url=None, accession=None),
    )
    p = policy()
    for r in await rig.store.list_records(MemoryFilter()):
        verdict = p.freshness(r, NOW)
        assert not verdict.ok
        assert "never reused" in (verdict.reason or "") or "no freshness rule" in (
            verdict.reason or ""
        )


# ------------------------------------------------------------------ substitution
async def test_a_fresh_matching_record_replaces_the_call_and_keeps_its_source(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    ltm = service(rig)
    sub = await ltm.recall_before_call("sec_filing_search", SEC_ARGS, step_id="S2")
    assert sub is not None
    assert sub.ticker == "ALFA"
    assert sub.tool == "sec_filing_search"
    ev = sub.evidence[0]
    assert ev.entity_id == "ALFA"
    assert ev.source.doc_type is DocType.FILING_10K
    assert ev.source.accession
    assert ev.source.url
    assert "sec.gov" in ev.source.url
    assert ev.period is not None
    assert ev.period.fiscal_label == "FY2025"
    assert sub.hits[0].satisfied_step == "S2"
    assert sub.hits[0].ticker == "ALFA"
    assert sub.hits[0].verified
    assert ltm.ledger.snapshot().calls_avoided == {"sec_filing_search": 1}


async def test_a_stale_record_does_not_replace_the_call_and_says_why(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    rig.clock.advance(days=31)
    ltm = service(rig)
    found = await ltm.lookup_before_call("sec_filing_search", SEC_ARGS)
    assert found.substitution is None
    assert "reused for at most 30.0 d" in (found.reason or "")
    snap = ltm.ledger.snapshot()
    assert snap.misses == {"stale": 1}
    assert snap.total_calls_avoided == 0


async def test_only_another_period_is_not_a_substitute(rig: Rig) -> None:
    await seed_risk(rig, "ALFA", "FY2024")
    ltm = service(rig)
    found = await ltm.lookup_before_call("sec_filing_search", SEC_ARGS)
    assert found.substitution is None
    assert "other periods" in (found.reason or "")


async def test_a_low_confidence_record_is_not_a_substitute(rig: Rig) -> None:
    await seed_risk(rig, "ALFA", confidence=0.5)
    found = await service(rig).lookup_before_call("sec_filing_search", SEC_ARGS)
    assert found.substitution is None
    assert "below 0.70" in (found.reason or "")


async def test_confidence_decays_with_age_until_it_stops_qualifying(rig: Rig) -> None:
    await seed_risk(rig, "ALFA", confidence=0.71)
    ltm = service(rig)
    assert (await ltm.lookup_before_call("sec_filing_search", SEC_ARGS)).substitution is not None
    rig.clock.advance(days=29)  # still fresh for a filing, but confidence has decayed
    found = await ltm.lookup_before_call("sec_filing_search", SEC_ARGS)
    assert found.substitution is None
    assert "after age decay" in (found.reason or "")


async def test_an_unverified_record_substitutes_but_is_disclosed(rig: Rig) -> None:
    await seed_risk(rig, "ALFA", verified=False)
    sub = await service(rig).recall_before_call("sec_filing_search", SEC_ARGS)
    assert sub is not None
    assert any("unverified" in d for d in sub.disclosures)
    assert any("not a live sec_filing_search call" in d for d in sub.disclosures)
    assert sub.hits[0].verified is False


@pytest.mark.parametrize(
    ("tool", "args", "code"),
    [
        ("web_search", {"query": "alfa robotics"}, "tool_not_substitutable"),
        ("financial_data_api", {"ticker": "ALFA"}, "tool_not_substitutable"),
        (
            "sec_filing_search",
            {"ticker": "ALFA", "filing_type": "10-K", "section": "risk_factors"},
            "arguments_not_specific",
        ),
        (
            "sec_filing_search",
            {"ticker": "ALFA", "filing_type": "10-K", "year": 2025},
            "arguments_not_specific",
        ),
        (
            "sec_filing_search",
            {"ticker": "ALFA", "filing_type": "10-Q", "year": 2025, "section": "mdna"},
            "doc_type_not_held",
        ),
        (
            "sec_filing_search",
            {"ticker": "ALFA", "filing_type": "10-K", "year": 2025, "section": "exhibits"},
            "section_not_held",
        ),
        ("company_profile", {}, "no_entity"),
    ],
)
async def test_what_memory_cannot_answer_is_refused_with_a_counted_reason(
    rig: Rig, tool: str, args: dict[str, object], code: str
) -> None:
    await seed_risk(rig, "ALFA")
    ltm = service(rig)
    found = await ltm.lookup_before_call(tool, args)
    assert found.substitution is None
    assert found.reason
    assert ltm.ledger.snapshot().misses == {code: 1}


async def test_a_section_other_than_the_one_asked_is_not_returned(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")  # item_1a
    found = await service(rig).lookup_before_call(
        "sec_filing_search", {**SEC_ARGS, "section": "mdna"}
    )
    assert found.substitution is None


async def test_a_transcript_needs_enough_passages_to_be_the_call(rig: Rig) -> None:
    await seed_transcript(rig, "BRVO", 2)
    ltm = service(rig)
    args = {"ticker": "BRVO", "quarter": "Q4", "year": 2026}
    short = await ltm.lookup_before_call("earnings_transcript", args)
    assert short.substitution is None
    assert "needs 3 passage(s)" in (short.reason or "")
    await seed_transcript(rig, "BRVO", 3)
    full = await ltm.recall_before_call("earnings_transcript", args)
    assert full is not None
    assert len(full.evidence) == 3
    assert {e.period.fiscal_label for e in full.evidence if e.period} == {"FY2026Q4"}


async def test_company_profile_is_substituted_from_a_stored_profile(rig: Rig) -> None:
    await rig.memory.store(
        "Dana Roe, Chief Executive Officer of Charlie Cloud, the datacenter business",
        meta(
            chunk_type="evidence_text:executive_officer",
            ticker="CHLY",
            source_type=DocType.COMPANY_PROFILE,
            accession=None,
            source_url="https://sec.gov/cgi-bin/browse?CIK=chly",
        ),
    )
    look = await service(rig).lookup_before_call("company_profile", {"ticker": "chly"})
    sub = look.substitution
    assert sub is not None
    assert sub.ticker == "CHLY"


async def test_a_stored_profile_without_officers_does_not_stand_in(rig: Rig) -> None:
    await rig.memory.store(
        "company profile Charlie Cloud sector technology business datacenter",
        meta(
            ticker="CHLY",
            source_type=DocType.COMPANY_PROFILE,
            accession=None,
            source_url="https://sec.gov/cgi-bin/browse?CIK=chly",
        ),
    )
    look = await service(rig).lookup_before_call("company_profile", {"ticker": "chly"})
    assert look.substitution is None
    assert "executive_officer record" in (look.reason or "")


async def test_arguments_may_be_a_pydantic_model(rig: Rig) -> None:
    from tools.sec_models import SecFilingArgs

    await seed_risk(rig, "ALFA")
    args = SecFilingArgs(ticker="ALFA", filing_type="10-K", year=2025, section="risk_factors")
    assert await service(rig).recall_before_call("sec_filing_search", args) is not None


async def test_only_the_asked_company_is_ever_returned(rig: Rig) -> None:
    for t in COMPANIES:
        await seed_risk(rig, t)
    sub = await service(rig).recall_before_call("sec_filing_search", {**SEC_ARGS, "ticker": "BRVO"})
    assert sub is not None
    assert {e.entity_id for e in sub.evidence} == {"BRVO"}
    assert all("Alfa" not in (e.text or "") for e in sub.evidence)


async def test_a_leaky_store_cannot_contaminate_the_substitute(rig: Rig) -> None:
    """Defence in depth: even if a search ignored the ticker filter, the service rechecks."""
    await seed_risk(rig, "ALFA")
    await seed_risk(rig, "BRVO")
    real = rig.memory.search

    async def leaky(
        query: str,
        *,
        top_k: int,
        memory_filter: MemoryFilter | None = None,
        include_embedding: bool = False,
    ) -> RecallResult:
        assert memory_filter is not None
        loose = memory_filter.model_copy(update={"ticker": None})
        return await real(query, top_k=top_k, memory_filter=loose)

    rig.memory.search = leaky  # type: ignore[method-assign]
    ltm = service(rig)
    sub = await ltm.recall_before_call("sec_filing_search", SEC_ARGS)
    assert sub is not None
    assert {e.entity_id for e in sub.evidence} == {"ALFA"}
    assert ltm.ledger.snapshot().contamination_blocked >= 1


async def test_the_call_is_not_counted_until_memory_replaces_it_and_can_be_declined(
    rig: Rig,
) -> None:
    await seed_risk(rig, "ALFA")
    ltm = service(rig)
    miss = await ltm.lookup_before_call("web_search", {"query": "x y"})
    assert miss.substitution is None
    assert ltm.ledger.snapshot().total_calls_avoided == 0
    sub = await ltm.recall_before_call("sec_filing_search", SEC_ARGS)
    assert sub is not None
    assert ltm.ledger.snapshot().total_calls_avoided == 1
    assert ltm.decline(sub) is True
    assert ltm.ledger.snapshot().total_calls_avoided == 0
    assert ltm.ledger.snapshot().records_used == ()
    assert ltm.decline(sub) is False


# ------------------------------------------------------------------ counters
async def test_ab4_is_calls_avoided_over_external_calls_made(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    ltm = service(rig)
    assert ltm.ledger.snapshot().ab4 is None  # nothing measured is not a score
    await ltm.recall_before_call("sec_filing_search", SEC_ARGS)
    await ltm.recall_before_call("sec_filing_search", SEC_ARGS)  # a second, separate call avoided
    ltm.note_external_call("financial_data_api")
    ltm.note_external_call("web_search", 3)
    snap = ltm.ledger.snapshot()
    assert snap.total_calls_avoided == 2
    assert snap.total_external_calls == 4
    assert snap.ab4 == pytest.approx(0.5)
    assert len(snap.records_used) == 1  # one record answered both


def test_a_negative_call_count_is_rejected() -> None:
    from memory.recall_counters import SubstitutionLedger

    with pytest.raises(ValueError, match="negative"):
        SubstitutionLedger().record_external_call("web_search", -1)


# ------------------------------------------------------------------ recall for the plan
async def test_plan_recall_is_entity_correct_with_provenance_for_three_entities(rig: Rig) -> None:
    for t in COMPANIES:
        await seed_risk(rig, t)
        await seed_transcript(rig, t, 2)
    ltm = service(rig)
    report = await ltm.plan_recall(profile("ALFA", "BRVO", "CHLY"))
    by_ticker: dict[str, list[str]] = {t: [] for t in COMPANIES}
    for h in report.hits:
        assert h.ticker in COMPANIES
        assert h.accession or h.source_url, "every hit names its original source"
        assert h.effective_confidence is not None
        assert h.researcher_session == SESSION
        by_ticker[h.ticker or ""].append(h.content_preview)
    for ticker, previews in by_ticker.items():
        assert previews, f"no hit for {ticker}"
        others = [w for t, (_, v) in COMPANIES.items() if t != ticker for w in v.split()]
        for text in previews:
            assert ticker in text
            assert not any(w in text for w in others)
    assert report.contamination_blocked == 0


async def test_plan_recall_skips_what_has_no_ticker_and_says_so(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    p = profile("ALFA").model_copy(
        update={
            "entities": (
                *profile("ALFA").entities,
                EntityRef(name="Cloud segment", kind=EntityKind.SEGMENT),
            )
        }
    )
    report = await service(rig).plan_recall(p)
    assert report.skipped_entities == ("Cloud segment",)
    assert any("Cloud segment" in n for n in report.notes)
    assert report.hits
    assert {h.ticker for h in report.hits} == {"ALFA"}


async def test_plan_recall_reports_when_the_asked_period_is_not_held(rig: Rig) -> None:
    from tests.unit.memory_support import period

    await seed_risk(rig, "ALFA", "FY2024")
    report = await service(rig).plan_recall(profile("ALFA", periods=(period("FY2025"),)))
    assert report.hits
    assert {h.fiscal_label for h in report.hits} == {"FY2024"}
    assert any("nothing held for FY2025" in n for n in report.notes)
