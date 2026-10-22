"""Which extractor reads which tool's output, and which tools give no evidence (P27)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from synthesis.normalize.common import ExtractContext
from synthesis.normalize.extract_fin import extract_financial_data
from synthesis.normalize.extract_memory import extract_vector_db_search
from synthesis.normalize.extract_peer import extract_peer_comparison
from synthesis.normalize.extract_profile import extract_company_profile
from synthesis.normalize.extract_sec import extract_sec_filing
from synthesis.normalize.extract_transcript import extract_transcript
from synthesis.normalize.extract_web import extract_news_sentiment, extract_web_search
from synthesis.normalize.models import ExtractResult

__all__ = ["EXTRACTORS", "NOT_EVIDENCE", "Extractor"]

Extractor = Callable[[ExtractContext, dict[str, Any], ExtractResult], None]

#: Tool id -> the function that turns its output into drafts.
EXTRACTORS: Final[dict[str, Extractor]] = {
    "financial_data_api": extract_financial_data,
    "sec_filing_search": extract_sec_filing,
    "earnings_transcript": extract_transcript,
    "news_sentiment": extract_news_sentiment,
    "web_search": extract_web_search,
    "company_profile": extract_company_profile,
    "peer_comparison": extract_peer_comparison,
    "vector_db_search": extract_vector_db_search,
}

#: Tools whose output is deliberately not turned into evidence here, and why. Every tool in the
#: registry is in exactly one of the two tables (a test enforces it), so a new tool cannot be added
#: without deciding what becomes of its output.
NOT_EVIDENCE: Final[dict[str, str]] = {
    "calculation_engine": "a calculation record with its own inputs, not a source finding",
    "vector_db_store": "a write receipt, not a finding",
    "fact_checker": "a verdict about claims, consumed by the verification stage",
    "report_generator": "a composed document, not a source",
}
