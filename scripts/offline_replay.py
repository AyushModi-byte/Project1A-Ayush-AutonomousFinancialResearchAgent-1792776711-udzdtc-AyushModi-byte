"""Offline replay of the recorded cassettes, for ``ara research --offline-replay`` (P25).

The repository holds recordings of real provider responses (``tests/fixtures/<tool>/<name>.json``,
made by the ``scripts/record_*`` tools). This module pools every one of them behind a single HTTP
interception so the whole graph can run end to end with no network and no API key - the validation
run of P25 and a way to see the system work on a machine with no credentials.

**This is replay, not live data, and the run says so.** The mode is carried in the run options and
printed on the summary banner. The cassettes were recorded on earlier dates, so their contents are
historical; nothing here refreshes them. That is also why replay lives in ``scripts/`` (operator
tooling, like the recorders) and the library packages never import it: a replayed response must not
be reachable from a code path that could report it as live (``tests/cassettes`` module note,
ADR-024).

**A request with no recording behaves like an unreachable network**, not like a test failure: the
pool raises :class:`httpx.ConnectError`, so the provider layer classifies it as a transient failure
and the tool reports an error result. The run then shows exactly which sources had no recording -
:attr:`ReplayPool.misses` - instead of crashing or inventing data.

**Dummy credentials.** Providers skip themselves when their key is absent, which would hide the
recorded FMP responses. :func:`offline_settings` therefore supplies placeholder values; they never
leave the process (no socket is opened) and are scrubbed from URLs before matching, as at recording.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

import httpx
import respx
import yaml
from pydantic import SecretStr

from ara.config import Settings, project_root
from ara.errors import ConfigError
from tests.cassettes import Cassette, CassetteMissError, CassetteMode, fixtures_root
from tests.cassettes.cassette import CASSETTE_VERSION

__all__ = ["ReplayPool", "offline_settings", "replay_all", "replay_farm", "replay_run"]

#: Placeholder contact address and key; see the module docstring.
_PLACEHOLDER_EMAIL = "offline-replay@example.invalid"
_PLACEHOLDER_KEY = "offline-replay-placeholder"


@dataclass(slots=True)
class ReplayPool:
    """Every recorded cassette behind one matcher."""

    cassettes: list[Cassette] = field(default_factory=list)
    served: list[str] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)

    def match(self, request: httpx.Request) -> httpx.Response:
        """Answer from the first cassette holding an unconsumed recording for ``request``.

        Raises:
            httpx.ConnectError: No cassette has one - the request behaves as if offline.
        """
        label = f"{request.method} {request.url.copy_with(query=None)}"
        for cassette in self.cassettes:
            try:
                response = cassette.match(request)
            except CassetteMissError:
                continue
            self.served.append(f"{label} <- {cassette.tool}/{cassette.name}")
            return response
        self.misses.append(label)
        raise httpx.ConnectError(
            f"offline replay: no recorded response for {label}", request=request
        )


def _is_cassette(path: Path) -> bool:
    """Return True when ``path`` is a cassette file (other fixtures are plain data)."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (
        isinstance(document, dict)
        and document.get("version") == CASSETTE_VERSION
        and isinstance(document.get("interactions"), list)
    )


def _excluded(config_dir: Path | None) -> tuple[str, ...]:
    """Return the name patterns of failure-path cassettes (``config/offline_replay.yaml``)."""
    path = (config_dir or project_root() / "config") / "offline_replay.yaml"
    try:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        patterns = document["exclude"]
    except (OSError, yaml.YAMLError, KeyError, TypeError) as exc:
        raise ConfigError(f"cannot read {path.name}: {exc}", context={"path": str(path)}) from exc
    return tuple(str(p) for p in patterns)


def load_pool(root: Path | None = None, config_dir: Path | None = None) -> ReplayPool:
    """Load every success-path cassette under ``root`` (default ``tests/fixtures``), in order."""
    base = root or fixtures_root()
    skip = _excluded(config_dir)
    pool = ReplayPool()
    for path in sorted(base.glob("*/*.json")):
        if any(fnmatch(path.stem, pattern) for pattern in skip):
            continue
        if _is_cassette(path):
            pool.cassettes.append(Cassette(path.parent.name, path.stem, mode=CassetteMode.REPLAY))
    return pool


@contextmanager
def replay_all(root: Path | None = None) -> Iterator[ReplayPool]:
    """Route all httpx traffic in the block to the pooled cassettes.

    Also tells the Hugging Face hub client to stay offline, so loading the cached embedding model
    does not spend seconds on requests that could only fail.
    """
    pool = load_pool(root)
    previous = os.environ.get("HF_HUB_OFFLINE")
    os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        with respx.mock(assert_all_called=False) as router:
            router.route().mock(side_effect=pool.match)
            yield pool
    finally:
        if previous is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = previous


def offline_settings(config_dir: Path | None = None) -> Settings:
    """Return settings for an offline run: placeholder credentials and no model keys.

    Provider keys from the environment are deliberately overridden: an offline run must behave the
    same on every machine, and must not be able to spend a quota even if interception failed.
    """
    values: dict[str, object] = {
        "sec_contact_email": _PLACEHOLDER_EMAIL,
        "fmp_api_key": SecretStr(_PLACEHOLDER_KEY),
        "google_api_key": None,
        "groq_api_key": None,
        "openrouter_api_key": None,
        "mistral_api_key": None,
        "tavily_api_key": None,
        "alphavantage_api_key": None,
        "newsapi_key": None,
        "ara_live": False,
        "sentiment_backend": "vader",
    }
    if config_dir is not None:
        values["config_dir"] = config_dir
    return Settings(**values)  # type: ignore[arg-type]


_POOL: ContextVar[ReplayPool | None] = ContextVar("ara_replay_pool", default=None)
_FARM: ContextVar[bool] = ContextVar("ara_replay_farm", default=False)


def _dispatch(request: httpx.Request) -> httpx.Response:
    """Answer from the pool leased to the task that made the request."""
    pool = _POOL.get()
    if pool is None:
        raise httpx.ConnectError("offline replay: no pool is leased to this task", request=request)
    return pool.match(request)


@contextmanager
def replay_farm() -> Iterator[None]:
    """Install the HTTP patch once for runs that overlap; each run leases its own pool.

    ``respx`` patches ``httpx`` for the whole process, so runs that each opened their own
    :func:`replay_all` unpatched one another as they finished, and a shared pool was spent by the
    first runs (every recording is served once). Inside the farm, :func:`replay_run` gives each
    task a private pool behind the one patch.
    """
    previous = os.environ.get("HF_HUB_OFFLINE")
    os.environ["HF_HUB_OFFLINE"] = "1"
    token = _FARM.set(True)
    try:
        with respx.mock(assert_all_called=False) as router:
            router.route().mock(side_effect=_dispatch)
            yield
    finally:
        _FARM.reset(token)
        if previous is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = previous


@contextmanager
def replay_run(root: Path | None = None) -> Iterator[ReplayPool]:
    """The replay for one run: a private pool under the open farm, else :func:`replay_all`."""
    if not _FARM.get():
        with replay_all(root) as pool:
            yield pool
        return
    pool = load_pool(root)
    token = _POOL.set(pool)
    try:
        yield pool
    finally:
        _POOL.reset(token)
