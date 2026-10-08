"""Historical-context hook over verified facts only (P22; PRD §15, Error Audit E3)."""

from __future__ import annotations

import yaml

from agent.disambig_config import load_reference_facts
from agent.historical_context import historical_context
from ara.config import project_root

FACTS = load_reference_facts()


def test_every_fact_has_an_https_source_a_verification_date_and_an_audit_reference() -> None:
    assert FACTS.facts
    for fact in FACTS.facts:
        assert fact.source_url.startswith("https://")
        assert fact.verified_on.year >= 2026
        assert fact.audit_ref == "E3"


def test_the_facts_agree_with_the_error_audit_corrections() -> None:
    """The audit registry holds the same dates as data (E3); the two must not drift apart."""
    raw = yaml.safe_load(
        (project_root() / "config" / "error_audit_corrections.yaml").read_text("utf-8")
    )
    e3 = next(c for c in raw["corrections"] if c["id"] == "E3")
    text = yaml.safe_dump(e3)
    assert "2009" in text
    assert "2010-07-21" in text
    assert FACTS.get("scap_results_2009").event_date.year == 2009
    assert FACTS.get("dodd_frank_enacted_2010").event_date.isoformat() == "2010-07-21"


def test_scap_is_not_placed_after_dodd_frank() -> None:
    """E3's error: the source put SCAP in 2007 and after Dodd-Frank; the facts order it right."""
    assert (
        FACTS.get("scap_results_2009").event_date < FACTS.get("dodd_frank_enacted_2010").event_date
    )


def test_the_year_of_the_event_is_described_as_such_with_its_source() -> None:
    context = historical_context("What happened in the 2009 bank stress tests?", FACTS)
    assert context is not None
    assert context.year == 2009
    scap = next(s for s in context.statements if "Supervisory Capital Assessment" in s)
    assert "7 May 2009" in scap
    assert "the year of this event" in scap
    assert "federalreserve.gov" in scap
    assert context.unverified is None


def test_a_later_year_is_described_as_after_the_event() -> None:
    context = historical_context("bank stress tests in 2015", FACTS)
    assert context is not None
    assert all("is after this event" in s for s in context.statements)
    assert context.fact_ids == ("scap_results_2009", "dodd_frank_enacted_2010")


def test_a_year_before_every_fact_is_called_unverified_not_filled_in() -> None:
    """2007: the source's example. Nothing may be asserted about a programme that year."""
    context = historical_context("bank stress tests in 2007", FACTS)
    assert context is not None
    assert context.unverified is not None
    assert "No verified fact covers 2007" in context.unverified
    assert "Nothing is asserted about earlier programmes" in context.unverified
    spoken = " ".join(context.statements) + context.unverified
    for forbidden in ("EBA", "European Banking Authority", "CEBS", "Europe"):
        assert forbidden not in spoken


def test_no_topic_or_no_year_means_no_context() -> None:
    assert historical_context("What's happening with the banks?", FACTS) is None
    assert historical_context("Tell me about bank stress tests", FACTS) is None
    assert historical_context("Revenue was 2009 million", FACTS) is None  # no topic


def test_a_money_amount_is_not_a_year() -> None:
    assert historical_context("stress tests costing $2009 million", FACTS) is None


def test_curly_apostrophes_do_not_hide_the_topic() -> None:
    assert historical_context(f"The Dodd{chr(0x2019)}s stress tests of 2012", FACTS) is not None
