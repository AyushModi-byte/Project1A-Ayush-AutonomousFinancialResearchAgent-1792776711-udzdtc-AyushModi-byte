"""Builders for the conflict-detection tests (P28).

Synthetic evidence lives here and nowhere else: CLAUDE.md section 0.2 allows fixtures only under
``tests/``. ``make_evidence`` builds a valid :class:`Evidence` from the handful of fields a test
cares about; everything else takes a plain default so a test reads as the scenario it describes.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import yaml

from ara.models.enums import DocType, EvidenceKind, FiscalConvention, Scale, Unit
from ara.models.evidence import Evidence
from ara.models.primitives import Period, Provenance, Quantity

__all__ = ["LABELLED", "load_cases", "make_evidence", "make_period"]

ROOT: Final[Path] = Path(__file__).resolve().parents[2]
LABELLED: Final[Path] = ROOT / "tests" / "fixtures" / "conflicts" / "labelled.yaml"
RETRIEVED: Final[datetime] = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)

#: (start, end) of the annual / quarterly periods the fixtures use, per convention and label.
_SPANS: Final[dict[tuple[str, str], tuple[date, date]]] = {
    ("calendar_jan_dec", "FY2021"): (date(2021, 1, 1), date(2021, 12, 31)),
    ("calendar_jan_dec", "FY2022"): (date(2022, 1, 1), date(2022, 12, 31)),
    ("calendar_jan_dec", "FY2025"): (date(2025, 1, 1), date(2025, 12, 31)),
    ("calendar_jan_dec", "FY2023"): (date(2023, 1, 1), date(2023, 12, 31)),
    ("calendar_jan_dec", "FY2024"): (date(2024, 1, 1), date(2024, 12, 31)),
    ("calendar_jan_dec", "FY2023Q1"): (date(2023, 1, 1), date(2023, 3, 31)),
    ("fiscal_jul_jun", "FY2025"): (date(2024, 7, 1), date(2025, 6, 30)),
    ("fiscal_jul_jun", "FY2026"): (date(2025, 7, 1), date(2026, 6, 30)),
    ("fiscal_oct_sep", "FY2023"): (date(2022, 10, 1), date(2023, 9, 30)),
    ("fiscal_oct_sep", "FY2023Q1"): (date(2022, 10, 1), date(2022, 12, 31)),
    ("fiscal_apr_mar", "FY2023"): (date(2022, 4, 1), date(2023, 3, 31)),
    ("fiscal_52_53_week", "FY2023"): (date(2022, 10, 2), date(2023, 9, 30)),
}


def make_period(label: str = "FY2023", convention: str = "calendar_jan_dec") -> Period:
    """Return a valid period for one of the labels the fixtures use."""
    start, end = _SPANS[(convention, label)]
    return Period(start=start, end=end, fiscal_label=label, convention=FiscalConvention(convention))


def make_evidence(
    evidence_id: str,
    value: str | None = "100",
    *,
    entity: str | None = "MSFT",
    metric: str | None = "Revenue",
    period: str | None = "FY2023",
    convention: str = "calendar_jan_dec",
    unit: str = "currency",
    currency: str | None = "USD",
    scale: str = "units",
    as_reported: str | None = None,
    tier: int = 2,
    doc_type: str = "financial_statement",
    filed: str | None = None,
    accession: str | None = None,
    scope: str | None = None,
    gaap: bool | None = True,
    supersedes: str | None = None,
    restated: bool = False,
    kind: str = "numeric",
    text: str | None = None,
    as_of: str | None = None,
    source_as_of: str | None = None,
    url: str | None = None,
    retrieved: datetime | None = None,
    extraction: float = 1.0,
    penalty: float = 0.0,
) -> Evidence:
    """Build one evidence record; unspecified fields take plain defaults."""
    numeric = kind == "numeric"
    sentiment = kind == "sentiment"
    quantity = (
        Quantity(
            value=Decimal(value),
            unit=Unit(unit),
            scale=Scale(scale),
            currency=currency if Unit(unit) in {Unit.CURRENCY, Unit.PER_SHARE} else None,
            as_reported=as_reported,
        )
        if value is not None and (numeric or sentiment)
        else None
    )
    when = datetime.fromisoformat(as_of).replace(tzinfo=UTC) if as_of else None
    return Evidence(
        evidence_id=evidence_id,
        kind=EvidenceKind(kind),
        entity_id=entity,
        metric=metric,
        quantity=quantity,
        text=text,
        period=make_period(period, convention) if period else None,
        as_of=when,
        filing_date=datetime.fromisoformat(filed).replace(tzinfo=UTC) if filed else None,
        source=Provenance(
            tool="test",
            doc_type=DocType(doc_type),
            tier=tier,
            url=url or f"https://example.test/{evidence_id}",
            accession=accession,
            retrieved_at=retrieved or RETRIEVED,
            as_of=date.fromisoformat(source_as_of) if source_as_of else None,
            confidence_penalty=penalty,
        ),
        extraction_confidence=extraction,
        gaap_basis=gaap,
        scope=scope,
        restated=restated,
        supersedes=supersedes,
    )


def load_cases(path: Path = LABELLED) -> list[dict[str, Any]]:
    """Load the labelled cases (``tests/fixtures/conflicts/labelled.yaml``)."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = raw["cases"]
    if not isinstance(cases, list):
        raise TypeError("labelled.yaml must hold a list of cases")
    return cases
