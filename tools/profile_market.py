"""Market cap and share-count cross-checks for ``company_profile`` (T08).

FMP gives the market cap; the share count it rests on is checked against SEC's cover-page count and
against ``market cap / price``. Differences are conflicts to read, not corrections (share counts
legitimately differ by date and class).
"""

from __future__ import annotations

from typing import Final

from tools.profile_assemble import ProfileInputs, fmp_origin, scalar_conflict
from tools.profile_fmp import FmpProfile
from tools.profile_models import Conflict, MarketCapInfo, Origin, ShareCount

__all__ = ["IMPLIED_SHARES_TOLERANCE", "SHARE_COUNT_TOLERANCE", "market_cap_info"]

SHARE_COUNT_TOLERANCE: Final[float] = 0.03
IMPLIED_SHARES_TOLERANCE: Final[float] = 0.05


def market_cap_info(
    inputs: ProfileInputs, fmp: FmpProfile
) -> tuple[MarketCapInfo | None, list[Conflict]]:
    """FMP's market cap with its date and both share counts, plus any disagreement found."""
    if fmp.market_cap is None:
        return None, []
    notes: list[str] = []
    cap_date = fmp.market_cap_date
    if cap_date is None:
        notes.append("FMP gave this market cap without a date (its dated endpoint was unavailable)")
    count = None
    if fmp.outstanding_shares is not None:
        count = ShareCount(
            value=fmp.outstanding_shares,
            basis="outstanding",
            origin=fmp_origin(
                fmp,
                fmp.shares_date,
                fmp.shares_source_url,
                "FMP cites the SEC filing it read this from",
            ),
        )
    sec_count = None
    if inputs.shares is not None:
        sec_count = ShareCount(
            value=inputs.shares.value,
            basis="cover_page_outstanding",
            origin=Origin(
                source="sec_xbrl",
                as_of=inputs.shares.as_of,
                url=inputs.shares.url,
                accession=inputs.shares.accession,
                retrieved_at=inputs.now,
            ),
        )
    conflicts = _share_conflicts(fmp, count, sec_count)
    if not count and not sec_count:
        notes.append(
            "no share count was available from any source, so the market cap could not be checked"
        )
    info = MarketCapInfo(
        value=fmp.market_cap,
        currency=fmp.currency or "USD",
        origin=fmp_origin(
            fmp, cap_date, f"{fmp.url.rsplit('/', 1)[0]}/market-capitalization?symbol={fmp.symbol}"
        ),
        price=fmp.price,
        share_count=count,
        share_count_sec=sec_count,
        notes=tuple(notes),
    )
    return info, conflicts


def _share_conflicts(
    fmp: FmpProfile, fmp_count: ShareCount | None, sec_count: ShareCount | None
) -> list[Conflict]:
    found: list[Conflict] = []
    if (
        fmp_count
        and sec_count
        and abs(fmp_count.value - sec_count.value) / sec_count.value > SHARE_COUNT_TOLERANCE
    ):
        found.append(
            scalar_conflict(
                "share_count",
                "share_count",
                "medium",
                f"{fmp_count.value:,}",
                fmp_count.origin,
                f"{sec_count.value:,}",
                sec_count.origin,
                "FMP's and SEC's cover-page share counts differ by more than 3%; they may be "
                "as of different dates (compare as_of) or count different share classes.",
            )
        )
    reference = sec_count or fmp_count
    if reference and fmp.market_cap and fmp.price:
        implied = fmp.market_cap / fmp.price
        if abs(implied - reference.value) / reference.value > IMPLIED_SHARES_TOLERANCE:
            found.append(
                scalar_conflict(
                    "market_cap_shares",
                    "market_cap_shares",
                    "medium",
                    f"{implied:,.0f} implied by market cap / price",
                    fmp_origin(fmp, fmp.market_cap_date),
                    f"{reference.value:,}",
                    reference.origin,
                    "The market cap divided by the share price implies a different share count "
                    "than the filed one: the market cap may be stale or may count other classes.",
                )
            )
    return found
