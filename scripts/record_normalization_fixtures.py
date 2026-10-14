"""Record the one real fiscal-calendar fixture P27's golden tests lack: an April-March filer.

Apple (September), Microsoft (June) and NVIDIA (January) already have recorded SEC submissions in
``tests/fixtures/sec_filing_search``. None of the five recorded there ends its year in March, and
the temporal engine promises April-March support (PRD section 36), so this fetches Take-Two
Interactive's submissions index (``fiscalYearEnd`` = ``0331``) and keeps only what a calendar test
needs: the header fields and the ``reportDate`` / ``filingDate`` of recent 10-K and 10-Q filings.

Live (one SEC request, paced like production): ``python scripts/record_normalization_fixtures.py``.
The fixture is real SEC data with its source URL and retrieval date, never typed in by hand.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import httpx

from ara.config import Settings
from ara.http import default_user_agent

__all__ = ["main", "trim_submissions"]

TICKER: Final[str] = "TTWO"
CIK: Final[str] = "0000946581"
URL: Final[str] = f"https://data.sec.gov/submissions/CIK{CIK}.json"
OUT: Final[Path] = Path("tests/fixtures/normalization/ttwo_submissions.json")
_FORMS: Final[frozenset[str]] = frozenset({"10-K", "10-Q"})


def trim_submissions(body: dict[str, Any], *, retrieved_at: datetime) -> dict[str, Any]:
    """Keep the header and the dated periodic filings of an SEC submissions document."""
    recent = body["filings"]["recent"]
    rows = [
        {"form": form, "reportDate": report, "filingDate": filed, "accessionNumber": acc}
        for form, report, filed, acc in zip(
            recent["form"],
            recent["reportDate"],
            recent["filingDate"],
            recent["accessionNumber"],
            strict=True,
        )
        if form in _FORMS and report
    ]
    return {
        "source_url": URL,
        "retrieved_at": retrieved_at.isoformat(),
        "cik": body["cik"],
        "name": body["name"],
        "tickers": body["tickers"],
        "sic": body["sic"],
        "fiscalYearEnd": body["fiscalYearEnd"],
        "periodic_filings": rows[:12],
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Fetch the submissions index and write the trimmed fixture."""
    del argv
    response = httpx.get(URL, headers={"User-Agent": default_user_agent(Settings())}, timeout=30.0)
    response.raise_for_status()
    fixture = trim_submissions(response.json(), retrieved_at=datetime.now(UTC))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote {OUT} ({len(fixture['periodic_filings'])} filings, FYE {fixture['fiscalYearEnd']})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
