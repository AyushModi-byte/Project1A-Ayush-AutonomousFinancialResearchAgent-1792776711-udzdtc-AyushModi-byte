"""Record the cassettes that ``company_profile`` (T08) tests replay.

They live in ``tests/fixtures/company_profile``.

Run **once**, with network access and ``FMP_API_KEY``/``SEC_CONTACT_EMAIL`` set::

    python -m scripts.record_profile_cassettes

Only requests that *no other cassette already holds* are recorded here:

* ``fmp_<TICKER>`` - the four FMP ``/stable`` requests the adapter makes (profile, market cap,
  shares, key executives) for MSFT, AAPL, NVDA and ACCV. ACCV listed days before recording: FMP
  answers its profile and HTTP 402 on the other three, which is the point of recording it.
* ``concept_<TICKER>`` - SEC XBRL ``dei:EntityCommonStockSharesOutstanding``. ACCV has none (404).
* ``ACCV_sec`` - ACCV's SEC submissions file (a real IPO priced 2026-10-01: no 10-K yet, a draft
  registration on 2026-06-30, an 8-K with Item 5.02 on the listing day).

The SEC ticker registry, the MSFT/AAPL/NVDA submissions and their 10-K/DEF 14A documents are the
P07 cassettes in ``tests/fixtures/sec_filing_search`` and are replayed from there, not duplicated.

The script refuses to overwrite a cassette (``--force`` overrides). The operator's contact address,
present in every recorded SEC *request*, is replaced by the shared placeholder.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
from collections.abc import Sequence
from typing import Final

from ara.config import Settings, load_budgets_config
from ara.errors import FilingNotFoundError
from ara.http import build_async_client, default_user_agent
from ara.ratelimit import ProviderRateLimiter
from scripts.record_sec_cassettes import redact_contact
from tests.cassettes import CassetteMode, cassette_path, play
from tools.profile_fmp import TOOL_NAME, FmpProfileAdapter
from tools.provider_http import ProviderGuard, ProviderHttp
from tools.sec_client import EdgarClient

__all__ = ["main"]

TICKERS: Final[tuple[str, ...]] = ("MSFT", "AAPL", "NVDA", "ACCV")
#: CIKs are given, not looked up, so no cassette here carries the 900 KB ticker file.
CIKS: Final[dict[str, str]] = {
    "MSFT": "0000789019",
    "AAPL": "0000320193",
    "NVDA": "0001045810",
    "ACCV": "0002141406",
}


async def _record(force: bool) -> list[str]:
    settings = Settings()
    contact = settings.sec_contact_email
    if not contact:
        raise SystemExit("SEC_CONTACT_EMAIL is not set; SEC requires it.")
    limiter = ProviderRateLimiter(load_budgets_config(settings.config_dir))
    edgar = EdgarClient(settings, limiter=limiter)
    report: list[str] = []
    async with build_async_client(
        settings=settings, user_agent=default_user_agent(settings), timeout_s=20.0
    ) as client:
        fmp = FmpProfileAdapter(
            ProviderHttp(
                "fmp",
                ProviderGuard("fmp", limiter=limiter),
                client,
                tool=TOOL_NAME,
                headers={"User-Agent": default_user_agent(settings)},
            ),
            settings,
        )
        jobs: list[tuple[str, object]] = []
        for ticker in TICKERS:
            jobs.append((f"fmp_{ticker}", lambda t=ticker: fmp.fetch(t)))
            jobs.append((f"concept_{ticker}", lambda t=ticker: _concept(edgar, t)))
        jobs.append(("ACCV_sec", lambda: _submissions(edgar, "ACCV")))
        try:
            for name, work in jobs:
                path = cassette_path(TOOL_NAME, name)
                if path.exists() and not force:
                    report.append(f"skip   {name}: exists")
                    continue
                with play(TOOL_NAME, name, mode=CassetteMode.RECORD):
                    await work()  # type: ignore[operator]
                text, replaced = redact_contact(path.read_text(encoding="utf-8"), contact)
                path.write_text(text, encoding="utf-8")
                report.append(
                    f"record {name}: {path.stat().st_size / 1024:.0f} KB, {replaced} replaced"
                )
        finally:
            await edgar.aclose()
    return report


async def _concept(edgar: EdgarClient, ticker: str) -> None:
    # ACCV: SEC has no such concept yet; the 404 is what is being recorded.
    with contextlib.suppress(FilingNotFoundError):
        await edgar.company_concept(
            CIKS[ticker], "EntityCommonStockSharesOutstanding", taxonomy="dei"
        )


async def _submissions(edgar: EdgarClient, ticker: str) -> None:
    await edgar.submissions(CIKS[ticker])


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description="Record the company_profile cassettes.")
    parser.add_argument("--force", action="store_true", help="re-record cassettes that exist")
    options = parser.parse_args(argv)
    for line in asyncio.run(_record(options.force)):
        sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
