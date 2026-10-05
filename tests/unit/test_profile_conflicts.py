"""Conflict detection for ``company_profile``: what is, and is not, a disagreement (P12)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from tools.profile_conflicts import (
    address_conflict,
    company_names_agree,
    executive_conflicts,
    person_key,
    roles_of,
    same_exchange,
)
from tools.profile_models import Address, Conflict, Executive, Origin

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)


def roles_only(found: list[Conflict]) -> list[Conflict]:
    return [c for c in found if c.kind == "executive_role"]


def person(
    name: str, title: str, source: str = "fmp", as_of: date = date(2026, 10, 6)
) -> Executive:
    return Executive(
        name=name,
        title=title,
        origin=Origin(source=source, as_of=as_of, url="https://x.example", retrieved_at=NOW),  # type: ignore[arg-type]
    )


# ================================================================================ names, venues
@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("MICROSOFT CORP", "Microsoft Corporation"),
        ("Apple Inc.", "APPLE INC"),
        ("NVIDIA CORP", "NVIDIA Corporation"),
        ("The Walt Disney Company", "WALT DISNEY CO"),
        ("Alphabet Inc.", "Alphabet, Inc"),
    ],
)
def test_names_that_differ_only_in_case_punctuation_or_suffix_agree(a: str, b: str) -> None:
    assert company_names_agree(a, b)


@pytest.mark.parametrize(
    ("a", "b"),
    [("Apple Inc.", "Apple Hospitality REIT"), ("Meta Platforms", "Facebook Holdings"), ("X", "")],
)
def test_genuinely_different_names_do_not_agree(a: str, b: str) -> None:
    assert not company_names_agree(a, b)


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("Nasdaq", "NASDAQ", True),
        ("NYSE", "NYSE", True),
        ("Nasdaq", "NASDAQ Global Select", True),
        ("NYSE", "Nasdaq", False),
        ("NYSE", "NYSE American", True),  # same first word: a venue family, not a different market
    ],
)
def test_exchange_labels_compare_by_venue(a: str, b: str, same: bool) -> None:
    assert same_exchange(a, b) is same


# ======================================================================================== people
@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Timothy D. Cook", "Tim Cook"),
        ("Katherine L. Adams", "Kate Adams"),
        ("Jen-Hsun Huang", "Jen Hsun Huang"),
        ("Bradford L. Smith", "Brad Smith"),
        ("Satya Nadella", "SATYA NADELLA"),
        ("Robert Iger Jr.", "Bob Iger"),
    ],
)
def test_the_same_person_matches_across_nicknames_and_initials(a: str, b: str) -> None:
    assert person_key(a) == person_key(b)


def test_different_people_with_one_surname_stay_apart() -> None:
    assert person_key("Tim Cook") != person_key("Jane Cook")


def test_a_one_word_name_has_a_key_not_an_exception() -> None:
    assert person_key("Cher") == ("cher", "")
    assert person_key("") == ("", "")


# ========================================================================================= roles
@pytest.mark.parametrize(
    ("title", "roles"),
    [
        ("Chairman and Chief Executive Officer", {"CEO", "CHAIR"}),
        ("Chairman & Chief Executive Officer", {"CEO", "CHAIR"}),
        ("Co-Founder, CEO & Director", {"CEO"}),
        ("Chief Executive Officer & Director", {"CEO"}),
        ("President and Chief Executive Officer", {"CEO", "PRESIDENT"}),
        ("Executive Vice President and Chief Financial Officer", {"CFO"}),
        ("Senior VP & Chief Operating Officer", {"COO"}),
        ("Vice Chair and President", {"PRESIDENT"}),
        ("President & Vice Chairman", {"PRESIDENT"}),
        ("Executive Chairman of the Board", {"CHAIR"}),
        ("Senior Vice President, Chief Financial Officer", {"CFO"}),
        ("Vice President of Investor Relations", set()),
        ("Senior Vice President of Software Engineering", set()),
        ("Executive Vice President and General Counsel", set()),
    ],
)
def test_core_roles_are_read_from_titles(title: str, roles: set[str]) -> None:
    assert roles_of(title) == frozenset(roles)


@pytest.mark.parametrize(
    "title",
    [
        "Chief Executive Officer, Microsoft Commercial Business",
        "Chief Executive Officer - Americas",
        "Chief Executive Officer of Cloud Services",
    ],
)
def test_a_unit_ceo_is_not_the_companys_ceo(title: str) -> None:
    assert "CEO" not in roles_of(title)


# =================================================================================== executives
def test_different_ceos_in_two_dated_sources_are_a_high_severity_conflict() -> None:
    found = executive_conflicts(
        [
            person("Tim Cook", "Chief Executive Officer", "sec_def14a", date(2026, 1, 8)),
            person("John Ternus", "Chief Executive Officer & Director", "fmp"),
        ]
    )
    [conflict] = roles_only(found)
    assert conflict.field == "executive:CEO"
    assert conflict.severity == "high"
    assert conflict.kind == "executive_role"
    assert {v.origin.source: v.origin.as_of for v in conflict.values} == {
        "fmp": date(2026, 10, 6),
        "sec_def14a": date(2026, 1, 8),
    }
    assert "neither is preferred" in conflict.explanation


def test_the_same_ceo_under_different_wording_is_not_a_conflict() -> None:
    assert not executive_conflicts(
        [
            person("Satya Nadella", "Chairman and Chief Executive Officer", "sec_10k"),
            person("Satya Nadella", "Chairman & Chief Executive Officer", "fmp"),
        ]
    )


def test_a_nickname_with_a_different_initial_is_still_the_same_person() -> None:
    """Bob/Robert, Bill/William: the nicknames whose first letter differs are mapped."""
    assert person_key("Bob Iger") == person_key("Robert Iger")
    assert person_key("Bill Gates") == person_key("William H. Gates")
    assert person_key("Chuck Robbins") == person_key("Charles Robbins")


def test_a_nickname_is_not_a_different_ceo() -> None:
    assert not executive_conflicts(
        [
            person("Timothy D. Cook", "Chief Executive Officer", "sec_def14a"),
            person("Tim Cook", "CEO", "fmp"),
        ]
    )


def test_silence_about_a_role_is_not_disagreement() -> None:
    """A source that lists no CEO says nothing about who the CEO is."""
    assert not roles_only(
        executive_conflicts(
            [
                person("Kate Adams", "Senior Vice President, General Counsel", "sec_def14a"),
                person("John Ternus", "Chief Executive Officer", "fmp"),
            ]
        )
    )


@pytest.mark.parametrize(
    ("role", "title", "severity"),
    [
        ("CFO", "Chief Financial Officer", "high"),
        ("COO", "Chief Operating Officer", "medium"),
        ("PRESIDENT", "President", "medium"),
        ("CHAIR", "Chairman of the Board", "medium"),
    ],
)
def test_severity_follows_the_role(role: str, title: str, severity: str) -> None:
    [conflict] = roles_only(
        executive_conflicts(
            [person("Ann Alpha", title, "sec_10k"), person("Carl Gamma", title, "fmp")]
        )
    )
    assert conflict.field == f"executive:{role}"
    assert conflict.severity == severity


def test_co_holders_are_compared_as_sets() -> None:
    assert not executive_conflicts(
        [
            person("Ann Alpha", "Co-President", "sec_10k"),
            person("Bob Beta", "Co-President", "sec_10k"),
            person("Bob Beta", "President", "fmp"),
            person("Ann Alpha", "President", "fmp"),
        ]
    )
    [conflict] = roles_only(
        executive_conflicts(
            [
                person("Ann Alpha", "Co-President", "sec_10k"),
                person("Bob Beta", "Co-President", "sec_10k"),
                person("Ann Alpha", "President", "fmp"),
            ]
        )
    )
    assert conflict.field == "executive:PRESIDENT"


def test_an_officer_the_filing_lists_and_the_vendor_omits_is_a_low_membership_flag() -> None:
    [flag] = executive_conflicts(
        [
            person("Amy Coleman", "EVP and Chief Human Resources Officer", "sec_10k"),
            person("Satya Nadella", "Chairman and Chief Executive Officer", "sec_10k"),
            person("Satya Nadella", "Chairman & CEO", "fmp"),
        ]
    )
    assert flag.kind == "executive_membership"
    assert flag.severity == "low"
    assert "not among the 1 people FMP lists" in flag.values[1].value


def test_vendor_only_people_are_not_flagged_the_vendor_lists_more_than_officers() -> None:
    assert not executive_conflicts(
        [
            person("Satya Nadella", "Chairman and Chief Executive Officer", "sec_10k"),
            person("Satya Nadella", "Chairman & CEO", "fmp"),
            person("Jonathan Neilson", "Vice President of Investor Relations", "fmp"),
        ]
    )


def test_with_no_vendor_list_there_is_nothing_to_compare_membership_against() -> None:
    assert executive_conflicts([person("Amy Coleman", "EVP and CHRO", "sec_10k")]) == []


def test_no_executives_no_conflicts() -> None:
    assert executive_conflicts([]) == []


# ======================================================================================= address
def addr(city: str | None, state: str | None) -> Address:
    return Address(city=city, state=state)


@pytest.mark.parametrize(
    ("sec", "fmp", "conflict"),
    [
        (addr("Redmond", "WA"), addr("REDMOND", "WA"), False),
        (addr("Redmond", "WA"), addr("Seattle", "WA"), True),
        (addr("Cupertino", "CA"), addr("Cupertino", "TX"), True),
        (addr("Cupertino", None), addr("Cupertino", "CA"), False),
        (addr(None, None), addr("Cupertino", "CA"), False),
    ],
)
def test_addresses_conflict_only_on_a_different_city_or_state(
    sec: Address, fmp: Address, conflict: bool
) -> None:
    assert address_conflict(sec, fmp) is conflict
