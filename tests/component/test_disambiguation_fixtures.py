"""Edge-case policies over REAL recorded data (P22 acceptance).

The recent IPO is ACCV (Accelevation Holdings), a real IPO that priced on 2026-10-01: the listing
status comes from the ``company_profile`` tool run over the recorded SEC and FMP responses, not from
a hand-built object. The established company is Microsoft over its recorded responses. The company
names resolve through the real recorded SEC company-tickers table.
"""

from __future__ import annotations

from agent.edge_models import CompanyHistory, PolicyKind
from tests.component.test_company_profile_component import profile
from tests.fixtures.tools import FakeSleeper
from tests.unit.disambig_support import analysed, disambiguator
from tests.unit.query_support import ScriptedLLM, company, draft


async def test_a_real_recent_ipo_gets_registration_forms_a_short_history_flag_and_a_co3_exemption(
    fake_sleeper: FakeSleeper,
) -> None:
    _, data = await profile(fake_sleeper, "ACCV")
    history = CompanyHistory.from_listing("Accelevation Holdings", data.listing)
    assert history.status == "recent_ipo"
    assert history.has_annual_report is False

    llm = ScriptedLLM(
        draft(query_type="company_profile", entities=[company("Accelevation Holdings")])
    )
    req, analysis = await analysed("Profile Accelevation Holdings", llm)
    assert [e.ticker for e in analysis.profile.entities] == ["ACCV"]  # resolved by the real table

    record = disambiguator().decide(req, analysis, histories=[history])
    [note] = [n for n in record.policy_notes if n.kind is PolicyKind.RECENT_IPO]
    assert note.effects.prefer_forms[:2] == ("S-1", "424B4")
    assert note.effects.exempt_metrics == ("CO-3",)
    assert note.effects.max_trend_years is not None
    assert note.effects.max_trend_years < 0.5
    assert "recently" in note.disclosure
    assert "not failed" in note.disclosure
    assert record.confidence_cap == 0.7
    assert not any(n.kind is PolicyKind.PRIVATE_COMPANY for n in record.policy_notes)


async def test_an_established_company_over_its_real_profile_triggers_no_history_policy(
    fake_sleeper: FakeSleeper,
) -> None:
    _, data = await profile(fake_sleeper, "MSFT")
    history = CompanyHistory.from_listing("Microsoft", data.listing)
    assert history.status == "established"
    req, analysis = await analysed("Create a comprehensive profile of Microsoft Corporation")
    record = disambiguator().decide(req, analysis, histories=[history])
    assert record.policy_notes == ()
    assert record.confidence_cap is None


async def test_a_private_company_is_absent_from_the_real_table_and_nothing_is_fabricated() -> None:
    llm = ScriptedLLM(draft(query_type="risk", entities=[company("SpaceX", None, "private")]))
    req, analysis = await analysed("Give me a risk assessment of SpaceX.", llm)
    [space] = analysis.profile.entities
    assert space.cik is None
    assert space.ticker is None
    record = disambiguator().decide(req, analysis)
    [note] = record.policy_notes
    assert note.kind is PolicyKind.PRIVATE_COMPANY
    assert "sec_filing_search" in note.effects.exclude_tools
    assert record.report.decision == "assume"
    rendered = " ".join(note.forbidden) + note.disclosure
    assert "no 10-K, 10-Q or 8-K was or will be presented" in rendered
