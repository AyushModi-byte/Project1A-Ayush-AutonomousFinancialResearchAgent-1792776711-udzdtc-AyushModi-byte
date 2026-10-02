"""Scrubbing a cassette before it touches the disk.

A cassette is a *real* captured response, so the capture carries real credentials: the key in an
``Authorization`` header, the key FMP and Gemini take as a query parameter, and whatever a provider
echoes back in its body. Those files are committed, so the scrubber is the only thing standing
between a recording session and a key in git history.

Three rules, applied before the file is written and asserted again on load:

1. **Headers** on an allow-by-default basis, with a deny list of the ones that carry credentials.
   A deny list is right here rather than an allow list, because a cassette's value is in the
   *incidental* headers — ``x-ratelimit-remaining``, ``content-encoding``, a redirect ``location`` —
   and an allow list would silently drop the thing the test was recorded to exercise.
2. **URL query parameters** whose name is sensitive by :func:`ara.logging.is_sensitive_key`, plus
   the provider-specific names that do not tokenise into an obvious word (``apikey``, ``token``).
3. **Bodies and everything else** through :func:`ara.logging.redact`, which masks by sensitive key
   *and* by registered secret value. Reusing it rather than writing a second matcher is deliberate:
   two redaction implementations would drift, and the one guarding the cassettes would be the less
   exercised of the two (CLAUDE.md §2).

:func:`ara.logging.register_secret` is what makes rule 3 catch a key the other rules cannot see — a
credential embedded mid-string in a URL, or echoed inside a provider's error text. The recording
fixture registers every configured key before the first request goes out.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Final
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ara.logging import is_sensitive_key, redact

__all__ = [
    "REDACTED",
    "SENSITIVE_HEADERS",
    "SENSITIVE_QUERY_PARAMS",
    "scrub_body",
    "scrub_headers",
    "scrub_url",
]

#: Replacement written in place of a credential. Matches what :mod:`ara.logging` emits, so a
#: cassette and a log line read the same way.
REDACTED: Final[str] = "***"

#: Headers never written to a cassette, lower-cased. ``cookie`` and ``set-cookie`` are here
#: because a session cookie is a bearer credential in everything but name.
SENSITIVE_HEADERS: Final[frozenset[str]] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-goog-api-key",
        "api-key",
        "x-auth-token",
    }
)

#: Query parameter names scrubbed on top of anything :func:`ara.logging.is_sensitive_key` flags.
#: ``key`` is how Gemini takes its credential and ``apikey`` is how FMP does
#: (docs/API_VIABILITY.md §3, §5), so both appear in a real recorded URL.
SENSITIVE_QUERY_PARAMS: Final[frozenset[str]] = frozenset({"key", "apikey", "api_key", "token"})


def scrub_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Return ``headers`` with credential-bearing values replaced.

    Names are lower-cased on the way out, so a cassette recorded against a provider that sends
    ``X-RateLimit-Remaining`` and one that sends ``x-ratelimit-remaining`` compare equal.
    """
    scrubbed: dict[str, str] = {}
    for name, value in headers.items():
        lowered = name.lower()
        if lowered in SENSITIVE_HEADERS or is_sensitive_key(lowered):
            scrubbed[lowered] = REDACTED
        else:
            scrubbed[lowered] = value
    return scrubbed


def scrub_url(url: str) -> str:
    """Return ``url`` with sensitive query-parameter values replaced.

    The path is left alone. A credential in a path segment cannot be found structurally, so that
    case is covered by the registered-secret pass in :func:`scrub_body` rather than by guessing
    which segment is a key.
    """
    parts = urlsplit(url)
    if not parts.query:
        return url
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    cleaned = [(name, REDACTED if _is_secret_param(name) else value) for name, value in pairs]
    return urlunsplit(parts._replace(query=urlencode(cleaned)))


def _is_secret_param(name: str) -> bool:
    """Return True when a query parameter's value is a credential."""
    return name.lower() in SENSITIVE_QUERY_PARAMS or is_sensitive_key(name)


def scrub_body(body: str) -> str:
    """Return ``body`` with credentials masked, preserving JSON structure where there is one.

    A JSON body is parsed so that :func:`ara.logging.redact` can mask by *key* as well as by value —
    that is what catches a provider echoing ``{"api_key": "..."}`` back in an error. A body that is
    not JSON is still passed through the value-based pass, so a form-encoded or plain-text payload
    containing a registered secret is scrubbed too.
    """
    try:
        parsed: Any = json.loads(body)
    except (TypeError, ValueError):
        masked_text = redact(body)
        return masked_text if isinstance(masked_text, str) else str(masked_text)
    masked = redact(parsed)
    return json.dumps(masked, sort_keys=True, separators=(",", ":"))
