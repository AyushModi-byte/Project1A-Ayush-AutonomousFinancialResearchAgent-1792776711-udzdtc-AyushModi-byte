"""Record and replay HTTP interactions as JSON cassettes (PRD §69-§70; Blueprint §11).

A cassette is a list of interactions, each a request fingerprint and the response that came back.
On replay respx answers from the file; on record the real request goes out, the response is scrubbed
and appended.

**Matching is on method + scrubbed URL, in order of first appearance.** A request is matched to the
first unconsumed interaction with the same fingerprint, so a test that calls the same endpoint three
times replays the three recorded responses in sequence. Matching on the *scrubbed* URL is what makes
replay work without a key configured: the recording wrote ``apikey=***``, and the replaying client's
real-or-dummy key is scrubbed the same way before lookup.

**Why order matters, rather than matching by body too.** Pagination and retry are both "same URL,
different response", and ordered replay reproduces them exactly. Matching on body would make a
cassette brittle against a client that reorders two JSON keys, which is a change with no behavioural
meaning.

**A miss is an error, never a passthrough.** :class:`CassetteMissError` names the request and the
cassette, so a test that drifts from its fixture fails loudly rather than silently reaching the
network — and ``pytest-socket`` would block it anyway, which is the second, independent guarantee.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Self
from unittest.mock import patch

import httpx
import respx

from tests.cassettes.scrub import scrub_body, scrub_headers, scrub_url

__all__ = [
    "RECORD_ENV_VAR",
    "Cassette",
    "CassetteInteraction",
    "CassetteMissError",
    "CassetteMode",
    "cassette_path",
    "current_mode",
    "fixtures_root",
    "play",
]

#: Set to ``1`` to record. Anything else, including unset, replays.
RECORD_ENV_VAR: Final[str] = "ARA_RECORD"

#: Headers that describe how a body travelled, not what it contains. Dropped on capture because the
#: stored body is already decoded.
_WIRE_ENCODING_HEADERS: Final[frozenset[str]] = frozenset(
    {"content-encoding", "content-length", "transfer-encoding"}
)

#: Cassette file format version, so a later format change can be detected rather than mis-parsed.
CASSETTE_VERSION: Final[int] = 1


class CassetteMode(StrEnum):
    """Whether a cassette is being read or written."""

    REPLAY = "replay"
    RECORD = "record"


class CassetteMissError(AssertionError):
    """A request arrived that the cassette has no unconsumed response for.

    An :class:`AssertionError` rather than an :class:`~ara.errors.AraError`, because this is a
    defect in a *test*, not a runtime condition the system should handle: the production code under
    test never sees it.
    """


def current_mode() -> CassetteMode:
    """Return the mode this process runs in, from :data:`RECORD_ENV_VAR`.

    Replay is the default, so a developer who forgets the flag gets a deterministic offline run
    rather than an unexpected bill against a free tier.
    """
    return CassetteMode.RECORD if os.environ.get(RECORD_ENV_VAR) == "1" else CassetteMode.REPLAY


def fixtures_root() -> Path:
    """Return ``tests/fixtures``, the root of the per-tool cassette layout."""
    return Path(__file__).resolve().parent.parent / "fixtures"


def cassette_path(tool: str, name: str) -> Path:
    """Return the path of cassette ``name`` for ``tool``: ``tests/fixtures/<tool>/<name>.json``."""
    return fixtures_root() / tool / f"{name}.json"


@dataclass(frozen=True, slots=True)
class CassetteInteraction:
    """One recorded request/response pair.

    Args:
        method: Upper-case HTTP method.
        url: Scrubbed request URL, which is also half the match key.
        status_code: Response status.
        response_headers: Scrubbed response headers, lower-cased.
        response_body: Scrubbed response body, as text.
        request_headers: Scrubbed request headers. Kept for diagnosis — a cassette that records the
            SEC ``User-Agent`` documents that the call was made compliantly — and never matched on.
        request_body: Scrubbed request body, same reasoning.
    """

    method: str
    url: str
    status_code: int
    response_headers: Mapping[str, str] = field(default_factory=dict)
    response_body: str = ""
    request_headers: Mapping[str, str] = field(default_factory=dict)
    request_body: str = ""

    @property
    def key(self) -> tuple[str, str]:
        """Return the match key: method and scrubbed URL."""
        return (self.method.upper(), self.url)

    def to_json(self) -> dict[str, Any]:
        """Return the serialisable form written to the cassette file."""
        return {
            "method": self.method.upper(),
            "url": self.url,
            "status_code": self.status_code,
            "request_headers": dict(self.request_headers),
            "request_body": self.request_body,
            "response_headers": dict(self.response_headers),
            "response_body": self.response_body,
        }

    @classmethod
    def from_json(cls, payload: Mapping[str, Any]) -> CassetteInteraction:
        """Rebuild an interaction from a cassette file entry.

        Raises:
            CassetteMissError: If a required field is absent. A truncated cassette is a broken
                fixture, and treating it as an empty one would turn it into a silent network call.
        """
        try:
            return cls(
                method=str(payload["method"]).upper(),
                url=str(payload["url"]),
                status_code=int(payload["status_code"]),
                response_headers=dict(payload.get("response_headers", {})),
                response_body=str(payload.get("response_body", "")),
                request_headers=dict(payload.get("request_headers", {})),
                request_body=str(payload.get("request_body", "")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CassetteMissError(
                f"cassette interaction is malformed: {exc}. Re-record it with "
                f"{RECORD_ENV_VAR}=1 rather than editing it by hand."
            ) from exc

    def to_response(self) -> httpx.Response:
        """Return the stored response as an :class:`httpx.Response`."""
        return httpx.Response(
            status_code=self.status_code,
            headers=dict(self.response_headers),
            content=self.response_body.encode("utf-8"),
        )


class Cassette:
    """A cassette file, readable in replay mode and writable in record mode.

    Args:
        tool: Tool the cassette belongs to, which is also its directory under ``tests/fixtures``.
        name: Cassette name within that directory.
        mode: Replay or record. Defaults to :func:`current_mode`.
    """

    __slots__ = ("_consumed", "_interactions", "mode", "name", "tool")

    def __init__(self, tool: str, name: str, *, mode: CassetteMode | None = None) -> None:
        self.tool = tool
        self.name = name
        self.mode = mode or current_mode()
        self._interactions: list[CassetteInteraction] = []
        self._consumed: set[int] = set()
        if self.mode is CassetteMode.REPLAY:
            self._interactions = self._load()

    @property
    def path(self) -> Path:
        """Return this cassette's file path."""
        return cassette_path(self.tool, self.name)

    @property
    def interactions(self) -> tuple[CassetteInteraction, ...]:
        """Return the interactions held, in file order."""
        return tuple(self._interactions)

    @property
    def unplayed(self) -> tuple[CassetteInteraction, ...]:
        """Return the recorded interactions no request has consumed yet.

        A test can assert this is empty to catch a fixture that has grown stale around a code path
        nothing exercises any more.
        """
        return tuple(
            interaction
            for index, interaction in enumerate(self._interactions)
            if index not in self._consumed
        )

    # ------------------------------------------------------------------ replay
    def match(self, request: httpx.Request) -> httpx.Response:
        """Return the next unconsumed response for ``request``.

        Raises:
            CassetteMissError: If nothing matches, listing what the cassette does hold so the
                mismatch is diagnosable without opening the file.
        """
        wanted = (request.method.upper(), scrub_url(str(request.url)))
        for index, interaction in enumerate(self._interactions):
            if index not in self._consumed and interaction.key == wanted:
                self._consumed.add(index)
                return interaction.to_response()
        keys = dict.fromkeys(interaction.key for interaction in self._interactions)
        available = ", ".join(f"{method} {url}" for method, url in keys)
        raise CassetteMissError(
            f"cassette {self.path} has no unconsumed response for {wanted[0]} {wanted[1]}. "
            f"It holds: {available or '(nothing)'}. "
            f"Re-record with {RECORD_ENV_VAR}=1 if the request has legitimately changed."
        )

    def _load(self) -> list[CassetteInteraction]:
        """Read and validate the cassette file.

        Raises:
            CassetteMissError: If the file is absent, unreadable, or written in a format this code
                does not understand.
        """
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise CassetteMissError(
                f"cassette {self.path} does not exist. Record it with "
                f"{RECORD_ENV_VAR}=1 (this spends free-tier quota), or point the test at an "
                "existing fixture."
            ) from exc
        except OSError as exc:
            raise CassetteMissError(f"cassette {self.path} could not be read: {exc}") from exc
        try:
            document: Any = json.loads(raw)
        except ValueError as exc:
            raise CassetteMissError(f"cassette {self.path} is not valid JSON: {exc}") from exc
        if not isinstance(document, dict):
            raise CassetteMissError(
                f"cassette {self.path} must hold a JSON object at the top level"
            )
        version = document.get("version")
        if version != CASSETTE_VERSION:
            raise CassetteMissError(
                f"cassette {self.path} is version {version!r}, this code reads "
                f"{CASSETTE_VERSION}. Re-record it."
            )
        entries = document.get("interactions")
        if not isinstance(entries, list):
            raise CassetteMissError(f"cassette {self.path} has no 'interactions' list")
        return [CassetteInteraction.from_json(entry) for entry in entries]

    # ------------------------------------------------------------------ record
    def capture(self, request: httpx.Request, response: httpx.Response) -> CassetteInteraction:
        """Scrub and append a live interaction. Record mode only.

        The body is stored *decoded* (``response.text``), so the headers that describe its wire
        encoding are dropped: leaving ``content-encoding: gzip`` beside a plain-text body would make
        replay try to gunzip text and fail. A body that is not valid UTF-8 is refused, because
        storing it as text would silently replace bytes (a Windows-1252 apostrophe becomes U+FFFD)
        and the fixture would no longer be what the provider sent.

        Raises:
            CassetteMissError: If the response body cannot be stored losslessly as text.
        """
        try:
            response.content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CassetteMissError(
                f"{request.method} {scrub_url(str(request.url))} returned a body that is not valid "
                "UTF-8, so it cannot be recorded as text without altering it."
            ) from exc
        headers = {
            name: value
            for name, value in scrub_headers(response.headers).items()
            if name not in _WIRE_ENCODING_HEADERS
        }
        interaction = CassetteInteraction(
            method=request.method.upper(),
            url=scrub_url(str(request.url)),
            status_code=response.status_code,
            response_headers=headers,
            response_body=scrub_body(response.text),
            request_headers=scrub_headers(request.headers),
            request_body=scrub_body(_request_text(request)),
        )
        self._interactions.append(interaction)
        return interaction

    def save(self) -> Path:
        """Write the cassette to disk, creating its tool directory.

        The file is pretty-printed with sorted keys, because a cassette is reviewed in a diff: a
        re-recording that changed only a rate-limit header should show one changed line.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        document = {
            "version": CASSETTE_VERSION,
            "tool": self.tool,
            "name": self.name,
            "interactions": [interaction.to_json() for interaction in self._interactions],
        }
        self.path.write_text(
            json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        return self.path

    def __enter__(self) -> Self:
        """Enter the cassette."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Save on a clean exit from record mode; never save a cassette from a failed run."""
        if self.mode is CassetteMode.RECORD and exc_info[0] is None:
            self.save()


def _request_text(request: httpx.Request) -> str:
    """Return a request's body as text, empty when it has none or is not decodable."""
    try:
        return request.content.decode("utf-8")
    except (UnicodeDecodeError, httpx.RequestNotRead):
        return ""


@contextmanager
def _recording(cassette: Cassette) -> Iterator[None]:
    """Capture real traffic by wrapping :class:`httpx.AsyncHTTPTransport` for the block's duration.

    respx's own ``pass_through`` cannot do this: it forwards the request but hands back a call with
    no response, so nothing is ever captured (found in P07 - the only test of that path was
    live-marked and skipped, so P06 shipped it unexercised). Wrapping the transport sees the real
    response as it is produced. The body is read here so it can be stored; httpx then serves the
    already-read content to the caller, which is why a streamed download still works.
    """
    original = httpx.AsyncHTTPTransport.handle_async_request

    async def recording(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        response = await original(self, request)
        await response.aread()
        cassette.capture(request, response)
        return response

    with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", recording):
        yield


@contextmanager
def play(tool: str, name: str, *, mode: CassetteMode | None = None) -> Iterator[Cassette]:
    """Route httpx traffic through cassette ``name`` for ``tool``.

    In replay mode every request is answered from the file and nothing reaches the network. In
    record mode requests pass through to the real provider, each response is scrubbed and captured
    as it arrives, and the cassette's own exit writes the file - only if the block did not raise.

    Args:
        tool: Cassette directory under ``tests/fixtures``.
        name: Cassette file name, without the extension.
        mode: Overrides :func:`current_mode`, which lets a test exercise both paths in one run.

    Yields:
        The :class:`Cassette`, so a test can assert on what was replayed or captured.
    """
    cassette = Cassette(tool, name, mode=mode)
    with cassette:
        if cassette.mode is CassetteMode.RECORD:
            with _recording(cassette):
                yield cassette
            return
        with respx.mock(assert_all_called=False) as router:
            router.route().mock(side_effect=cassette.match)
            yield cassette
