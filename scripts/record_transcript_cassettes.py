"""Record the cassettes ``tests/fixtures/earnings_transcript/`` replays (P10; Blueprint section 11).

Run **once**, with network access, ``FMP_API_KEY`` and ``SEC_CONTACT_EMAIL`` set::

    python -m scripts.record_transcript_cassettes

Each scenario runs the real :class:`~tools.earnings_transcript.EarningsTranscriptTool` with its
``sources`` restricted to the one being recorded, so a cassette holds exactly the requests an
offline test replays. Every scenario begins with the fiscal-calendar lookup (SEC's ticker file and
the company's submissions), which is therefore in each cassette.

**What is recorded, and what deliberately is not.**

* *Recorded:* SEC documents (the Exhibit 99.1 earnings release, the 10-Q MD&A, the filing index) -
  public records, already redistributed by T01's fixtures - and FMP's real HTTP 402 for the paid
  transcript endpoint.
* *Not recorded:* any earnings-call **transcript**. A transcript is copyrighted text; P10's prompt
  permits recording one only if redistribution is permitted, and for the two pages ARA-1 can read
  (an issuer's investor-relations page; a third party's site) it is not clearly permitted. The
  parser and the web source are therefore tested on invented text in the real layouts, documented
  as such in ``docs/tools/earnings_transcript.md`` (TD-050).

Two scenarios record an *absence* on purpose, because its real shape is what the error handling
must be tested against. The FMP key is checked for in every cassette and the cassette deleted if
found; the operator's contact address is replaced as in the other recordings. The script refuses
to overwrite an existing cassette (``--force`` overrides): recorded once.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from ara.config import Settings, load_budgets_config
from ara.errors import AraError
from ara.ratelimit import ProviderRateLimiter
from scripts.record_sec_cassettes import redact_contact
from tests.cassettes import CassetteMode, cassette_path, play
from tools.earnings_transcript import EarningsTranscriptTool
from tools.transcript_models import EarningsTranscriptArgs

__all__ = ["SCENARIOS", "TOOL", "Scenario", "main"]

TOOL: Final[str] = "earnings_transcript"


@dataclass(frozen=True, slots=True)
class Scenario:
    """One cassette: the single-source call whose requests it captures."""

    name: str
    why: str
    ticker: str
    quarter: str
    year: int
    source: str
    expect_error: bool = False


SCENARIOS: Final[tuple[Scenario, ...]] = (
    Scenario(
        "sec__AAPL_FY2026Q3",
        "Apple's fiscal Q3 2026 (April-June 2026): Ex-99.1 release and the 10-Q MD&A",
        "AAPL",
        "Q3",
        2026,
        "sec_filings",
    ),
    Scenario(
        "sec__NVDA_FY2026Q2",
        "NVIDIA's fiscal Q2 2026 (May-July 2025): a January fiscal year-end; release and 10-Q",
        "NVDA",
        "Q2",
        2026,
        "sec_filings",
    ),
    Scenario(
        "fmp__MSFT_FY2026Q4",
        "FMP's real answer for the paid transcript endpoint on the free plan: HTTP 402",
        "MSFT",
        "Q4",
        2026,
        "fmp",
        expect_error=True,
    ),
    Scenario(
        "sec__AAPL_FY2026Q4_unreleased",
        "a quarter that has ended but whose release and 10-K are not on file yet: a real absence",
        "AAPL",
        "Q4",
        2026,
        "sec_filings",
        expect_error=True,
    ),
)


async def _record(scenarios: Sequence[Scenario], *, force: bool) -> list[str]:
    base = Settings()
    contact = base.sec_contact_email
    if not contact:
        raise SystemExit("SEC_CONTACT_EMAIL is not set; SEC requires it and so does this script.")
    limiter = ProviderRateLimiter(load_budgets_config(base.config_dir))
    report: list[str] = []
    for scenario in scenarios:
        path = cassette_path(TOOL, scenario.name)
        if path.exists() and not force:
            report.append(f"skip   {scenario.name}: exists (recorded once; --force to redo)")
            continue
        tool = EarningsTranscriptTool.create(base, limiter=limiter)
        try:
            with play(TOOL, scenario.name, mode=CassetteMode.RECORD):
                try:
                    await tool.run(
                        EarningsTranscriptArgs.model_validate(
                            {
                                "ticker": scenario.ticker,
                                "quarter": scenario.quarter,
                                "year": scenario.year,
                                "sources": [scenario.source],
                            }
                        )
                    )
                except AraError:
                    if not scenario.expect_error:
                        raise
        finally:
            await tool.aclose()
        text, replaced = redact_contact(path.read_text(encoding="utf-8"), contact)
        if base.fmp_api_key is not None and base.fmp_api_key.get_secret_value() in text:
            path.unlink()
            raise SystemExit(f"{scenario.name}: the FMP key reached the cassette; deleted it")
        path.write_text(text, encoding="utf-8")
        interactions = json.loads(text)["interactions"]
        report.append(
            f"record {scenario.name}: {path.stat().st_size / 1024:.0f} KB, "
            f"{len(interactions)} request(s), {replaced} contact address(es) replaced - "
            f"{scenario.why}"
        )
    return report


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description="Record the earnings_transcript cassettes.")
    parser.add_argument("--force", action="store_true", help="re-record cassettes that exist")
    parser.add_argument("--only", nargs="*", help="scenario names to record (default: all)")
    options = parser.parse_args(argv)
    chosen = [s for s in SCENARIOS if not options.only or s.name in options.only]
    for line in asyncio.run(_record(chosen, force=options.force)):
        sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
