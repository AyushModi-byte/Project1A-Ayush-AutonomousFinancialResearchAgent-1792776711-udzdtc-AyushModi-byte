"""Record the cassettes ``tests/fixtures/financial_data_api/`` replays (P08; Blueprint section 11).

Run **once**, with network access, ``FMP_API_KEY`` and ``SEC_CONTACT_EMAIL`` set::

    python -m scripts.record_fin_cassettes

Each scenario runs the real :class:`~tools.financial_api.FinancialDataApiTool` against one live
provider, so a cassette holds exactly the requests the offline tests replay. One cassette per
provider, ticker and statement keeps tests composable: a parity test names the three it wants.

Two of the scenarios record a *failure* on purpose, because the failure's real shape is what the
error handling must be tested against: FMP's HTTP 402 for an unknown symbol, FMP's 401 for a bad
key, Yahoo's empty HTTP 200 for an unknown symbol, and Alpha Vantage's 200-with-a-message for the
public demo key used on a symbol other than IBM. The failure is caught *inside* the recording block,
because a block that raises writes no cassette.

The Alpha Vantage scenarios use the public ``demo`` key (valid for IBM only), so no personal key is
needed or stored. The FMP key is scrubbed from every recorded URL by the shared scrubber, and the
operator's contact address in request headers is replaced as in the SEC recordings. The script
refuses to overwrite an existing cassette (``--force`` overrides): recorded once.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from pydantic import SecretStr

from ara.config import Settings, load_budgets_config
from ara.errors import AraError
from ara.ratelimit import ProviderRateLimiter
from scripts.record_sec_cassettes import redact_contact
from tests.cassettes import CassetteMode, cassette_path, play
from tools.fin_models import FinancialDataArgs
from tools.financial_api import FinancialDataApiTool

__all__ = ["SCENARIOS", "TOOL", "Scenario", "main"]

TOOL: Final[str] = "financial_data_api"


@dataclass(frozen=True, slots=True)
class Scenario:
    """One cassette: the single-provider call whose requests it captures."""

    name: str
    why: str
    args: dict[str, Any]
    settings: dict[str, str] = field(default_factory=dict)
    expect_error: bool = False


def _call(
    provider: str, ticker: str, statement: str, period: str, years: int, **more: Any
) -> dict[str, Any]:
    return {
        "ticker": ticker,
        "statement_type": statement,
        "period": period,
        "years": years,
        "providers": [provider],
        **more,
    }


def _fmp(ticker: str, statement: str, period: str = "annual", years: int = 5) -> Scenario:
    suffix = "A" if period == "annual" else "Q"
    return Scenario(
        f"fmp__{ticker}__{statement}__{suffix}",
        f"FMP {statement} ({period}) for {ticker}",
        _call("fmp", ticker, statement, period, years),
    )


def _yahoo(ticker: str, statement: str, period: str = "annual", years: int = 5) -> Scenario:
    suffix = "A" if period == "annual" else "Q"
    return Scenario(
        f"yahoo__{ticker}__{statement}__{suffix}",
        f"Yahoo {statement} ({period}) for {ticker}",
        _call("yahoo", ticker, statement, period, years),
    )


SCENARIOS: Final[tuple[Scenario, ...]] = (
    # ---------------------------------------------------------------- FMP (primary)
    _fmp("MSFT", "income"),
    _fmp("MSFT", "income", "quarterly", 2),
    _fmp("MSFT", "balance"),
    _fmp("MSFT", "cashflow"),
    _fmp("MSFT", "ratios"),
    _fmp("AAPL", "income"),
    _fmp("AAPL", "cashflow"),
    _fmp("NVDA", "income"),
    _fmp("NVDA", "balance"),
    _fmp("PLTR", "income"),
    Scenario(
        "fmp__ZZZZ__income__A",
        "FMP's real answer for an unknown symbol: HTTP 402, not 404",
        _call("fmp", "ZZZZ", "income", "annual", 5),
        expect_error=True,
    ),
    Scenario(
        "fmp__badkey__MSFT__income__A",
        "FMP's real answer to an invalid key: HTTP 401",
        _call("fmp", "MSFT", "income", "annual", 5),
        settings={"fmp_api_key": "invalid"},
        expect_error=True,
    ),
    # ---------------------------------------------------------------- Yahoo (unofficial)
    _yahoo("MSFT", "income"),
    _yahoo("MSFT", "income", "quarterly", 5),
    _yahoo("MSFT", "balance"),
    _yahoo("MSFT", "cashflow"),
    _yahoo("MSFT", "ratios"),
    _yahoo("AAPL", "income"),
    _yahoo("NVDA", "income"),
    _yahoo("PLTR", "income"),
    Scenario(
        "yahoo__ZZZZ__income__A",
        "Yahoo's real answer for an unknown symbol: an empty HTTP 200",
        _call("yahoo", "ZZZZ", "income", "annual", 5),
        expect_error=True,
    ),
    # ---------------------------------------------------------------- SEC XBRL
    Scenario(
        "sec_xbrl__MSFT",
        "MSFT companyfacts: one download serves every statement and period",
        _call("sec_xbrl", "MSFT", "income", "annual", 5),
    ),
    # ---------------------------------------------------------------- Alpha Vantage (demo key, IBM)
    *(
        Scenario(
            f"alphavantage__IBM__{statement}__A",
            f"Alpha Vantage {statement} for IBM, via the public demo key",
            _call("alphavantage", "IBM", statement, "annual", 5),
            settings={"alphavantage_api_key": "demo"},
        )
        for statement in ("income", "balance", "cashflow")
    ),
    Scenario(
        "alphavantage__MSFT__demo",
        "Alpha Vantage's real answer to the demo key on a symbol other than IBM",
        _call("alphavantage", "MSFT", "income", "annual", 5),
        settings={"alphavantage_api_key": "demo"},
        expect_error=True,
    ),
)


async def _record(scenarios: Sequence[Scenario], *, force: bool) -> list[str]:
    """Record the scenarios in order, returning one report line per cassette."""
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
        settings = base.model_copy(
            update={name: SecretStr(value) for name, value in scenario.settings.items()}
        )
        tool = FinancialDataApiTool.create(settings, limiter=limiter)
        try:
            with play(TOOL, scenario.name, mode=CassetteMode.RECORD):
                try:
                    await tool.run(FinancialDataArgs.model_validate(scenario.args))
                except AraError:
                    if not scenario.expect_error:
                        raise
        finally:
            await tool.aclose()
        text, replaced = redact_contact(path.read_text(encoding="utf-8"), contact)
        for secret in (base.fmp_api_key,):
            if secret is not None and secret.get_secret_value() in text:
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
    parser = argparse.ArgumentParser(description="Record the financial_data_api cassettes.")
    parser.add_argument("--force", action="store_true", help="re-record cassettes that exist")
    parser.add_argument("--only", nargs="*", help="scenario names to record (default: all)")
    options = parser.parse_args(argv)
    chosen = [s for s in SCENARIOS if not options.only or s.name in options.only]
    for line in asyncio.run(_record(chosen, force=options.force)):
        sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
