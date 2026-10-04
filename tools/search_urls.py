"""URL canonicalisation, publication-date parsing and snippet trimming for ``web_search`` (T02).

Three small, pure, deterministic functions that every search provider's output passes through, so
that two providers (or two syndication paths) returning "the same page" are recognised as one result
and every result is shaped alike.

**Canonical URLs** are what de-duplication keys on. Search engines return the same article as
``https://www.example.com/story?utm_source=x#comments``, ``http://example.com/story/`` and
``https://m.example.com/story/amp``. The canonical form lower-cases the host, drops ``www.``/``m.``
/``amp.``, the fragment, user-info, default ports, trailing slashes, an AMP suffix and *tracking*
parameters, and sorts what remains - while keeping every parameter that could select different
content (``?id=7``, ``?page=2``) and any non-default port. It is deliberately conservative:
merging two genuinely different pages is a worse error than keeping a duplicate.

**Publication dates** arrive in three real formats (Tavily news: RFC 822; GDELT:
``20261004T120000Z``; others: ISO 8601). A date that cannot be parsed is ``None``, never a
guess, and a date in the future (clock skew, a scheduled-post page) is rejected rather than
trusted.

**Snippets** are HTML-stripped, whitespace-collapsed and cut at a word boundary, so a result is
never a 4,000-character dump and never ends mid-word.
"""

from __future__ import annotations

import contextlib
import html
import re
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Final
from urllib.parse import SplitResult, parse_qsl, quote, urlencode, urlsplit

__all__ = [
    "DEFAULT_SNIPPET_CHARS",
    "TRACKING_PARAMS",
    "canonicalize_url",
    "host_of",
    "in_range",
    "parse_published_at",
    "trim_snippet",
]

DEFAULT_SNIPPET_CHARS: Final[int] = 500
#: Slack for clock skew between a publisher and us before a date is called "in the future".
_FUTURE_SLACK: Final[timedelta] = timedelta(days=1)

#: Query parameters that identify a *visitor or campaign*, never a document.
TRACKING_PARAMS: Final[frozenset[str]] = frozenset(
    {
        "fbclid", "gclid", "gbraid", "wbraid", "dclid", "msclkid", "yclid", "igshid",
        "mc_cid", "mc_eid", "mkt_tok", "_hsenc", "_hsmi", "ref_src", "ref_url", "cmpid",
        "ocid", "taid", "guccounter", "guce_referrer", "guce_referrer_sig", "spm", "amp",
        "amp_js_v", "outputtype",
    }
)  # fmt: skip
_TRACKING_PREFIXES: Final[tuple[str, ...]] = ("utm_", "pk_", "hsa_")
_HOST_PREFIXES: Final[tuple[str, ...]] = ("www.", "m.", "amp.", "mobile.")
_UNRESERVED_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")
_COMPACT_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})T?(\d{2})(\d{2})(\d{2})Z?$")
_TAG = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"\s+")


def canonicalize_url(url: str) -> str:
    """Return the canonical form of ``url``, the key for de-duplication.

    Raises:
        ValueError: If ``url`` is not an ``http(s)`` URL with a host. A search result with no usable
            address cannot be cited, so the caller drops it and says so.
    """
    text = url.strip()
    if text.startswith("//"):
        text = "https:" + text
    parts = urlsplit(text)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError(f"not an http(s) URL with a host: {url[:80]!r}")

    host = parts.hostname.lower().rstrip(".")
    with contextlib.suppress(UnicodeError):
        host = host.encode("idna").decode("ascii")
    for prefix in _HOST_PREFIXES:
        if host.startswith(prefix) and host.count(".") >= 2:
            host = host[len(prefix) :]
            break

    segments = [seg for seg in _normalise_path(parts.path).split("/") if seg]
    if segments and segments[-1].lower() == "amp":
        segments.pop()
    path = "/" + "/".join(segments)

    kept = sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in TRACKING_PARAMS and not key.lower().startswith(_TRACKING_PREFIXES)
    )
    query = urlencode(kept, quote_via=quote)
    port = _explicit_port(parts)
    return f"https://{host}{port}{path}" + (f"?{query}" if query else "")


def host_of(url: str) -> str:
    """Return the canonical host of ``url`` (see :func:`canonicalize_url`)."""
    return urlsplit(canonicalize_url(url)).hostname or ""


def _explicit_port(parts: SplitResult) -> str:
    """Return ``":port"`` for a non-default port, else ``""``: another port is another server."""
    try:
        port = parts.port
    except ValueError:
        return ""
    return f":{port}" if port not in {None, 80, 443} else ""


def _normalise_path(path: str) -> str:
    """Give equal paths one spelling.

    Escaped *ASCII* unreserved characters are decoded, the hex of every other escape is upper-cased
    and any literal non-ASCII character is escaped as UTF-8. Only unreserved ASCII is decoded:
    decoding ``%2F`` would turn a character *inside* a segment into a separator, and decoding
    ``%C3`` byte by byte would corrupt ``%C3%A9`` (``e`` acute).
    """

    def replace(match: re.Match[str]) -> str:
        code = int(match.group(1), 16)
        char = chr(code)
        if code < 0x80 and (char.isalnum() or char in "-._~"):
            return char
        return "%" + match.group(1).upper()

    return quote(_UNRESERVED_ESCAPE.sub(replace, path), safe="/%:@!$&'()*+,;=-._~")


def parse_published_at(value: object, *, now: datetime) -> tuple[datetime | None, str | None]:
    """Parse a provider's publication date into an aware UTC datetime.

    Args:
        value: The provider's string (RFC 822, ISO 8601, ``YYYYMMDDTHHMMSSZ``, bare date), or None.
        now: The reference time, injected so a test of the future-date rule is deterministic.

    Returns:
        ``(datetime or None, note or None)``. ``None`` with no note means the provider gave no date;
        ``None`` *with* a note means a date was given but unusable, and the note says why.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    if not isinstance(value, str):
        return None, f"unusable publication date of type {type(value).__name__}"
    text = value.strip()
    parsed = _parse_any(text)
    if parsed is None:
        return None, f"unparseable publication date {text[:40]!r}"
    if parsed > now + _FUTURE_SLACK:
        return None, f"publication date {parsed.date().isoformat()} is in the future"
    return parsed, None


def _parse_any(text: str) -> datetime | None:
    compact = _COMPACT_DATE.match(text)
    if compact:
        try:
            year, month, day, hour, minute, second = (int(g) for g in compact.groups())
            return datetime(year, month, day, hour, minute, second, tzinfo=UTC)
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def trim_snippet(text: str | None, limit: int = DEFAULT_SNIPPET_CHARS) -> str:
    """Return ``text`` as a clean snippet of at most ``limit`` characters.

    Tags and entities are removed, whitespace collapsed, and an over-long text is cut at the last
    word boundary and marked with an ellipsis, so a snippet is never mid-word and its truncation is
    visible rather than silent.
    """
    if not text:
        return ""
    cleaned = _SPACES.sub(" ", html.unescape(_TAG.sub(" ", text))).strip()
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[: limit - 1]
    boundary = cut.rfind(" ")
    if boundary > limit // 2:
        cut = cut[:boundary]
    return cut.rstrip(" ,;:-") + "…"


def in_range(moment: datetime, start: date | None, end: date | None) -> bool:
    """Return True when ``moment`` is within the inclusive ``[start, end]`` UTC dates."""
    day = moment.astimezone(UTC).date()
    return (start is None or day >= start) and (end is None or day <= end)
