"""The assumed reading's companies reach the run's entities (P47)."""

from __future__ import annotations

from ara.models.enums import EntityKind
from graph.nodes_front import _chosen_entities
from tests.unit.disambig_support import AMAZON, BANKS, analysed, disambiguator


async def test_an_assumed_bank_reading_supplies_the_six_companies() -> None:
    req, analysis = await analysed(BANKS)
    record = disambiguator().decide(req, analysis)
    assert all(e.kind is not EntityKind.COMPANY for e in analysis.profile.entities)
    chosen = _chosen_entities(record, analysis.profile.entities)
    assert chosen is not None
    assert [e.ticker for e in chosen] == ["JPM", "BAC", "C", "WFC", "GS", "MS"]
    assert all(e.cik for e in chosen)


async def test_a_named_company_is_left_as_the_request_named_it() -> None:
    req, analysis = await analysed(AMAZON)
    record = disambiguator().decide(req, analysis)
    assert _chosen_entities(record, analysis.profile.entities) is None
