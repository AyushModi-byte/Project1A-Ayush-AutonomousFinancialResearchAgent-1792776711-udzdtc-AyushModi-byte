"""Persisted free-tier usage counters (ADR-005, ADR-006).

Split out of :mod:`ara.budget` because persistence and policy answer different questions and have
different failure modes. This module knows only how to count: how many requests, tokens or credits
a provider has consumed in the current UTC day or month, and whether the provider has told us its
allowance is spent. :mod:`ara.budget` decides what to do about it.

Why SQLite and why UTC. The allowance outlives the process — a development loop that forgot
yesterday's spend would exhaust a monthly credit pool in an afternoon — and the provider's own
counters roll over on *its* calendar, so a window keyed on local midnight would drift out of
agreement with the thing it is tracking.

The ``provider_blocks`` table is the honest answer to an unmeasurable quota. Google publishes no
free-tier RPD for Gemini and returns no quota headers (TD-012), so the only evidence that the
allowance is spent is the provider saying so; recording that stops the rest of a run from
re-discovering the same 429 once per call.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Self

from ara.clock import Clock, SystemClock
from ara.errors import ConfigError

__all__ = ["MEMORY_DB", "QuotaSnapshot", "QuotaStore", "period_label"]

#: In-memory database name, used by tests and dry runs.
MEMORY_DB: Final[str] = ":memory:"

#: Which window each (metric, limit field) pair rolls over on. ``credits`` exists because Tavily
#: bills searches in credits, not requests, and one search can cost more than one (ERROR_LOG R8).
LIMIT_FIELDS: Final[tuple[tuple[str, str, str], ...]] = (
    ("requests", "day", "requests_per_day"),
    ("tokens", "day", "tokens_per_day"),
    ("credits", "month", "credits_per_month"),
)

_SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS provider_usage (
    provider TEXT NOT NULL,
    metric   TEXT NOT NULL,
    window   TEXT NOT NULL,
    period   TEXT NOT NULL,
    used     INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (provider, metric, window, period)
);
CREATE TABLE IF NOT EXISTS provider_blocks (
    provider TEXT NOT NULL,
    window   TEXT NOT NULL,
    period   TEXT NOT NULL,
    reason   TEXT NOT NULL,
    blocked_at TEXT NOT NULL,
    PRIMARY KEY (provider, window, period)
);
"""


def period_label(window: str, now: datetime) -> str:
    """Return the period label a usage row belongs to.

    Windows are UTC, not local: a quota that rolled over at the developer's midnight and the
    provider's midnight on different days would produce a counter that drifts out of agreement
    with the provider's own.

    Raises:
        ara.errors.ConfigError: If ``window`` is neither ``"day"`` nor ``"month"``.
    """
    moment = now.astimezone(UTC)
    if window == "day":
        return moment.strftime("%Y-%m-%d")
    if window == "month":
        return moment.strftime("%Y-%m")
    raise ConfigError(f"unknown quota window {window!r}", context={"window": window})


class QuotaSnapshot:
    """What is left of one provider's allowance, for the report's disclosure section.

    ``None`` for a metric means the provider does not publish that limit, so remaining usage is
    unmeasurable. ``blocked`` means the provider told us the allowance was spent even though we
    could not predict it.
    """

    __slots__ = ("blocked", "blocked_reason", "limits", "provider", "remaining", "used")

    def __init__(
        self,
        provider: str,
        *,
        used: dict[str, int],
        limits: dict[str, int | None],
        blocked: bool,
        blocked_reason: str | None,
    ) -> None:
        self.provider = provider
        self.used = used
        self.limits = limits
        self.blocked = blocked
        self.blocked_reason = blocked_reason
        self.remaining: dict[str, int | None] = {
            metric: None if limit is None else max(0, limit - used.get(metric, 0))
            for metric, limit in limits.items()
        }

    @property
    def measurable(self) -> bool:
        """Return True when at least one limit for this provider is published."""
        return any(limit is not None for limit in self.limits.values())

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-friendly form, for trace attributes and the disclosure section."""
        return {
            "provider": self.provider,
            "used": dict(self.used),
            "limits": dict(self.limits),
            "remaining": dict(self.remaining),
            "blocked": self.blocked,
            "blocked_reason": self.blocked_reason,
        }


class QuotaStore:
    """Persisted per-provider usage counters.

    Args:
        path: SQLite file, or :data:`MEMORY_DB`. Parent directories are created.
        clock: Injected time source, so a test can cross a day boundary without waiting.

    Raises:
        ara.errors.ConfigError: If the database cannot be opened. Unlike a cache failure, this one
            is fatal: an unmetered external call is exactly what the governor exists to prevent.
    """

    __slots__ = ("_clock", "_conn", "_lock", "path")

    def __init__(self, path: Path | str, *, clock: Clock | None = None) -> None:
        self.path = str(path)
        self._clock = clock or SystemClock()
        self._lock = threading.RLock()
        if self.path != MEMORY_DB:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        try:
            self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=5.0)
            self._conn.row_factory = sqlite3.Row
            if self.path != MEMORY_DB:
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
        except sqlite3.Error as exc:
            raise ConfigError(
                f"budget database {self.path} could not be opened: {exc}. Every external call "
                "must be metered, so the run cannot continue.",
                context={"path": self.path},
            ) from exc

    def used(self, provider: str, metric: str, window: str, *, now: datetime | None = None) -> int:
        """Return the usage recorded for the current period."""
        period = period_label(window, now or self._clock.now())
        with self._lock:
            row = self._conn.execute(
                "SELECT used FROM provider_usage "
                "WHERE provider = ? AND metric = ? AND window = ? AND period = ?",
                (provider, metric, window, period),
            ).fetchone()
        return 0 if row is None else int(row["used"])

    def add(
        self, provider: str, metric: str, window: str, amount: int, *, now: datetime | None = None
    ) -> int:
        """Add ``amount`` to the counter and return the new total.

        The insert and the increment are one statement, so two concurrent writers cannot both read
        the old value and write the same new one.
        """
        if amount == 0:
            return self.used(provider, metric, window, now=now)
        moment = now or self._clock.now()
        period = period_label(window, moment)
        with self._lock:
            self._conn.execute(
                "INSERT INTO provider_usage (provider, metric, window, period, used, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(provider, metric, window, period) DO UPDATE SET "
                "used = used + excluded.used, updated_at = excluded.updated_at",
                (provider, metric, window, period, amount, moment.isoformat()),
            )
            self._conn.commit()
        return self.used(provider, metric, window, now=moment)

    def block(
        self, provider: str, window: str, reason: str, *, now: datetime | None = None
    ) -> None:
        """Mark ``provider`` spent for the current ``window``, whatever the counters say."""
        moment = now or self._clock.now()
        period = period_label(window, moment)
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO provider_blocks "
                "(provider, window, period, reason, blocked_at) VALUES (?, ?, ?, ?, ?)",
                (provider, window, period, reason[:300], moment.isoformat()),
            )
            self._conn.commit()

    def blocked_reason(
        self, provider: str, *, now: datetime | None = None
    ) -> tuple[str, str] | None:
        """Return ``(window, reason)`` when ``provider`` is blocked for a current period."""
        moment = now or self._clock.now()
        with self._lock:
            for window in ("day", "month"):
                row = self._conn.execute(
                    "SELECT reason FROM provider_blocks "
                    "WHERE provider = ? AND window = ? AND period = ?",
                    (provider, window, period_label(window, moment)),
                ).fetchone()
                if row is not None:
                    return window, str(row["reason"])
        return None

    def reset(self, provider: str | None = None) -> None:
        """Clear counters and blocks, for one provider or for all.

        An operator action and never an automatic one: a governor that could reset itself would
        turn an exhausted quota into an infinite one.
        """
        with self._lock:
            if provider is None:
                self._conn.execute("DELETE FROM provider_usage")
                self._conn.execute("DELETE FROM provider_blocks")
            else:
                self._conn.execute("DELETE FROM provider_usage WHERE provider = ?", (provider,))
                self._conn.execute("DELETE FROM provider_blocks WHERE provider = ?", (provider,))
            self._conn.commit()

    def close(self) -> None:
        """Close the database connection."""
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        """Enter a context that closes the connection on exit."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the connection."""
        self.close()
