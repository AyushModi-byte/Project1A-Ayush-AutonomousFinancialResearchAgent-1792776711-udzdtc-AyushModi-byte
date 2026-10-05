"""Copyright hygiene for earnings-call text: what may be stored, what may be quoted (P10 req. 5).

The policy is data (``config/transcript_sources.yaml``), reviewed by a person; this module loads it
and gives the two behaviours that enforce it:

* :func:`excerpt` - a report may quote a transcript only as a short excerpt **with its citation**,
  never longer than the source's ``max_quote_words``. The cut is at a word boundary and visibly
  marked (``[...]``), so a quotation is never mistaken for the whole passage.
* :func:`storable_chunks` - what long-term memory (P15) may keep. A source that does not permit
  storing its full text yields *no* chunks; the caller stores short cited excerpts instead.

Neither limit is a legal conclusion: they are ARA-1's conservative convention (the file says so),
applied mechanically so that no component has to remember it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

import yaml
from pydantic import Field, ValidationError, model_validator

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.base import AraModel
from tools.transcript_models import RightsNotice, SourceName, TranscriptChunk
from tools.transcript_parse import words_in

__all__ = [
    "ReviewNeeded",
    "TranscriptSources",
    "WebAllow",
    "excerpt",
    "load_transcript_sources",
    "storable_chunks",
]

_ELLIPSIS: Final[str] = " [...]"


class WebAllow(AraModel):
    """An issuer-published transcript page ARA-1 may fetch, scoped to one ticker."""

    ticker: str
    label: str
    host: str
    path_prefix: str
    basis: str
    url_templates: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _templates_stay_on_the_reviewed_host(self) -> WebAllow:
        for template in self.url_templates:
            if not template.startswith(f"https://{self.host}{self.path_prefix}"):
                raise ValueError(
                    f"template {template!r} is not under https://{self.host}{self.path_prefix}"
                )
            if "{fy}" not in template or "{q}" not in template:
                raise ValueError(f"template {template!r} must contain {{fy}} and {{q}}")
        return self


class ReviewNeeded(AraModel):
    """A source that is recorded as *not* cleared, with the reason."""

    domain: str
    reason: str


class _Web(AraModel):
    enabled: bool = True
    allow: tuple[WebAllow, ...] = ()
    review_needed: tuple[ReviewNeeded, ...] = ()


class TranscriptSources(AraModel):
    """``config/transcript_sources.yaml``."""

    version: int
    rights: dict[SourceName, RightsNotice]
    web: _Web

    def rights_for(self, source: SourceName) -> RightsNotice:
        """Return the rights notice for ``source``.

        Raises:
            ara.errors.ConfigError: No rights are configured for it - the text would then have no
                stated terms, which is exactly what this file exists to prevent.
        """
        found = self.rights.get(source)
        if found is None:
            raise ConfigError(
                f"config/transcript_sources.yaml states no rights for source {source!r}",
                context={"source": source},
            )
        return found

    def allowed_pages(self, ticker: str) -> tuple[WebAllow, ...]:
        """Return the reviewed issuer pages for ``ticker`` (empty if none, or the web is off)."""
        if not self.web.enabled:
            return ()
        return tuple(a for a in self.web.allow if a.ticker == ticker.upper())


def load_transcript_sources(path: Path | None = None) -> TranscriptSources:
    """Load and validate ``config/transcript_sources.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    target = path or project_root() / "config" / "transcript_sources.yaml"
    try:
        document = yaml.safe_load(target.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(
            f"cannot read the transcript source policy at {target}: {exc}",
            context={"path": str(target)},
        ) from exc
    try:
        return TranscriptSources.model_validate(document)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise ConfigError(
            f"{target} is invalid at {where}: {first['msg']}", context={"path": str(target)}
        ) from exc


def excerpt(text: str, max_words: int | None, *, citation: str) -> str:
    """Return ``text`` as a quotable excerpt: within the word limit, with its citation.

    Args:
        text: The passage to quote.
        max_words: The source's limit; ``None`` means unlimited.
        citation: What the reader needs to find it (e.g. ``"MSFT FY2026Q4 call, Q&A 3, <url>"``).

    Raises:
        ara.errors.ConfigError: ``citation`` is empty. An uncited excerpt is not allowed.
    """
    if not citation.strip():
        raise ConfigError("an excerpt must carry a citation")
    words = text.split()
    if max_words is not None and len(words) > max_words:
        body = " ".join(words[:max_words]).rstrip(" ,;:-") + _ELLIPSIS
    else:
        body = " ".join(words)
    return f"“{body}” ({citation})"


def storable_chunks(
    chunks: tuple[TranscriptChunk, ...], rights: RightsNotice
) -> tuple[TranscriptChunk, ...]:
    """Return the chunks long-term memory may keep in full under ``rights``.

    A source that does not permit storing full text yields none; the caller then stores short
    excerpts made with :func:`excerpt` instead.
    """
    return chunks if rights.store_full_text else ()


def within_limit(text: str, rights: RightsNotice) -> bool:
    """Return True when ``text`` may be quoted whole under ``rights``."""
    return rights.max_quote_words is None or words_in(text) <= rights.max_quote_words
