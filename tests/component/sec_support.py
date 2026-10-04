"""Shared helpers for the ``sec_filing_search`` tests (P07).

The recorded SEC traffic is split across cassettes (the 900 KB ticker file once in ``registry``,
each filing set in its own), so a test needs several at a time. :func:`replay` composes them: a
request is answered by the first cassette holding an unconsumed match, and a request none of them
holds is the same loud :class:`~tests.cassettes.CassetteMissError` a single cassette raises.

:func:`replay` also records every request the code under test sent, so a test can assert on what
actually went out (the User-Agent, the number of requests) rather than on what the code intended.

Lives under ``tests/`` because CLAUDE.md §0.2 permits fixtures and doubles only here.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Final

import httpx
import respx

from ara.cache import SqliteCache
from ara.config import Settings, load_budgets_config, load_ttl_config
from ara.models.evidence import ToolResult
from ara.ratelimit import ProviderRateLimiter
from tests.cassettes import Cassette, CassetteMissError, CassetteMode, cassette_path
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.sec_client import TOOL_NAME, EdgarClient
from tools.sec_edgar import SecFilingSearchTool
from tools.sec_html import ParsedDocument, html_to_document
from tools.sec_models import SecFilingArgs

__all__ = [
    "CONTACT",
    "Replay",
    "cassette_document",
    "make_tool",
    "replay",
    "run_tool",
    "sec_limiter",
    "sec_settings",
]

#: Contact address used by every test client. ``example.com`` is reserved, so nothing real is named.
CONTACT: Final[str] = "ara1-tests@example.com"


def sec_settings(**overrides: object) -> Settings:
    """Return settings with a contact address, so the SEC User-Agent can be built."""
    values: dict[str, object] = {"sec_contact_email": CONTACT}
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def sec_limiter(clock: FakeClock, sleeper: FakeSleeper) -> ProviderRateLimiter:
    """Return a limiter built from the repository's real ``config/budgets.yaml``.

    Loaded from the shipped file rather than hand-built, so a test of the pacing is a test of the
    configuration the system actually runs with.
    """
    return ProviderRateLimiter(load_budgets_config(), clock=clock, sleeper=sleeper)


@dataclass
class Replay:
    """What :func:`replay` hands back: the cassettes and every request answered from them."""

    cassettes: list[Cassette]
    requests: list[httpx.Request] = field(default_factory=list)
    #: Fake-clock time of each request, when a clock was given - what a pacing test measures.
    stamps: list[float] = field(default_factory=list)

    def urls(self) -> list[str]:
        """Return the URLs requested, in order."""
        return [str(request.url) for request in self.requests]


@contextmanager
def replay(*names: str, clock: FakeClock | None = None) -> Iterator[Replay]:
    """Answer httpx traffic from the named ``sec_filing_search`` cassettes, in order of holding."""
    state = Replay(
        cassettes=[Cassette(TOOL_NAME, name, mode=CassetteMode.REPLAY) for name in names]
    )

    def answer(request: httpx.Request) -> httpx.Response:
        state.requests.append(request)
        if clock is not None:
            state.stamps.append(clock.monotonic())
        misses: list[str] = []
        for cassette in state.cassettes:
            try:
                return cassette.match(request)
            except CassetteMissError as exc:
                misses.append(str(exc).split(". It holds")[0])
        raise CassetteMissError(
            f"no cassette in {list(names)} holds {request.method} {request.url}: {misses}"
        )

    with respx.mock(assert_all_called=False) as router:
        router.route().mock(side_effect=answer)
        yield state


@asynccontextmanager
async def make_tool(
    clock: FakeClock,
    sleeper: FakeSleeper,
    *,
    settings: Settings | None = None,
) -> AsyncIterator[SecFilingSearchTool]:
    """Build a tool over a real ``httpx`` client (its traffic is intercepted by :func:`replay`)."""
    resolved = settings or sec_settings()
    # A cache, as in production: without one every page of a paged section would re-fetch the index.
    with SqliteCache(":memory:", ttl_config=load_ttl_config(), clock=clock) as cache:
        async with httpx.AsyncClient() as http:
            client = EdgarClient(
                resolved, http=http, limiter=sec_limiter(clock, sleeper), cache=cache, clock=clock
            )
            yield SecFilingSearchTool(client, clock=clock)


async def run_tool(tool: SecFilingSearchTool, **args: Any) -> ToolResult:
    """Validate ``args`` as the registry would, then run the tool."""
    return await tool.run(SecFilingArgs.model_validate(args))


@cache
def cassette_document(name: str) -> ParsedDocument:
    """Independently re-parse the filing stored in cassette ``name``.

    Reads the recorded HTML straight from the cassette file and runs the converter on it, with none
    of the tool in between. A chunk's ``char_span`` is then checked against *this* text, which is
    what makes the span assertions meaningful: they compare two separate parses of the same bytes.
    """
    document = json.loads(cassette_path(TOOL_NAME, name).read_text(encoding="utf-8"))
    bodies = [
        item["response_body"] for item in document["interactions"] if item["url"].endswith(".htm")
    ]
    assert len(bodies) == 1, f"cassette {name} should hold exactly one filing document"
    return html_to_document(bodies[0])
