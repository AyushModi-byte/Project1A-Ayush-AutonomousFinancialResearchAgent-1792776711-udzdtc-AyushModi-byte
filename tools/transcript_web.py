"""A verbatim transcript from an issuer's own published page (P10 req. 4b).

The company wrote the call and publishes it for investors on its own site; ARA-1 reads that page
only where a person has reviewed it and listed it in ``config/transcript_sources.yaml`` (scoped to
one ticker, with URL templates), and only through :class:`~tools.web_fetch.PageFetcher`, which
reads and obeys the origin's robots.txt on every request, caps size and time, and meters the call.
Nothing here searches the web for transcripts: a third party's commercial transcript is not ours
to copy (the review-needed list in the config records why each was passed over).

**The page must be the quarter that was asked for.** A transcript for the wrong quarter, retrieved
confidently, is worse than none - it is exactly the "fiscal-quarter mismatch" Blueprint §6 lists.
So a fetched page is accepted only if

* its title or opening text names the requested fiscal year **and** quarter (``Fiscal Year 2026
  Fourth Quarter``, ``Q4 FY26``, ...), and
* if it states a date, that date falls after the quarter ended and within
  :data:`CALL_WINDOW_DAYS`.

Otherwise it is *rejected* with the reason, and the chain moves on. A page that parses to no
speakers is rejected too (:func:`~tools.transcript_parse.parse_transcript`).
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Final

from ara.errors import FilingNotFoundError
from ara.fiscal import SLACK_DAYS, FiscalQuarter
from tools.search_tiers import PublisherTiering
from tools.transcript_parse import RawTranscript
from tools.transcript_rights import TranscriptSources, WebAllow
from tools.web_fetch import FetchedPage, PageFetcher

__all__ = ["CALL_WINDOW_DAYS", "TOOL_NAME", "IssuerPageSource", "matches_quarter"]

TOOL_NAME: Final[str] = "earnings_transcript"
#: A call follows its quarter by days to weeks; a page dated beyond this is another quarter's.
CALL_WINDOW_DAYS: Final[int] = 100
_ORDINAL: Final[dict[int, str]] = {1: "first", 2: "second", 3: "third", 4: "fourth"}
_DATE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(\d{1,2}),\s+(\d{4})\b"
)
_HEADER_CHARS: Final[int] = 1500


def _year_patterns(fiscal_year: int) -> str:
    short = f"{fiscal_year % 100:02d}"
    return rf"(?:fiscal(?:\s+year)?\s*(?:{fiscal_year}|{short})|FY\s?(?:{fiscal_year}|{short}))"


def matches_quarter(header: str, fiscal_year: int, quarter: int) -> bool:
    """Return True when ``header`` names this fiscal year and quarter.

    Accepts the shapes real pages use: ``Fiscal Year 2026 Fourth Quarter``, ``FY26 Q4``,
    ``Q4 fiscal 2026``, ``fourth quarter of fiscal 2026``. A year without a quarter never matches.
    """
    year = _year_patterns(fiscal_year)
    ordinal = _ORDINAL[quarter]
    forms = (
        rf"{year}.{{0,30}}\b{ordinal}\s+quarter",
        rf"\b{ordinal}\s+quarter.{{0,30}}{year}",
        rf"\bQ{quarter}\b.{{0,15}}{year}",
        rf"{year}.{{0,15}}\bQ{quarter}\b",
    )
    return any(re.search(form, header, re.IGNORECASE) for form in forms)


def _first_date(text: str) -> date | None:
    match = _DATE.search(text)
    if match is None:
        return None
    try:
        return datetime.strptime(" ".join(match.groups()), "%B %d %Y").date()
    except ValueError:
        return None


class IssuerPageSource:
    """Fetches an issuer's published transcript page for a fiscal quarter.

    Args:
        fetcher: The page fetcher (robots.txt, caps, metering).
        sources: The reviewed policy and allowlist.
        tiering: Publisher tiers, used to label the fetched page.
    """

    def __init__(
        self, fetcher: PageFetcher, sources: TranscriptSources, tiering: PublisherTiering
    ) -> None:
        self._fetcher = fetcher
        self._sources = sources
        self._tiering = tiering

    async def fetch(self, ticker: str, quarter: FiscalQuarter) -> RawTranscript:
        """Return the issuer's page for ``quarter``, verified to be that quarter.

        Raises:
            ara.errors.FilingNotFoundError: No reviewed page is configured for the ticker, or every
                configured URL was refused by robots.txt, blocked, absent, or the wrong quarter.
            ara.errors.QuotaExhaustedError: The local fetch allowance is spent.
        """
        allowed = self._sources.allowed_pages(ticker)
        if not allowed:
            raise FilingNotFoundError(
                f"no reviewed issuer transcript page is configured for {ticker}; web search "
                "for third-party transcripts is deliberately not done",
                tool=TOOL_NAME,
                context={"ticker": ticker},
            )
        reasons: list[str] = []
        for entry in allowed:
            for template in entry.url_templates:
                url = template.format(fy=quarter.fiscal_year, q=quarter.quarter)
                page = await self._fetcher.fetch_allowlisted(url, tiering=self._tiering)
                verdict = _verify(page, entry, quarter)
                if verdict is None:
                    return RawTranscript(
                        text=page.text,
                        call_date=_first_date(page.text[:_HEADER_CHARS]),
                        url=page.final_url or page.url,
                        label=f"{entry.label} page",
                        title=page.title,
                        note=(
                            f"the page text was cut ({page.note}); this transcript is incomplete"
                            if page.truncated
                            else None
                        ),
                    )
                reasons.append(f"{url}: {verdict}")
        raise FilingNotFoundError(
            f"no usable issuer transcript page for {ticker} {quarter.label}: " + "; ".join(reasons),
            tool=TOOL_NAME,
            context={"ticker": ticker},
        )


def _verify(page: FetchedPage, entry: WebAllow, quarter: FiscalQuarter) -> str | None:
    """Return why ``page`` cannot be used, or None when it is this issuer's page for ``quarter``."""
    if page.status != "ok":
        return f"{page.status}" + (f" ({page.note})" if page.note else "")
    landed = page.final_url or page.url  # where the request *ended up*, not where it began
    if not landed.startswith(f"https://{entry.host}{entry.path_prefix}"):
        return "redirected outside the reviewed path"
    header = f"{page.title}\n{page.text[:_HEADER_CHARS]}"
    if not matches_quarter(header, quarter.fiscal_year, quarter.quarter):
        return (
            f"fiscal-quarter mismatch: the page does not name {quarter.label} "
            f"(fiscal {quarter.fiscal_year}, quarter {quarter.quarter})"
        )
    stated = _first_date(page.text[:_HEADER_CHARS])
    if stated is not None and not (
        quarter.end - timedelta(days=SLACK_DAYS)
        <= stated
        <= quarter.end + timedelta(days=CALL_WINDOW_DAYS)
    ):
        return f"fiscal-quarter mismatch: the page is dated {stated}, outside the window for it"
    return None
