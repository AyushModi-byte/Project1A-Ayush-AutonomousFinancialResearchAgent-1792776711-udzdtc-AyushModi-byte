"""Shared helpers and fixtures for test_models and its parts (split in P57)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from ara.models import (
    DocType,
    Evidence,
    EvidenceKind,
    FiscalConvention,
    Period,
    Provenance,
    Quantity,
    Scale,
    Unit,
)

NOW = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)

Q3_2024 = Period(
    start=date(2024, 1, 1),
    end=date(2024, 3, 31),
    fiscal_label="FY2024Q3",
    convention=FiscalConvention.CALENDAR_JAN_DEC,
)

FILING_SOURCE = Provenance(
    tool="sec_filing_search",
    doc_type=DocType.FILING_10Q,
    tier=1,
    accession="0000320193-24-000081",
    retrieved_at=NOW,
)


def numeric_evidence(evidence_id: str = "E1", **overrides: object) -> Evidence:
    """Build a valid numeric evidence record."""
    payload: dict[str, object] = {
        "evidence_id": evidence_id,
        "kind": EvidenceKind.NUMERIC,
        "entity_id": "MSFT",
        "metric": "Revenue",
        "quantity": Quantity(
            value=Decimal("1234"), unit=Unit.CURRENCY, scale=Scale.MILLIONS, currency="USD"
        ),
        "period": Q3_2024,
        "source": FILING_SOURCE,
        "extraction_confidence": 0.95,
    }
    payload.update(overrides)
    return Evidence(**payload)  # type: ignore[arg-type]


__all__ = ["FILING_SOURCE", "NOW", "Q3_2024", "numeric_evidence"]
