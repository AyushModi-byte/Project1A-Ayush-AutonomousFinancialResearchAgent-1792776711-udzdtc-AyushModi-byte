"""Tests for the SQLite TTL cache (:mod:`ara.cache`).

Each test names the failure it prevents. The expensive ones to get wrong are TTL arithmetic (a cache
that never expires silently reports last month's revenue as current) and the stale-if-error gate (an
expired entry served without being flagged is an undisclosed stale figure in a report).
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ara.cache import MEMORY_DB, CacheEntry, SqliteCache, cache_key
from ara.config import TtlConfig
from ara.errors import CacheError
from ara.ids import args_fingerprint
from tests.fixtures.tools import FakeClock


@pytest.fixture
def ttl() -> TtlConfig:
    """A TTL config covering a cached class, a never-cached class and the default."""
    return TtlConfig(
        ttl_seconds={"web_search": 3600, "calculation": None, "sec_filing": 2_592_000},
        default_ttl_seconds=86_400,
    )


@pytest.fixture
def clock() -> FakeClock:
    """A hand-advanced clock."""
    return FakeClock()


@pytest.fixture
def cache(ttl: TtlConfig, clock: FakeClock) -> Iterator[SqliteCache]:
    """An in-memory cache on the fake clock, closed on teardown.

    Closing matters even for ``:memory:``: an unclosed connection surfaces as a
    ``ResourceWarning``, and this suite turns warnings into errors.
    """
    instance = SqliteCache(MEMORY_DB, ttl_config=ttl, clock=clock)
    yield instance
    with contextlib.suppress(CacheError):
        instance.close()


# --------------------------------------------------------------------------- keys
def test_cache_key_is_the_same_function_as_the_circular_reasoning_fingerprint() -> None:
    """A key that drifted from the guard's fingerprint would blind one of the two."""
    assert cache_key("echo", {"a": 1}) == args_fingerprint("echo", {"a": 1})


def test_cache_key_ignores_argument_order() -> None:
    """Argument order must not disguise a repeated call as a new one."""
    assert cache_key("echo", {"a": 1, "b": 2}) == cache_key("echo", {"b": 2, "a": 1})


def test_cache_key_distinguishes_tools_with_identical_arguments() -> None:
    """Two tools asked the same question hold two entries, not one."""
    assert cache_key("echo", {"a": 1}) != cache_key("other", {"a": 1})


# --------------------------------------------------------------------------- TTL policy
def test_a_class_mapped_to_null_is_never_stored(cache: SqliteCache) -> None:
    """`calculation` opts out of caching; storing it would add staleness for no saving."""
    assert cache.caches("calculation") is False
    assert cache.set("k" * 16, tool="echo", payload={"v": 1}, cache_class="calculation") is None
    assert cache.size() == 0


def test_a_tool_with_no_cache_class_is_never_stored(cache: SqliteCache) -> None:
    """No declared class means no lifetime, and guessing one is how a stale figure ships."""
    assert cache.ttl_for(None) is None
    assert cache.set("k" * 16, tool="echo", payload={"v": 1}, cache_class=None) is None


def test_an_unknown_class_falls_back_to_the_default_ttl(cache: SqliteCache) -> None:
    """A new class is cached conservatively rather than forever or not at all."""
    assert cache.ttl_for("not_configured") == 86_400


# --------------------------------------------------------------------------- expiry
def test_a_fresh_entry_is_returned(cache: SqliteCache) -> None:
    """The ordinary hit."""
    key = cache_key("echo", {"q": "x"})
    cache.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    hit = cache.get(key)
    assert hit is not None
    assert hit.payload == {"v": 1}
    assert hit.stale is False


def test_an_expired_entry_is_a_miss_by_default(cache: SqliteCache, clock: FakeClock) -> None:
    """Without stale-if-error an expired entry must not be served at all."""
    key = cache_key("echo", {"q": "x"})
    cache.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    clock.advance(3601)
    assert cache.get(key) is None


def test_an_entry_one_second_before_expiry_is_still_fresh(
    cache: SqliteCache, clock: FakeClock
) -> None:
    """Guards the boundary: off-by-one here halves or doubles every lifetime."""
    key = cache_key("echo", {"q": "x"})
    cache.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    clock.advance(3599)
    assert cache.get(key) is not None


def test_expiry_is_exclusive_at_the_boundary(cache: SqliteCache, clock: FakeClock) -> None:
    """At exactly the TTL the entry has expired: `now < expires_at` is the rule."""
    key = cache_key("echo", {"q": "x"})
    cache.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    clock.advance(3600)
    assert cache.get(key) is None


def test_stale_if_error_returns_the_entry_flagged(cache: SqliteCache, clock: FakeClock) -> None:
    """An expired entry may be served, but only marked stale so the report can disclose it."""
    key = cache_key("echo", {"q": "x"})
    cache.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    clock.advance(7200)
    hit = cache.get(key, allow_stale=True)
    assert hit is not None
    assert hit.stale is True
    assert hit.payload == {"v": 1}


def test_allow_stale_does_not_flag_an_entry_that_is_still_fresh(cache: SqliteCache) -> None:
    """`stale` must mean "served past expiry", not "asked for leniently"."""
    key = cache_key("echo", {"q": "x"})
    cache.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    hit = cache.get(key, allow_stale=True)
    assert hit is not None
    assert hit.stale is False


def test_a_missing_key_is_a_miss_even_with_allow_stale(cache: SqliteCache) -> None:
    """Nothing is invented when there is nothing stored."""
    assert cache.get(cache_key("echo", {"nope": True}), allow_stale=True) is None


# --------------------------------------------------------------------------- invalidation
def test_invalidate_removes_one_entry(cache: SqliteCache) -> None:
    """Targeted eviction."""
    key = cache_key("echo", {"q": "x"})
    cache.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    assert cache.invalidate(key) is True
    assert cache.get(key) is None
    assert cache.invalidate(key) is False


def test_invalidate_tool_removes_only_that_tools_entries(cache: SqliteCache) -> None:
    """A tool whose upstream changed shape is evicted without clearing everything else."""
    mine = cache_key("echo", {"q": "x"})
    theirs = cache_key("other", {"q": "x"})
    cache.set(mine, tool="echo", payload={"v": 1}, cache_class="web_search")
    cache.set(theirs, tool="other", payload={"v": 2}, cache_class="web_search")
    assert cache.invalidate_tool("echo") == 1
    assert cache.get(mine) is None
    assert cache.get(theirs) is not None


def test_purge_expired_keeps_fresh_entries(cache: SqliteCache, clock: FakeClock) -> None:
    """Maintenance evicts the dead and nothing else."""
    old = cache_key("echo", {"q": "old"})
    cache.set(old, tool="echo", payload={"v": 1}, cache_class="web_search")
    clock.advance(3601)
    new = cache_key("echo", {"q": "new"})
    cache.set(new, tool="echo", payload={"v": 2}, cache_class="web_search")
    assert cache.purge_expired() == 1
    assert cache.get(new) is not None


def test_a_read_does_not_purge_the_entry_stale_if_error_would_need(
    cache: SqliteCache, clock: FakeClock
) -> None:
    """Eviction is a maintenance action, never a side effect of a miss."""
    key = cache_key("echo", {"q": "x"})
    cache.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    clock.advance(7200)
    assert cache.get(key) is None
    assert cache.get(key, allow_stale=True) is not None


# --------------------------------------------------------------------------- persistence
def test_entries_survive_reopening_the_database(
    tmp_path: Path, ttl: TtlConfig, clock: FakeClock
) -> None:
    """The quota the cache protects is persistent, so the cache has to outlive the process."""
    path = tmp_path / "nested" / "cache.sqlite3"
    key = cache_key("echo", {"q": "x"})
    with SqliteCache(path, ttl_config=ttl, clock=clock) as first:
        first.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    with SqliteCache(path, ttl_config=ttl, clock=clock) as second:
        hit = second.get(key)
    assert hit is not None
    assert hit.payload == {"v": 1}


def test_the_parent_directory_is_created(tmp_path: Path, ttl: TtlConfig) -> None:
    """A fresh checkout has no data directory; the cache must not require one to exist."""
    path = tmp_path / "a" / "b" / "cache.sqlite3"
    SqliteCache(path, ttl_config=ttl).close()
    assert path.exists()


# --------------------------------------------------------------------------- failure modes
def test_a_payload_that_cannot_be_serialised_is_a_cache_error(cache: SqliteCache) -> None:
    """Silently dropping it would make the cache lie about what it stored."""
    with pytest.raises(CacheError, match="not JSON-serialisable"):
        cache.set(
            cache_key("echo", {"q": "x"}),
            tool="echo",
            payload={"when": object()},
            cache_class="web_search",
        )


def test_a_corrupt_row_raises_rather_than_silently_missing(
    tmp_path: Path, ttl: TtlConfig, clock: FakeClock
) -> None:
    """A cache that had stopped working must not look like a cache that was merely empty."""
    path = tmp_path / "cache.sqlite3"
    key = cache_key("echo", {"q": "x"})
    with SqliteCache(path, ttl_config=ttl, clock=clock) as cache:
        cache.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute("UPDATE cache_entries SET payload = ? WHERE key = ?", ("{not json", key))
        conn.commit()
    with (
        SqliteCache(path, ttl_config=ttl, clock=clock) as cache,
        pytest.raises(CacheError, match="unreadable JSON"),
    ):
        cache.get(key)


def test_a_row_holding_a_json_array_is_rejected(
    tmp_path: Path, ttl: TtlConfig, clock: FakeClock
) -> None:
    """The payload contract is an object; a list would break every consumer downstream."""
    path = tmp_path / "cache.sqlite3"
    key = cache_key("echo", {"q": "x"})
    with SqliteCache(path, ttl_config=ttl, clock=clock) as cache:
        cache.set(key, tool="echo", payload={"v": 1}, cache_class="web_search")
    with contextlib.closing(sqlite3.connect(path)) as conn:
        conn.execute(
            "UPDATE cache_entries SET payload = ? WHERE key = ?", (json.dumps([1, 2]), key)
        )
        conn.commit()
    with (
        SqliteCache(path, ttl_config=ttl, clock=clock) as cache,
        pytest.raises(CacheError, match="expected an object"),
    ):
        cache.get(key)


def test_opening_a_database_on_an_unusable_path_is_a_cache_error(tmp_path: Path) -> None:
    """A directory where the file should be is a configuration mistake worth naming."""
    blocker = tmp_path / "cache.sqlite3"
    blocker.mkdir()
    with pytest.raises(CacheError, match="could not be opened"):
        SqliteCache(blocker, ttl_config=TtlConfig(ttl_seconds={}))


def test_reading_a_closed_cache_is_a_cache_error(cache: SqliteCache) -> None:
    """A closed connection reports a cache error rather than a raw sqlite3 exception."""
    cache.close()
    with pytest.raises(CacheError):
        cache.get(cache_key("echo", {"q": "x"}))


def test_counting_a_closed_cache_is_a_cache_error(cache: SqliteCache) -> None:
    """Same contract on the count path."""
    cache.close()
    with pytest.raises(CacheError, match="count failed"):
        cache.size()


# --------------------------------------------------------------------------- entry model
def test_a_naive_timestamp_is_rejected() -> None:
    """Expiry is unanswerable without a timezone, so a naive stamp cannot be stored."""
    with pytest.raises(ValueError, match="timezone-aware"):
        CacheEntry(
            key="k" * 16,
            tool="echo",
            payload={},
            stored_at=datetime(2026, 10, 2, 12, 0),  # naive on purpose
        )


def test_an_entry_with_no_expiry_is_always_fresh() -> None:
    """`expires_at=None` is "never expires", which only a deliberate config produces."""
    entry = CacheEntry(
        key="k" * 16, tool="echo", payload={}, stored_at=datetime(2026, 1, 1, tzinfo=UTC)
    )
    assert entry.is_fresh(datetime(2030, 1, 1, tzinfo=UTC)) is True


def test_age_is_never_negative() -> None:
    """A clock correction must not produce a negative age that breaks staleness arithmetic."""
    stored = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
    entry = CacheEntry(key="k" * 16, tool="echo", payload={}, stored_at=stored)
    assert entry.age_seconds(stored - timedelta(hours=1)) == 0.0


# --------------------------------------------------------------------------- concurrency
def test_the_cache_is_safe_under_concurrent_writers(ttl: TtlConfig, clock: FakeClock) -> None:
    """Tool calls run in parallel, so a shared connection must not corrupt or raise."""
    cache = SqliteCache(MEMORY_DB, ttl_config=ttl, clock=clock)
    errors: list[BaseException] = []

    def write(index: int) -> None:
        try:
            for step in range(20):
                key = cache_key("echo", {"worker": index, "step": step})
                cache.set(key, tool="echo", payload={"v": step}, cache_class="web_search")
                cache.get(key)
        except BaseException as exc:  # noqa: BLE001 - the assertion is that none escape
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert cache.size() == 8 * 20
    cache.close()
