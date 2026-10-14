"""Extractors for ``web_search`` (T02) and ``news_sentiment`` (T05) (P27).

Both tools return what *publishers* said, and both have already tiered each publisher from
``config/source_tiers.yaml`` (E2: edited journalism outranks social posts). This module carries that
tier onto the evidence - through :meth:`~synthesis.normalize.tiers.TierTable.decide`, so a tier the
tool declared outside 1-5 is replaced by the conservative default rather than trusted.

* A **search result** becomes a textual record: the provider's own title and snippet, verbatim,
  dated by publication when the result states it and by retrieval otherwise. No figure is read from
  a snippet: a snippet gives no reporting period, so a number in it could not be tied to one, and
  the claim is left for the verifier to check against a filing (Blueprint §8 example c).
* A **sentiment score** becomes a sentiment record whose ``quantity`` carries the signed score
  (unit ``ratio``, metric ``SentimentScore``), so the alignment stage reads a number rather than
  parsing a sentence. The model that scored it is named in the text; the tool's own confidence is
  not exposed, so ``extraction_confidence`` is the configured floor.

The company a record is about comes from its own words (:meth:`EntityDirectory.sole_entity`), then
from the query; a record that names none carries no entity tag, which is correct for a sector story
and is counted so the report can say how many.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from ara.models.enums import DocType, EvidenceKind, Unit
from ara.models.primitives import Quantity
from synthesis.normalize.common import ExtractContext, fingerprint, tiered_source
from synthesis.normalize.models import Draft, ExtractResult

__all__ = ["extract_news_sentiment", "extract_web_search"]

SENTIMENT_METRIC = "SentimentScore"


class _View(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Result(_View):
    title: str
    url: str
    canonical_url: str
    publisher: str
    tier: int
    snippet: str = ""
    published_at: datetime | None = None
    retrieved_at: datetime


class _WebData(_View):
    query: str
    results: list[_Result] = []
    retrieved_at: datetime


class _Article(_View):
    title: str
    url: str
    canonical_url: str
    publisher: str
    tier: int
    published_at: datetime | None = None
    label: str
    score: float
    model: str
    scored_text: str = "title"


class _NewsData(_View):
    query: str
    retrieved_at: datetime
    articles: list[_Article] = []


def _entity(ctx: ExtractContext, text: str, query: str) -> str | None:
    found = ctx.entities.sole_entity(text) or ctx.entities.sole_entity(query)
    return None if found is None else found.ticker


def _tag_note(untagged: int, out: ExtractResult) -> None:
    if untagged:
        out.notes.append(f"{untagged} record(s) name no single company and carry no entity tag")


def extract_web_search(ctx: ExtractContext, data: dict[str, Any], out: ExtractResult) -> None:
    """Turn search results into textual evidence."""
    try:
        view = _WebData.model_validate(data)
    except ValidationError as exc:
        out.reject("malformed", f"web_search payload unreadable: {exc.errors()[0]['msg']}")
        return
    limit = ctx.config.text.max_text_evidence_per_call
    untagged = 0
    for result in view.results[:limit]:
        body = f"{result.title}. {result.snippet}".strip() if result.snippet else result.title
        entity = _entity(ctx, body, view.query)
        untagged += entity is None
        when = result.published_at or result.retrieved_at
        source = tiered_source(
            ctx,
            out,
            doc_type=DocType.WEB_PAGE,
            declared_tier=result.tier,
            retrieved_at=result.retrieved_at,
            url=result.canonical_url or result.url,
            as_of=when.date(),
            snippet=(result.snippet or result.title)[: ctx.config.text.snippet_max_chars],
        )
        out.drafts.append(
            Draft(
                key=fingerprint("web", entity, result.canonical_url, result.snippet[:200]),
                kind=EvidenceKind.TEXTUAL,
                entity_id=entity,
                text=body[:8000],
                as_of=when,
                source=source,
                extraction_confidence=ctx.config.confidence.verbatim_text,
            )
        )
    if len(view.results) > limit:
        out.reject("limit", "results beyond the per-call limit", len(view.results) - limit)
    _tag_note(untagged, out)


def extract_news_sentiment(ctx: ExtractContext, data: dict[str, Any], out: ExtractResult) -> None:
    """Turn scored articles into sentiment evidence carrying the signed score."""
    try:
        view = _NewsData.model_validate(data)
    except ValidationError as exc:
        out.reject("malformed", f"news_sentiment payload unreadable: {exc.errors()[0]['msg']}")
        return
    limit = ctx.config.text.max_text_evidence_per_call
    untagged = 0
    for article in view.articles[:limit]:
        entity = _entity(ctx, article.title, view.query)
        untagged += entity is None
        when = article.published_at or view.retrieved_at
        source = tiered_source(
            ctx,
            out,
            doc_type=DocType.NEWS_ARTICLE,
            declared_tier=article.tier,
            retrieved_at=view.retrieved_at,
            url=article.canonical_url or article.url,
            as_of=when.date(),
            snippet=article.title[: ctx.config.text.snippet_max_chars],
        )
        score = Decimal(str(round(article.score, 6)))
        out.drafts.append(
            Draft(
                key=fingerprint("sentiment", entity, article.canonical_url, article.model, score),
                kind=EvidenceKind.SENTIMENT,
                entity_id=entity,
                metric=SENTIMENT_METRIC,
                quantity=Quantity(value=score, unit=Unit.RATIO),
                text=(
                    f"{article.title} - {article.label} (score {article.score:+.2f}, "
                    f"{article.model}, scored on {article.scored_text})"
                )[:8000],
                as_of=when,
                source=source,
                extraction_confidence=ctx.config.confidence.sentiment,
            )
        )
    if len(view.articles) > limit:
        out.reject("limit", "articles beyond the per-call limit", len(view.articles) - limit)
    _tag_note(untagged, out)
