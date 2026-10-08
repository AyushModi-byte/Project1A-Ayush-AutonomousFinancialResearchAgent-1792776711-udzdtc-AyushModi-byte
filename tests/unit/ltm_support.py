"""Builders for the long-term memory service tests (P19).

The three companies are fixtures, not real issuers: their names and distinctive vocabulary exist so
a test can tell whose passage came back. Lives under ``tests/`` (CLAUDE.md §0.2).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from ara.models.enums import DocType, EntityKind, EvidenceKind, QueryType, Scale, Unit
from ara.models.evidence import Evidence
from ara.models.planning import QueryProfile
from ara.models.primitives import EntityRef, Period, Provenance, Quantity
from memory.recall_policy import RecallPolicy, load_recall_policy
from memory.service import LongTermMemory
from tests.unit.memory_support import NOW, Rig, make_rig, meta, period

SESSION_A = "ses_alpha01"
SESSION_B = "ses_bravo02"

COMPANIES: dict[str, tuple[str, str]] = {
    "ALFA": ("Alfa Robotics", "warehouse robots actuators automation"),
    "BRVO": ("Bravo Semiconductor", "wafer foundry lithography yield"),
    "CHLY": ("Charlie Cloud", "datacenter hyperscale subscriptions tenancy"),
}


def policy() -> RecallPolicy:
    return load_recall_policy()


def service(rig: Rig, session: str = SESSION_A) -> LongTermMemory:
    return LongTermMemory(rig.memory, policy(), session_id=session, clock=rig.clock)


def open_second_session(tmp_path: Path, first: Rig, session: str = SESSION_B) -> LongTermMemory:
    """A second run over the same persistent collection (a different process, in effect)."""
    second = make_rig(tmp_path, clock=first.clock)
    return LongTermMemory(second.memory, policy(), session_id=session, clock=first.clock)


def company(ticker: str) -> EntityRef:
    return EntityRef(name=COMPANIES[ticker][0], kind=EntityKind.COMPANY, ticker=ticker)


def profile(
    *tickers: str, qtype: QueryType = QueryType.RISK, periods: tuple[Period, ...] = ()
) -> QueryProfile:
    return QueryProfile(
        query_type=qtype,
        complexity=2,
        entities=tuple(company(t) for t in tickers),
        periods=periods,
        ambiguity=0.0,
    )


async def seed_risk(
    rig: Rig, ticker: str, label: str = "FY2025", *, verified: bool = True, confidence: float = 0.9
) -> str:
    """Store one 10-K risk-factor passage for ``ticker`` and return its record id."""
    name, vocab = COMPANIES[ticker]
    text = (
        f"{ticker} 10-K {label[2:]} risk_factors: {name} faces risk factors in {vocab}; "
        f"a disruption in {vocab} could reduce {name} revenue"
    )
    out = await rig.memory.store(
        text,
        meta(
            ticker=ticker,
            period=period(label),
            chunk_type="risk_factor",
            chunk_key=f"{ticker}|10-K|item_1a|part-0",
            verified=verified,
            confidence=confidence,
            accession=f"0000{ord(ticker[0]):06d}-25-000001",
            source_url=f"https://www.sec.gov/Archives/edgar/data/{ticker.lower()}/10k.htm",
        ),
    )
    return out.record_id


async def seed_transcript(rig: Rig, ticker: str, passages: int, label: str = "FY2026Q4") -> None:
    name, vocab = COMPANIES[ticker]
    for n in range(passages):
        await rig.memory.store(
            f"{ticker} earnings call {label[2:]} part{n}: {name} management discussed "
            f"{vocab} demand and outlook item{n}",
            meta(
                ticker=ticker,
                source_type=DocType.EARNINGS_TRANSCRIPT,
                period=period_q(label),
                chunk_type="qa_pair",
                chunk_key=f"{ticker}|transcript|{label}|c{n}",
                accession=None,
                source_url=f"https://example.test/{ticker.lower()}/call-{n}",
            ),
        )


def period_q(label: str) -> Period:
    from ara.models.enums import FiscalConvention

    year = int(label[2:6])
    return Period(
        start=date(year, 4, 1),
        end=date(year, 6, 30),
        fiscal_label=label,
        convention=FiscalConvention.FISCAL_JUL_JUN,
    )


def text_evidence(
    evidence_id: str,
    entity: str | None,
    text: str,
    *,
    doc_type: DocType = DocType.FILING_10K,
    tier: int = 1,
    confidence: float = 0.9,
    tool: str = "sec_filing_search",
    url: str | None = "https://www.sec.gov/Archives/edgar/data/1/x.htm",
    accession: str | None = "0000950170-25-100235",
    supersedes: str | None = None,
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=EvidenceKind.TEXTUAL,
        entity_id=entity,
        text=text,
        as_of=datetime(2025, 7, 30, tzinfo=UTC),
        source=Provenance(
            tool=tool,
            doc_type=doc_type,
            tier=tier,
            url=url,
            accession=accession,
            retrieved_at=NOW,
            as_of=date(2025, 7, 30),
        ),
        extraction_confidence=confidence,
        supersedes=supersedes,
        restated=supersedes is not None,
    )


def numeric_evidence(
    evidence_id: str,
    entity: str,
    value: str,
    *,
    doc_type: DocType = DocType.FINANCIAL_STATEMENT,
    accession: str | None = "0000950170-25-100235",
    url: str | None = "https://financialmodelingprep.com/api/x",
    metric: str = "Revenue",
    label: str = "FY2025",
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=EvidenceKind.NUMERIC,
        entity_id=entity,
        metric=metric,
        quantity=Quantity(
            value=Decimal(value), unit=Unit.CURRENCY, scale=Scale.MILLIONS, currency="USD"
        ),
        period=period(label),
        source=Provenance(
            tool="financial_data_api",
            doc_type=doc_type,
            tier=2,
            url=url,
            accession=accession,
            retrieved_at=NOW,
            as_of=date(2025, 6, 30),
        ),
        extraction_confidence=0.95,
    )
