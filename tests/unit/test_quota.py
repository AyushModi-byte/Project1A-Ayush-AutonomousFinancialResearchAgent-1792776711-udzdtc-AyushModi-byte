"""Tests for the persisted usage counters (:mod:`ara.quota`).

The counters are the only thing standing between a development loop and an exhausted free tier, so
the two properties that matter most are that they *persist* across a process restart and that their
windows roll over on the provider's calendar (UTC), not the developer's.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from ara.errors import ConfigError
from ara.quota import MEMORY_DB, QuotaSnapshot, QuotaStore, period_label
from tests.fixtures.tools import FakeClock


@pytest.fixture
def clock() -> FakeClock:
    """A hand-advanced clock starting mid-day so a day boundary can be crossed deliberately."""
    return FakeClock(datetime(2026, 10, 2, 12, 0, tzinfo=UTC))


@pytest.fixture
def store(clock: FakeClock) -> Iterator[QuotaStore]:
    """An in-memory quota store, closed on teardown."""
    instance = QuotaStore(MEMORY_DB, clock=clock)
    yield instance
    with contextlib.suppress(sqlite3.Error):
        instance.close()


# --------------------------------------------------------------------------- windows
def test_a_day_label_is_the_utc_date() -> None:
    """A window keyed on local midnight would drift out of step with the provider's counter."""
    assert period_label("day", datetime(2026, 10, 2, 23, 59, tzinfo=UTC)) == "2026-10-02"


def test_a_month_label_is_the_utc_month() -> None:
    """Tavily's credit pool is monthly, so the month label has to exist and be UTC."""
    assert period_label("month", datetime(2026, 10, 2, 12, 0, tzinfo=UTC)) == "2026-10"


def test_a_non_utc_instant_is_converted_before_labelling() -> None:
    """05:00 on the 3rd at UTC+05:30 is still the 2nd in UTC, and must label as such."""
    india = timezone(timedelta(hours=5, minutes=30))
    assert period_label("day", datetime(2026, 10, 3, 5, 0, tzinfo=india)) == "2026-10-02"


def test_an_unknown_window_is_a_config_error() -> None:
    """Guessing a window would silently meter a provider against the wrong period."""
    with pytest.raises(ConfigError, match="unknown quota window"):
        period_label("fortnight", datetime(2026, 10, 2, tzinfo=UTC))


# --------------------------------------------------------------------------- counting
def test_an_unseen_counter_reads_zero(store: QuotaStore) -> None:
    """A provider never called has spent nothing."""
    assert store.used("fmp", "requests", "day") == 0


def test_add_accumulates_and_returns_the_new_total(store: QuotaStore) -> None:
    """The ordinary path."""
    assert store.add("fmp", "requests", "day", 3) == 3
    assert store.add("fmp", "requests", "day", 2) == 5


def test_adding_zero_does_not_create_a_row(store: QuotaStore) -> None:
    """A local tool spending no quota must not appear to have used the provider."""
    assert store.add("fmp", "requests", "day", 0) == 0
    assert store.used("fmp", "requests", "day") == 0


def test_counters_are_separate_per_metric(store: QuotaStore) -> None:
    """Requests and credits are different allowances; Tavily bills the latter (ERROR_LOG R8)."""
    store.add("tavily", "requests", "day", 5)
    store.add("tavily", "credits", "month", 2)
    assert store.used("tavily", "requests", "day") == 5
    assert store.used("tavily", "credits", "month") == 2


def test_counters_are_separate_per_provider(store: QuotaStore) -> None:
    """One provider's spend must not deplete another's allowance."""
    store.add("fmp", "requests", "day", 5)
    assert store.used("tavily", "requests", "day") == 0


def test_a_daily_counter_resets_on_the_next_utc_day(store: QuotaStore, clock: FakeClock) -> None:
    """The provider's day rolls over, so ours must too, or the run stops early every day."""
    store.add("fmp", "requests", "day", 250)
    clock.advance(12 * 3600)  # 2026-10-03 00:00 UTC
    assert store.used("fmp", "requests", "day") == 0


def test_a_monthly_counter_survives_a_day_boundary(store: QuotaStore, clock: FakeClock) -> None:
    """A monthly credit pool must not reset at midnight."""
    store.add("tavily", "credits", "month", 10)
    clock.advance(36 * 3600)
    assert store.used("tavily", "credits", "month") == 10


def test_a_monthly_counter_resets_in_the_next_month(store: QuotaStore, clock: FakeClock) -> None:
    """And it does reset when the month turns."""
    store.add("tavily", "credits", "month", 10)
    clock.advance(31 * 24 * 3600)
    assert store.used("tavily", "credits", "month") == 0


# --------------------------------------------------------------------------- blocks
def test_a_block_is_reported_with_its_window_and_reason(store: QuotaStore) -> None:
    """Gemini publishes no RPD (TD-012), so a 429 naming a spent allowance is the only signal."""
    store.block("gemini", "day", "429: free-tier quota exceeded")
    blocked = store.blocked_reason("gemini")
    assert blocked is not None
    window, reason = blocked
    assert window == "day"
    assert "quota exceeded" in reason


def test_an_unblocked_provider_reports_nothing(store: QuotaStore) -> None:
    """The ordinary case must not look blocked."""
    assert store.blocked_reason("fmp") is None


def test_a_daily_block_expires_with_its_day(store: QuotaStore, clock: FakeClock) -> None:
    """A spent allowance comes back; a block that outlived its window would strand the provider."""
    store.block("gemini", "day", "quota exceeded")
    clock.advance(12 * 3600)
    assert store.blocked_reason("gemini") is None


def test_a_long_block_reason_is_truncated(store: QuotaStore) -> None:
    """A provider dumping a request body into its error must not bloat the database."""
    store.block("gemini", "day", "x" * 1000)
    blocked = store.blocked_reason("gemini")
    assert blocked is not None
    assert len(blocked[1]) == 300


def test_reblocking_replaces_rather_than_duplicates(store: QuotaStore) -> None:
    """The primary key is (provider, window, period), so a second 429 updates the reason."""
    store.block("gemini", "day", "first")
    store.block("gemini", "day", "second")
    blocked = store.blocked_reason("gemini")
    assert blocked == ("day", "second")


# --------------------------------------------------------------------------- persistence
def test_counters_persist_across_a_process_restart(tmp_path: Path, clock: FakeClock) -> None:
    """The headline requirement: a re-run must not re-spend yesterday's allowance."""
    path = tmp_path / "nested" / "budget.sqlite3"
    with QuotaStore(path, clock=clock) as first:
        first.add("fmp", "requests", "day", 200)
        first.block("gemini", "day", "quota exceeded")
    with QuotaStore(path, clock=clock) as second:
        assert second.used("fmp", "requests", "day") == 200
        assert second.blocked_reason("gemini") is not None


def test_opening_an_unusable_database_is_fatal(tmp_path: Path) -> None:
    """Unlike a cache failure, an unmetered external call is exactly what this prevents."""
    blocker = tmp_path / "budget.sqlite3"
    blocker.mkdir()
    with pytest.raises(ConfigError, match="must be metered"):
        QuotaStore(blocker)


# --------------------------------------------------------------------------- reset
def test_reset_clears_one_provider_only(store: QuotaStore) -> None:
    """An operator fixing one provider's bookkeeping must not grant the others a fresh allowance."""
    store.add("fmp", "requests", "day", 5)
    store.add("tavily", "credits", "month", 5)
    store.block("fmp", "day", "x")
    store.reset("fmp")
    assert store.used("fmp", "requests", "day") == 0
    assert store.blocked_reason("fmp") is None
    assert store.used("tavily", "credits", "month") == 5


def test_reset_clears_everything_when_no_provider_is_named(store: QuotaStore) -> None:
    """The deliberate full reset."""
    store.add("fmp", "requests", "day", 5)
    store.add("tavily", "credits", "month", 5)
    store.reset()
    assert store.used("fmp", "requests", "day") == 0
    assert store.used("tavily", "credits", "month") == 0


# --------------------------------------------------------------------------- snapshot
def test_a_snapshot_reports_remaining_against_a_published_limit() -> None:
    """What the report's disclosure section shows for a measurable provider."""
    snapshot = QuotaSnapshot(
        "fmp",
        used={"requests": 50},
        limits={"requests": 250},
        blocked=False,
        blocked_reason=None,
    )
    assert snapshot.remaining == {"requests": 200}
    assert snapshot.measurable is True


def test_an_unpublished_limit_gives_remaining_none_not_zero_and_not_infinity() -> None:
    """A null limit means unmeasurable (TD-012); reporting a number would be an invention."""
    snapshot = QuotaSnapshot(
        "gemini",
        used={"requests": 10},
        limits={"requests": None},
        blocked=False,
        blocked_reason=None,
    )
    assert snapshot.remaining == {"requests": None}
    assert snapshot.measurable is False


def test_remaining_never_goes_negative() -> None:
    """An over-spend recorded after the fact must not read as a negative allowance."""
    snapshot = QuotaSnapshot(
        "fmp", used={"requests": 300}, limits={"requests": 250}, blocked=False, blocked_reason=None
    )
    assert snapshot.remaining == {"requests": 0}


def test_a_snapshot_serialises_for_the_trace_and_the_report() -> None:
    """The disclosure section reads this dict, so its keys are part of the contract."""
    snapshot = QuotaSnapshot(
        "tavily",
        used={"credits": 10},
        limits={"credits": 1000},
        blocked=True,
        blocked_reason="429",
    )
    payload = snapshot.as_dict()
    assert payload["provider"] == "tavily"
    assert payload["remaining"] == {"credits": 990}
    assert payload["blocked"] is True
    assert payload["blocked_reason"] == "429"
