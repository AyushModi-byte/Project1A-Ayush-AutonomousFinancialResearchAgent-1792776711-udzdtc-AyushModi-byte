"""Shared helpers for the evidence-normalisation tests (P27).

Everything that builds a normalizer lives here so the tests read as behaviour, not wiring. The SEC
company table is the real one recorded by P07 (``tests/fixtures/sec_filing_search/registry.json``);
the small table is for the graph tests, which only need three companies and must not parse an
800 KB file for every test.

Lives under ``tests/`` because CLAUDE.md section 0.2 permits fixtures and doubles only here.
"""

from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any, Final

from ara.models.enums import DocType, ToolStatus
from ara.models.evidence import Evidence, ToolCallRecord, ToolResult
from ara.models.primitives import Period, Provenance, Quantity
from synthesis.normalize.config import load_normalization_config
from synthesis.normalize.entity import Registrant, load_entity_dictionary
from synthesis.normalize.metric import load_metric_registry
from synthesis.normalize.normalizer import EvidenceNormalizer
from synthesis.normalize.sink import EvidenceCollector, MemoryWriter
from synthesis.normalize.spans import FigureProposer
from synthesis.normalize.tiers import load_tier_table

__all__ = [
    "NOW",
    "SMALL_TABLE",
    "as_of_of",
    "call_record",
    "make_collector",
    "make_normalizer",
    "period_of",
    "quantity_of",
    "real_registrants",
    "snippet_of",
    "submissions",
    "text_of",
]

ROOT: Final[Path] = Path(__file__).resolve().parents[2]
NOW: Final[datetime] = datetime(2026, 10, 14, 12, 0, tzinfo=UTC)

#: Three real SEC registrants, enough for tests that only need to resolve a ticker.
SMALL_TABLE: Final[tuple[Registrant, ...]] = (
    Registrant("MSFT", "789019", "MICROSOFT CORP"),
    Registrant("AAPL", "320193", "Apple Inc."),
    Registrant("NVDA", "1045810", "NVIDIA CORP"),
)


@cache
def real_registrants() -> tuple[Registrant, ...]:
    """The SEC company-tickers table exactly as P07 recorded it."""
    path = ROOT / "tests" / "fixtures" / "sec_filing_search" / "registry.json"
    cassette = json.loads(path.read_text(encoding="utf-8"))
    body = json.loads(cassette["interactions"][0]["response_body"])
    return tuple(
        Registrant(row["ticker"], str(row["cik_str"]), row["title"]) for row in body.values()
    )


def make_normalizer(
    registrants: tuple[Registrant, ...] | None = None,
    *,
    proposer: FigureProposer | None = None,
    max_model_passages: int | None = None,
) -> EvidenceNormalizer:
    """A normalizer over the shipped configuration and ``registrants`` (default: the real table)."""
    counter = itertools.count(1)
    config = load_normalization_config()
    if max_model_passages is not None:
        text = config.text.model_copy(update={"max_llm_chunks_per_call": max_model_passages})
        config = config.model_copy(update={"text": text})
    return EvidenceNormalizer(
        entities=load_entity_dictionary(registrants or real_registrants()),
        metrics=load_metric_registry(),
        tiers=load_tier_table(),
        config=config,
        next_id=lambda: f"E{next(counter)}",
        proposer=proposer,
    )


def make_collector(
    registrants: tuple[Registrant, ...] | None = None,
    *,
    memory_writer: MemoryWriter | None = None,
    proposer: FigureProposer | None = None,
) -> EvidenceCollector:
    """A collector (the executor's evidence sink) over :func:`make_normalizer`."""
    return EvidenceCollector(
        make_normalizer(registrants, proposer=proposer), memory_writer=memory_writer
    )


_CALLS = itertools.count(1)


def call_record(
    tool: str,
    data: dict[str, Any],
    *,
    status: ToolStatus = ToolStatus.OK,
    step_id: str = "s1",
    provenance: tuple[Provenance, ...] | None = None,
    started_at: datetime = NOW,
    served_by: str | None = None,
    penalty: float = 0.0,
) -> ToolCallRecord:
    """Wrap a payload as the executor would have recorded the call."""
    prov = provenance
    if prov is None:
        prov = (
            Provenance(
                tool=tool,
                doc_type=DocType.WEB_PAGE,
                tier=5,
                url="https://example.test/p",
                retrieved_at=started_at,
            ),
        )
    result = ToolResult(
        tool=tool,
        status=status,
        data=data,
        provenance=prov,
        error="boom" if status is ToolStatus.ERROR else None,
        served_by=served_by,
        confidence_penalty=penalty,
    )
    number = next(_CALLS)
    return ToolCallRecord(
        call_id=f"call_{number}",
        step_id=step_id,
        tool=tool,
        args_fingerprint=f"{number:012d}",
        reason="test",
        result=result,
        started_at=started_at,
    )


def real_json(name: str) -> Callable[[], dict[str, Any]]:  # pragma: no cover - convenience
    """Return a loader for a JSON fixture under ``tests/fixtures/normalization``."""

    def load() -> dict[str, Any]:
        path = ROOT / "tests" / "fixtures" / "normalization" / name
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return data

    return load


@cache
def submissions(ticker: str) -> dict[str, Any]:
    """The company's real SEC submissions header and periodic filings.

    Apple, Microsoft, NVIDIA, Palantir and Tesla come from P07's recorded cassettes; Take-Two (an
    April-March filer) from ``scripts/record_normalization_fixtures.py``. Returns
    ``{"fiscalYearEnd": "0630", "filings": [(form, reportDate, filingDate), ...]}``.
    """
    if ticker == "TTWO":
        path = ROOT / "tests" / "fixtures" / "normalization" / "ttwo_submissions.json"
        body = json.loads(path.read_text(encoding="utf-8"))
        return {
            "fiscalYearEnd": body["fiscalYearEnd"],
            "filings": [
                (f["form"], f["reportDate"], f["filingDate"]) for f in body["periodic_filings"]
            ],
        }
    path = ROOT / "tests" / "fixtures" / "sec_filing_search" / f"{ticker}.json"
    cassette = json.loads(path.read_text(encoding="utf-8"))
    for interaction in cassette["interactions"]:
        if "/submissions/CIK" in interaction["url"]:
            body = json.loads(interaction["response_body"])
            recent = body["filings"]["recent"]
            return {
                "fiscalYearEnd": body["fiscalYearEnd"],
                "filings": [
                    (form, report, filed)
                    for form, report, filed in zip(
                        recent["form"], recent["reportDate"], recent["filingDate"], strict=True
                    )
                    if form in {"10-K", "10-Q"} and report
                ],
            }
    raise LookupError(f"no submissions recorded for {ticker}")


# ------------------------------------------------------------------ typed access to optional fields
def period_of(evidence: Evidence) -> Period:
    """Return the evidence's period, failing the test if it has none."""
    assert evidence.period is not None, f"{evidence.evidence_id} has no period"
    return evidence.period


def quantity_of(evidence: Evidence) -> Quantity:
    """Return the evidence's quantity, failing the test if it has none."""
    assert evidence.quantity is not None, f"{evidence.evidence_id} has no quantity"
    return evidence.quantity


def text_of(evidence: Evidence) -> str:
    """Return the evidence's text, failing the test if it has none."""
    assert evidence.text is not None, f"{evidence.evidence_id} has no text"
    return evidence.text


def snippet_of(evidence: Evidence) -> str:
    """Return the evidence's provenance snippet, failing the test if it has none."""
    assert evidence.source.snippet is not None, f"{evidence.evidence_id} has no snippet"
    return evidence.source.snippet


def as_of_of(evidence: Evidence) -> datetime:
    """Return the evidence's as-of timestamp, failing the test if it has none."""
    assert evidence.as_of is not None, f"{evidence.evidence_id} has no as_of"
    return evidence.as_of
