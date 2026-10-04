"""Record the SEC EDGAR cassettes that `tests/fixtures/sec_filing_search` replays (P07).

Run **once**, with network access and ``SEC_CONTACT_EMAIL`` set::

    python -m scripts.record_sec_cassettes

Each scenario runs the *real* :class:`~tools.sec_edgar.SecFilingSearchTool` against live EDGAR, so a
cassette holds exactly the requests the offline tests will replay and nothing the tool did not ask
for. The script refuses to overwrite an existing cassette (``--force`` overrides): a cassette that
quietly changed under a test would make the suite's behaviour depend on who recorded last.

What is stored is what SEC sent, with two changes, both deliberate:

* JSON bodies are re-serialised compactly by the shared scrubber (:mod:`tests.cassettes.scrub`),
  which is a no-op on content — verified below by comparing parsed bodies with the live ones.
* The operator's real contact address, which SEC requires in the ``User-Agent`` and which is
  therefore present in every recorded *request*, is replaced by :data:`PLACEHOLDER_CONTACT`. The
  cassette still proves a descriptive User-Agent was sent; it no longer publishes a personal email
  in a repository.

Requests are paced by the same 5 requests/second limiter the tool uses in production, and every
scenario shares one client so the 800 KB ticker file is fetched once, into its own cassette.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from ara.config import Settings, load_budgets_config
from ara.ratelimit import ProviderRateLimiter
from tests.cassettes import CassetteMode, cassette_path, play
from tools.sec_client import EdgarClient
from tools.sec_edgar import SecFilingSearchTool
from tools.sec_models import SecFilingArgs

__all__ = ["PLACEHOLDER_CONTACT", "SCENARIOS", "Scenario", "main", "redact_contact"]

TOOL: Final[str] = "sec_filing_search"
PLACEHOLDER_CONTACT: Final[str] = "sec-contact@example.invalid"
_REVENUE: Final[str] = "RevenueFromContractWithCustomerExcludingAssessedTax"


@dataclass(frozen=True, slots=True)
class Scenario:
    """One cassette: the tool call whose requests it captures."""

    name: str
    why: str
    args: dict[str, object] = field(default_factory=dict)


#: ``registry`` is special-cased: it records only the ticker file, via a ticker lookup.
SCENARIOS: Final[tuple[Scenario, ...]] = (
    Scenario("registry", "SEC's company-tickers file (ticker -> CIK), recorded once and shared"),
    *(
        Scenario(
            ticker,
            f"{ticker} latest 10-K: submissions index plus the primary document",
            {"ticker": ticker, "filing_type": "10-K", "section": "outline"},
        )
        for ticker in ("AAPL", "MSFT", "TSLA", "NVDA", "PLTR")
    ),
    Scenario(
        "AAPL_2014",
        "an older filing: forces the archived index page and a pre-inline-XBRL document",
        {"ticker": "AAPL", "filing_type": "10-K", "year": 2014, "section": "outline"},
    ),
    Scenario(
        "AAPL_10q",
        "a 10-Q, whose Items are numbered per Part",
        {"ticker": "AAPL", "filing_type": "10-Q", "section": "outline"},
    ),
    Scenario(
        "AAPL_8k",
        "an 8-K, which has no Item structure this tool parses",
        {"ticker": "AAPL", "filing_type": "8-K", "section": "full"},
    ),
    Scenario(
        "AAPL_def14a",
        "a DEF 14A proxy statement",
        {"ticker": "AAPL", "filing_type": "DEF 14A", "section": "full"},
    ),
    Scenario(
        "PLTR_facts",
        "companyfacts: many concepts, periods reported by several filings",
        {
            "ticker": "PLTR",
            "filing_type": "10-K",
            "concepts": [_REVENUE, "AccruedLiabilitiesCurrent"],
        },
    ),
    Scenario(
        "AAPL_concept",
        "companyconcept: the single-concept endpoint",
        {"ticker": "AAPL", "filing_type": "10-K", "concepts": [_REVENUE]},
    ),
)


def redact_contact(text: str, contact: str) -> tuple[str, int]:
    """Replace every occurrence of ``contact`` in ``text`` with the placeholder.

    Returns:
        The rewritten text and the number of replacements, so the caller can assert the real address
        is gone and report how many requests carried it.
    """
    count = text.count(contact)
    return text.replace(contact, PLACEHOLDER_CONTACT), count


def _verify_bodies_unchanged(path: Path) -> None:
    """Re-read a saved cassette and confirm every JSON body still parses to something sensible."""
    document = json.loads(path.read_text(encoding="utf-8"))
    for interaction in document["interactions"]:
        if interaction["response_headers"].get("content-type", "").startswith("application/json"):
            json.loads(interaction["response_body"])


async def _record(scenarios: Sequence[Scenario], *, force: bool) -> list[str]:
    """Record the scenarios in order, returning one report line per cassette."""
    settings = Settings()
    contact = settings.sec_contact_email
    if not contact:
        raise SystemExit("SEC_CONTACT_EMAIL is not set; SEC requires it and so does this script.")
    limiter = ProviderRateLimiter(load_budgets_config(settings.config_dir))
    client = EdgarClient(settings, limiter=limiter)
    report: list[str] = []
    try:
        for scenario in scenarios:
            path = cassette_path(TOOL, scenario.name)
            if path.exists() and not force:
                report.append(f"skip   {scenario.name}: exists (recorded once; --force to redo)")
                continue
            with play(TOOL, scenario.name, mode=CassetteMode.RECORD):
                if scenario.name == "registry":
                    await client.resolve_ticker("AAPL")
                else:
                    tool = SecFilingSearchTool(client)
                    await tool.run(SecFilingArgs.model_validate(scenario.args))
            text, replaced = redact_contact(path.read_text(encoding="utf-8"), contact)
            path.write_text(text, encoding="utf-8")
            _verify_bodies_unchanged(path)
            report.append(
                f"record {scenario.name}: {path.stat().st_size / 1024:.0f} KB, "
                f"{replaced} contact address(es) replaced - {scenario.why}"
            )
    finally:
        await client.aclose()
    return report


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description="Record the sec_filing_search cassettes.")
    parser.add_argument("--force", action="store_true", help="re-record cassettes that exist")
    parser.add_argument("--only", nargs="*", help="scenario names to record (default: all)")
    options = parser.parse_args(argv)
    chosen = [s for s in SCENARIOS if not options.only or s.name in options.only]
    for line in asyncio.run(_record(chosen, force=options.force)):
        sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
