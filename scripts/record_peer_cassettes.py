"""Record the cassettes that ``peer_comparison`` (T09) tests replay.

They live in ``tests/fixtures/peer_comparison``.

Run **once**, with network access, ``FMP_API_KEY`` and ``SEC_CONTACT_EMAIL`` set::

    python -m scripts.record_peer_cassettes

Only requests that **no existing cassette already holds** are recorded. Each scenario runs the real
code under a transport that first tries the cassettes of earlier prompts (SEC ticker registry,
filings and submissions from P07; the company-profile FMP and XBRL responses from P12; T04's FMP
statements from P08) and only reaches the network for what they lack:

* ``selection_MSFT`` - FMP's peer list and batch market caps for Microsoft, and the SEC submissions
  of each candidate (their SIC codes). FMP's free plan returns batch market caps for only a few
  large symbols - recorded as it answered.
* ``matrix_MSFT`` - Microsoft against Alphabet and Apple (caller-named, so FMP serves all three):
  the FMP income and ratio statements and the SEC submissions the run asks for. Their fiscal years
  end in June, December and September, so the recording is the fiscal-misalignment case.
* ``segment_cloud`` - the 10-K of Amazon and of Alphabet (Microsoft's is T01's), for AWS, Azure and
  Google Cloud segment comparison.

The script refuses to overwrite a cassette (``--force`` overrides). The operator's contact address,
present in every recorded SEC *request*, is replaced by the shared placeholder.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Final
from unittest.mock import patch

import httpx

from ara.clock import SystemClock
from ara.config import Settings, load_budgets_config
from ara.ratelimit import ProviderRateLimiter
from scripts.record_sec_cassettes import redact_contact
from tests.cassettes import Cassette, CassetteMissError, CassetteMode, cassette_path, fixtures_root
from tools.peer_choose import choose_peers
from tools.peer_comparison import PeerComparisonTool
from tools.peer_models import PeerComparisonArgs, SubjectInfo
from tools.profile_models import Origin, SicInfo, Sourced

__all__ = ["SCENARIOS", "main"]

TOOL: Final[str] = "peer_comparison"
EARLIER: Final[tuple[str, ...]] = ("sec_filing_search", "company_profile", "financial_data_api")


def _earlier() -> list[Cassette]:
    found: list[Cassette] = []
    for directory in EARLIER:
        for path in sorted((fixtures_root() / directory).glob("*.json")):
            found.append(Cassette(directory, path.stem, mode=CassetteMode.REPLAY))
    return found


@contextmanager
def hybrid(new: Cassette) -> Iterator[None]:
    """Answer from earlier cassettes where one holds the request, else go live and capture it."""
    earlier = _earlier()
    original = httpx.AsyncHTTPTransport.handle_async_request

    async def handler(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        for cassette in earlier:
            try:
                return cassette.match(request)
            except CassetteMissError:
                continue
        response = await original(self, request)
        await response.aread()
        new.capture(request, response)
        return response

    with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", handler):
        yield


Scenario = Callable[[PeerComparisonTool], Awaitable[object]]


async def _selection(tool: PeerComparisonTool) -> object:
    """FMP's peer list, batch caps and each candidate's SEC submissions; no statements."""
    subject = SubjectInfo(
        ticker="MSFT",
        name="MICROSOFT CORP",
        cik="0000789019",
        sic=SicInfo(code="7372", description="Services-Prepackaged Software"),
        market_cap=Sourced[float](
            value=3.9e12,
            origin=Origin(
                source="fmp", as_of=SystemClock().now().date(), retrieved_at=SystemClock().now()
            ),
        ),
        industry="Software - Infrastructure",
        fiscal_year_end="0630",
    )
    return await choose_peers(
        subject,
        num_peers=3,
        user_peers=None,
        fmp=tool._fmp,
        sec=tool._edgar,
        proposer=None,
        policy=tool._policy,
        now=SystemClock().now(),
    )


async def _matrix(tool: PeerComparisonTool) -> object:
    return await tool.run(
        PeerComparisonArgs.model_validate(
            {
                "ticker": "MSFT",
                "peers": ["GOOGL", "AAPL"],
                "metrics": ["Revenue", "NetIncome", "OperatingMargin", "NetMargin"],
            }
        )
    )


async def _segment(tool: PeerComparisonTool) -> object:
    return await tool.run(
        PeerComparisonArgs.model_validate(
            {"mode": "segment", "segment_group": "cloud_infrastructure"}
        )
    )


SCENARIOS: Final[dict[str, Scenario]] = {
    "selection_MSFT": _selection,
    "matrix_MSFT": _matrix,
    "segment_cloud": _segment,
}


async def _record(names: Sequence[str], *, force: bool) -> list[str]:
    settings = Settings()
    contact = settings.sec_contact_email
    if not contact:
        raise SystemExit("SEC_CONTACT_EMAIL is not set; SEC requires it.")
    limiter = ProviderRateLimiter(load_budgets_config(settings.config_dir))
    report: list[str] = []
    for name in names:
        path: Path = cassette_path(TOOL, name)
        if path.exists() and not force:
            report.append(f"skip   {name}: exists")
            continue
        tool = PeerComparisonTool.create(settings, limiter=limiter, clock=SystemClock())
        new = Cassette(TOOL, name, mode=CassetteMode.RECORD)
        try:
            with new, hybrid(new):
                await SCENARIOS[name](tool)
        finally:
            await tool.aclose()
        text, replaced = redact_contact(path.read_text(encoding="utf-8"), contact)
        path.write_text(text, encoding="utf-8")
        report.append(f"record {name}: {path.stat().st_size / 1024:.0f} KB, {replaced} replaced")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description="Record the peer_comparison cassettes.")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--only", nargs="*", choices=sorted(SCENARIOS))
    options = parser.parse_args(argv)
    for line in asyncio.run(_record(options.only or list(SCENARIOS), force=options.force)):
        sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
