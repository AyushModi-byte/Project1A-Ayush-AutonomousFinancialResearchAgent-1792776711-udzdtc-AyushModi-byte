"""The SIC lookup the sector scope uses: the SEC's own classification of a registrant (P48)."""

from __future__ import annotations

from agent.sector_scope import SicInfo, SicLookup
from ara.errors import AraError
from tools.sec_client import EdgarClient

__all__ = ["sic_lookup"]


def sic_lookup(edgar: EdgarClient) -> SicLookup:
    """Return a lookup from a CIK to the SIC code in the registrant's submissions file.

    A registrant the SEC cannot be asked about, or one that states no numeric code, gives None, and
    the scope then lists it as left out with that reason instead of guessing a sector.
    """

    async def lookup(cik: str) -> SicInfo | None:
        try:
            subs = await edgar.submissions(cik)
        except AraError:
            return None
        if subs.sic and subs.sic.isdigit():
            return SicInfo(int(subs.sic), subs.sic_description)
        return None

    return lookup
