"""Deterministic entity resolution against the REAL SEC company-tickers table (P21; PRD §14)."""

from __future__ import annotations

import pytest

from agent.entity_resolver import Registrant, TickerTable, core_tokens, validate_proposal
from agent.query_models import FlagCode, ProposedEntity
from ara.models.enums import EntityKind
from tests.unit.query_support import config, table

SUFFIXES = frozenset(config().legal_suffixes)


def proposal(
    name: str, ticker: str | None = None, kind: EntityKind = EntityKind.COMPANY
) -> ProposedEntity:
    return ProposedEntity(name=name, kind=kind, ticker=ticker)


# ---------------------------------------------------------------------------- core names
@pytest.mark.parametrize(
    ("name", "core"),
    [
        ("AMAZON COM INC", ("amazon",)),
        ("Apple Inc.", ("apple",)),
        ("Apple Inc.'s", ("apple",)),
        ("WELLS FARGO & COMPANY/MN", ("wells", "fargo")),
        ("BANK OF AMERICA CORP /DE/", ("bank", "of", "america")),
        ("Alibaba Group Holding Ltd", ("alibaba",)),
        ("COCA COLA CO", ("coca", "cola")),
        ("Coca-Cola", ("coca", "cola")),
        ("Inc", ("inc",)),  # a name made only of suffixes keeps its first word
        ("", ()),
    ],
)
def test_core_tokens_strip_trailing_legal_suffixes_only(name: str, core: tuple[str, ...]) -> None:
    assert core_tokens(name, SUFFIXES) == core


# ---------------------------------------------------------------------------- name matching
@pytest.mark.parametrize(
    ("text", "ticker", "cik", "how"),
    [
        ("Microsoft", "MSFT", "0000789019", "exact"),
        ("Microsoft Corporation", "MSFT", "0000789019", "exact"),
        ("MICROSOFT CORP", "MSFT", "0000789019", "exact"),
        ("Apple", "AAPL", "0000320193", "exact"),
        ("Apple Inc.", "AAPL", "0000320193", "exact"),
        ("NVIDIA Corporation", "NVDA", "0001045810", "exact"),
        ("Amazon", "AMZN", "0001018724", "exact"),
        ("Amazon.com, Inc.", "AMZN", "0001018724", "exact"),
        ("Google", "GOOGL", "0001652044", "alias"),
        ("Alphabet", "GOOGL", "0001652044", "exact"),
        ("Facebook", "META", "0001326801", "alias"),
        ("Palantir", "PLTR", None, "prefix"),
    ],
)
def test_names_resolve_to_the_table_identifiers(
    text: str, ticker: str, cik: str | None, how: str
) -> None:
    match = table().match_name(text)
    assert match.resolution == how
    assert match.registrant is not None
    assert match.registrant.primary_ticker == ticker
    if cik:
        assert match.registrant.cik == cik


def test_apple_does_not_match_apple_hospitality() -> None:
    """The exact core name wins over every longer registrant that merely starts with it."""
    assert table().match_name("Apple").registrant.primary_ticker == "AAPL"  # type: ignore[union-attr]


def test_a_name_shared_by_two_registrants_is_ambiguous_and_lists_both() -> None:
    match = table().match_name("Target")
    assert match.resolution == "ambiguous"
    assert match.registrant is None
    assert len(match.candidates) >= 2


@pytest.mark.parametrize("text", ["SpaceX", "Stripe", "Volkswagen", "Samsung Electronics", ""])
def test_a_company_the_table_lacks_is_unresolved_never_guessed(text: str) -> None:
    match = table().match_name(text)
    assert match.resolution == "unresolved"
    assert match.registrant is None


def test_a_short_single_word_never_prefix_matches() -> None:
    """'App' is the start of many names; below four letters a prefix is not evidence."""
    assert table().match_name("App").resolution == "unresolved"


def test_ticker_lookup_is_case_insensitive_and_exact() -> None:
    assert table().by_ticker("msft") is not None
    assert table().by_ticker(" MSFT ") is not None
    assert table().by_ticker("MSF") is None
    assert table().by_ticker("") is None


def test_every_registrant_keeps_all_its_tickers() -> None:
    att = table().by_ticker("T")
    assert att is not None
    assert {"T", "TBB"} <= set(att.tickers)


def test_primary_ticker_skips_preferred_shares() -> None:
    assert Registrant("0000000001", "X", ("X-PA", "X", "XB")).primary_ticker == "X"
    assert Registrant("0000000001", "X", ("BRK-A", "BRK-B")).primary_ticker == "BRK-A"


# ---------------------------------------------------------------------------- proposals
def test_a_confirmed_proposal_carries_table_identifiers_not_the_models() -> None:
    resolved, flags = validate_proposal(proposal("Microsoft Corporation", "MSFT"), table())
    assert resolved.resolution == "exact"
    assert (resolved.entity.ticker, resolved.entity.cik) == ("MSFT", "0000789019")
    assert resolved.entity.name == "MICROSOFT CORP"
    assert resolved.entity.confidence == 1.0
    assert flags == []


def test_a_prefix_match_is_less_confident() -> None:
    resolved, _ = validate_proposal(proposal("Palantir"), table())
    assert resolved.resolution == "prefix"
    assert resolved.entity.confidence == pytest.approx(0.8)
    assert resolved.entity.ticker == "PLTR"


def test_an_alias_match_is_slightly_less_confident_than_exact() -> None:
    resolved, _ = validate_proposal(proposal("Google"), table())
    assert resolved.resolution == "alias"
    assert resolved.entity.confidence == pytest.approx(0.95)
    assert resolved.entity.aliases == ("Google",)


def test_a_model_ticker_that_belongs_to_another_company_loses_to_the_name() -> None:
    resolved, flags = validate_proposal(proposal("Microsoft", "AAPL"), table())
    assert resolved.entity.ticker == "MSFT"
    assert [code for code, _ in flags] == [FlagCode.TICKER_HINT_CONFLICT]


def test_a_model_ticker_that_does_not_exist_is_discarded() -> None:
    resolved, flags = validate_proposal(proposal("Apple Inc", "ZZZZ"), table())
    assert resolved.entity.ticker == "AAPL"
    assert [code for code, _ in flags] == [FlagCode.TICKER_HINT_REJECTED]


def test_a_stated_ticker_the_table_confirms_is_kept_over_the_registrants_first_symbol() -> None:
    resolved, flags = validate_proposal(proposal("AT&T", "T"), table())
    assert resolved.entity.ticker == "T"
    assert flags == []


def test_a_ticker_alone_can_resolve_a_name_the_table_does_not_know_only_if_they_share_a_word() -> (
    None
):
    resolved, flags = validate_proposal(proposal("Alphabet Inc Class A", "GOOGL"), table())
    assert resolved.resolution == "ticker_hint"
    assert resolved.entity.confidence == pytest.approx(0.7)
    assert resolved.entity.ticker == "GOOGL"
    assert flags == []


def test_an_unrelated_ticker_does_not_rescue_an_unknown_name() -> None:
    resolved, flags = validate_proposal(proposal("SpaceX", "AAPL"), table())
    assert resolved.resolution == "unresolved"
    assert resolved.entity.ticker is None
    assert resolved.entity.cik is None
    assert {code for code, _ in flags} == {
        FlagCode.TICKER_HINT_REJECTED,
        FlagCode.ENTITY_UNRESOLVED,
    }


def test_an_unresolved_company_has_zero_confidence_and_no_identifier() -> None:
    resolved, flags = validate_proposal(
        ProposedEntity(name="SpaceX", kind=EntityKind.COMPANY, listing_hint="private"), table()
    )
    assert resolved.entity.confidence == 0.0
    assert resolved.listing_hint == "private"
    assert flags[0][0] is FlagCode.ENTITY_UNRESOLVED
    assert "private, foreign-listed or unknown" in flags[0][1]


def test_an_ambiguous_company_is_flagged_with_its_candidates() -> None:
    resolved, flags = validate_proposal(proposal("Target"), table())
    assert resolved.resolution == "ambiguous"
    assert resolved.entity.confidence == pytest.approx(0.3)
    assert len(resolved.candidates) >= 2
    assert flags[0][0] is FlagCode.ENTITY_AMBIGUOUS


@pytest.mark.parametrize(
    "kind", [EntityKind.SECTOR, EntityKind.SEGMENT, EntityKind.INDEX, EntityKind.PERSON]
)
def test_non_company_kinds_pass_through_without_identifiers(kind: EntityKind) -> None:
    resolved, flags = validate_proposal(proposal("Anything", None, kind), table())
    assert resolved.resolution == "n/a"
    assert resolved.entity.ticker is None
    assert resolved.entity.cik is None
    assert flags == []


def test_the_table_can_be_built_from_a_tiny_mapping() -> None:
    from tools.sec_index import CompanyRef

    tiny = TickerTable({"ZZ": CompanyRef(ticker="ZZ", cik="0000000009", name="ZED CORP")}, config())
    assert tiny.match_name("Zed").registrant.primary_ticker == "ZZ"  # type: ignore[union-attr]
    assert tiny.has_core(("zed",))
    assert not tiny.has_core(("apple",))


def test_a_short_first_word_is_not_enough_evidence_for_a_prefix_match() -> None:
    """'Zed' is the first word of exactly one registrant, but three letters are too few to trust."""
    from tools.sec_index import CompanyRef

    tiny = TickerTable(
        {
            "ZB": CompanyRef(ticker="ZB", cik="0000000009", name="ZED BIOTECH CORP"),
            "ZEDB": CompanyRef(ticker="ZEDB", cik="0000000010", name="ZEDBIO HOLDINGS INC"),
        },
        config(),
    )
    assert tiny.match_name("Zed").resolution == "unresolved"
    assert tiny.match_name("Zedbio").registrant is not None  # exact
    longer = TickerTable(
        {"ZB": CompanyRef(ticker="ZB", cik="0000000009", name="ZEDBIO BIOTECH CORP")}, config()
    )
    assert longer.match_name("Zedbio").resolution == "prefix"
