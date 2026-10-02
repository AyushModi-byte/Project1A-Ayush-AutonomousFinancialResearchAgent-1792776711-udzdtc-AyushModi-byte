"""Recorded-fixture (cassette) infrastructure for offline integration tests (PRD §69-§70).

Lives under ``tests/`` because CLAUDE.md §0.2 permits recorded fixtures and test doubles only here.
No production package imports it: a replayed response must never be reachable from a production
code path, or a run could report a cassette as live data.

The engine is built on **respx**, not vcrpy (ADR-024): every client in this project is
:class:`httpx.AsyncClient` (ADR-014), respx intercepts at the httpx transport layer, and it is
already a dev dependency.

Two modes, and the default is the safe one:

* **replay** (default) — the cassette on disk answers the request. No socket is opened, which
  ``pytest-socket`` enforces independently, so a missing cassette fails the test rather than quietly
  reaching the internet.
* **record** (``ARA_RECORD=1``) — the real request goes out, the response is scrubbed and written to
  ``tests/fixtures/<tool>/<name>.json``. Recording spends free-tier quota, so it is opt-in per run
  and never happens in CI.
"""

from tests.cassettes.cassette import (
    Cassette,
    CassetteInteraction,
    CassetteMissError,
    CassetteMode,
    cassette_path,
    current_mode,
    fixtures_root,
    play,
)
from tests.cassettes.scrub import (
    REDACTED,
    SENSITIVE_HEADERS,
    SENSITIVE_QUERY_PARAMS,
    scrub_body,
    scrub_headers,
    scrub_url,
)

__all__ = [
    "REDACTED",
    "SENSITIVE_HEADERS",
    "SENSITIVE_QUERY_PARAMS",
    "Cassette",
    "CassetteInteraction",
    "CassetteMissError",
    "CassetteMode",
    "cassette_path",
    "current_mode",
    "fixtures_root",
    "play",
    "scrub_body",
    "scrub_headers",
    "scrub_url",
]
