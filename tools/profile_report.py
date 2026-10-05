"""Report-building helpers for ``company_profile`` (T08).

Descriptions, per-source officer reports, disclosures and provenance: pure functions over
:class:`~tools.profile_assemble.ProfileInputs`.
"""

from __future__ import annotations

from ara.errors import AraError
from ara.models.enums import DocType
from ara.models.primitives import Provenance
from tools.profile_assemble import ProfileInputs, fmp_origin
from tools.profile_fmp import TOOL_NAME, FmpProfile
from tools.profile_models import ExecutiveSourceReport, Origin, Sourced
from tools.profile_sec import CoverPageShares

__all__ = ["descriptions", "disclosures_for", "executive_reports", "provenance_for"]


def descriptions(inputs: ProfileInputs) -> tuple[Sourced[str] | None, Sourced[str] | None]:
    """The primary description (10-K Item 1, else FMP's) and FMP's own as the alternative."""
    fmp, annual = inputs.fmp, inputs.annual
    alt = (
        Sourced[str](
            value=fmp.description,
            origin=fmp_origin(
                fmp, None, None, "a provider-written summary, not the company's words"
            ),
        )
        if fmp and fmp.description
        else None
    )
    if annual and annual.description and annual.description_span:
        primary = Sourced[str](
            value=annual.description,
            origin=Origin(
                source="sec_10k",
                as_of=annual.record.filing_date,
                url=annual.url,
                accession=annual.record.accession,
                retrieved_at=inputs.now,
                char_span=annual.description_span,
                note="opening of Item 1, verbatim",
            ),
        )
        return primary, alt
    if alt is not None:
        fallback = Sourced[str](
            value=alt.value,
            origin=alt.origin.model_copy(
                update={"note": "no 10-K Item 1 was available; this is FMP's summary"}
            ),
        )
        return fallback, None
    return None, None


def executive_reports(
    inputs: ProfileInputs, failures: dict[str, AraError]
) -> tuple[ExecutiveSourceReport, ...]:
    """What each executive source yielded, so a short list is explained."""

    def failed(source: str) -> ExecutiveSourceReport | None:
        error = failures.get(source)
        if error is None:
            return None
        return ExecutiveSourceReport(
            source=source,  # type: ignore[arg-type]
            status="unavailable",
            detail=f"{type(error).__name__}: {error.message}"[:500],
        )

    reports: list[ExecutiveSourceReport] = []
    annual, proxy = inputs.annual, inputs.proxy
    if (r := failed("sec_10k")) is not None:
        reports.append(r)
    elif annual is None:
        reports.append(
            ExecutiveSourceReport(
                source="sec_10k", status="unavailable", detail="no 10-K is on file for this company"
            )
        )
    elif annual.officers is None:
        reports.append(
            ExecutiveSourceReport(
                source="sec_10k",
                status="none_listed",
                detail="the 10-K has no executive-officer table (it may defer to the proxy)",
            )
        )
    else:
        reports.append(
            ExecutiveSourceReport(
                source="sec_10k",
                status="ok",
                count=len(annual.officers.officers),
                as_of=annual.officers.as_of or annual.record.filing_date,
            )
        )
    if annual and annual.officers:
        reports.append(
            ExecutiveSourceReport(
                source="sec_def14a",
                status="none_listed",
                detail="not read: the 10-K's officer table was used",
            )
        )
    elif (r := failed("sec_def14a")) is not None:
        reports.append(r)
    elif proxy is None:
        reports.append(
            ExecutiveSourceReport(
                source="sec_def14a",
                status="unavailable",
                detail="no DEF 14A is on file for this company",
            )
        )
    elif proxy.officers is None:
        reports.append(
            ExecutiveSourceReport(
                source="sec_def14a",
                status="unparsed",
                detail="the proxy's layout was not recognised, so no officers were read from it",
            )
        )
    else:
        reports.append(
            ExecutiveSourceReport(
                source="sec_def14a",
                status="ok",
                count=len(proxy.officers.officers),
                as_of=proxy.record.filing_date,
            )
        )
    if (r := failed("fmp")) is not None:
        reports.append(r)
    elif inputs.fmp is None or not inputs.fmp.executives:
        reports.append(
            ExecutiveSourceReport(
                source="fmp",
                status="unavailable",
                detail="FMP returned no executives for this symbol",
            )
        )
    else:
        active = sum(e.active for e in inputs.fmp.executives)
        reports.append(
            ExecutiveSourceReport(
                source="fmp",
                status="ok",
                count=active,
                as_of=inputs.fmp.retrieved_at.date(),
                detail="FMP does not date its list; dated by retrieval",
            )
        )
    return tuple(reports)


def disclosures_for(
    inputs: ProfileInputs, status: str, failures: dict[str, AraError], has_description: bool
) -> list[str]:
    """The reduced capability a report must repeat."""
    notes: list[str] = []
    if "fmp" in failures:
        notes.append(
            f"FMP was not used ({_why(failures['fmp'])}); "
            "sector, industry, market cap, employees and FMP's executive list are absent"
        )
    for source in ("sec_10k", "sec_def14a", "sec_xbrl"):
        if source in failures:
            notes.append(f"{source} could not be read ({_why(failures[source])})")
    if status == "recent_ipo":
        notes.append("recently listed: little SEC history, so some fields may be thin or absent")
    if not has_description:
        notes.append("no business description was available from the 10-K or FMP")
    return notes


def provenance_for(inputs: ProfileInputs) -> tuple[Provenance, ...]:
    """One provenance entry per source consulted."""
    now, subs = inputs.now, inputs.subs
    items: list[Provenance] = [
        Provenance(
            tool=TOOL_NAME,
            doc_type=DocType.COMPANY_PROFILE,
            tier=1,
            url=f"https://data.sec.gov/submissions/CIK{inputs.company.cik}.json",
            retrieved_at=now,
            as_of=now.date(),
            snippet=f"{subs.name}; SIC {subs.sic or '-'}; FYE {subs.fiscal_year_end or '-'}"[:300],
        )
    ]
    if inputs.annual is not None:
        a = inputs.annual
        items.append(
            Provenance(
                tool=TOOL_NAME,
                doc_type=DocType.FILING_10K,
                tier=1,
                url=a.url,
                accession=a.record.accession,
                retrieved_at=now,
                as_of=a.record.filing_date,
                raw_hash=a.sha256[:64],
                snippet=(a.description or "")[:300] or None,
                char_span=a.description_span,
            )
        )
    if inputs.proxy is not None:
        p = inputs.proxy
        items.append(
            Provenance(
                tool=TOOL_NAME,
                doc_type=DocType.FILING_DEF14A,
                tier=1,
                url=p.url,
                accession=p.record.accession,
                retrieved_at=now,
                as_of=p.record.filing_date,
            )
        )
    if inputs.shares is not None:
        s: CoverPageShares = inputs.shares
        items.append(
            Provenance(
                tool=TOOL_NAME,
                doc_type=DocType.XBRL_FACTS,
                tier=1,
                url=s.url,
                accession=s.accession,
                retrieved_at=now,
                as_of=s.as_of,
            )
        )
    if inputs.fmp is not None:
        f: FmpProfile = inputs.fmp
        items.append(
            Provenance(
                tool=TOOL_NAME,
                doc_type=DocType.COMPANY_PROFILE,
                tier=2,
                url=f.url,
                retrieved_at=f.retrieved_at,
                as_of=f.market_cap_date or f.retrieved_at.date(),
            )
        )
    return tuple(items)


def _why(error: AraError) -> str:
    return f"{type(error).__name__}: {error.message[:160]}"
