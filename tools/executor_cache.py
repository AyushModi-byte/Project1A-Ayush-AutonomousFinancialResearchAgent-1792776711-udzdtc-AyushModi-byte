"""The executor's view of the cache: read, write and serve-stale, all failure-tolerant (P51).

Split out of :mod:`tools.executor` (TD-231). A broken cache costs quota, never correctness, so every
cache failure is a miss here.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ara.cache import CacheEntry, SqliteCache
from ara.errors import CacheError
from ara.models.enums import ToolStatus
from ara.models.evidence import ToolResult

__all__ = ["CacheGate"]


class CacheGate:
    """Cache access for one executor.

    Args:
        cache: The TTL cache; ``None`` disables caching.
        stale_if_error: Whether an expired entry may be served when the live call fails.
        stale_penalty: Confidence deduction applied when one is.
    """

    __slots__ = ("_cache", "_stale_if_error", "_stale_penalty")

    def __init__(
        self, cache: SqliteCache | None, *, stale_if_error: bool, stale_penalty: float
    ) -> None:
        self._cache = cache
        self._stale_if_error = stale_if_error
        self._stale_penalty = stale_penalty

    @property
    def stale_if_error(self) -> bool:
        """Whether an expired entry may be served when the live call fails."""
        return self._stale_if_error

    @property
    def stale_penalty(self) -> float:
        """The confidence deduction applied to a stale answer."""
        return self._stale_penalty

    def get(self, key: str, *, allow_stale: bool) -> CacheEntry | None:
        """Read the cache, treating a cache failure as a miss.

        A broken cache costs quota, never correctness, so the call proceeds to the live source. The
        counterfactual - raising - would let an unreachable cache file abort a run that could still
        answer.
        """
        if self._cache is None:
            return None
        try:
            return self._cache.get(key, allow_stale=allow_stale)
        except CacheError:
            return None

    def set(self, name: str, key: str, payload: Mapping[str, Any], cache_class: str | None) -> None:
        """Store a successful payload, if its class has a lifetime."""
        if self._cache is None or not payload:
            return
        try:
            self._cache.set(key, tool=name, payload=payload, cache_class=cache_class)
        except CacheError:
            return

    def stale(self, name: str, key: str, latency_ms: int) -> ToolResult | None:
        """Return an expired cache entry when policy allows it, else None.

        The last resort before reporting failure, and always disclosed: the result is marked
        ``cache_hit`` and carries a confidence penalty, so a stale figure cannot reach a report
        looking fresh (Blueprint section 9).
        """
        if not self._stale_if_error:
            return None
        entry = self.get(key, allow_stale=True)
        if entry is None or not entry.stale:
            return None
        return self.served(name, entry.payload, latency_ms, stale=True)

    def served(
        self, name: str, payload: Mapping[str, Any], latency_ms: int, *, stale: bool
    ) -> ToolResult:
        """Build a result served from cache. A cache hit records no attempts, by construction."""
        return ToolResult(
            tool=name,
            status=ToolStatus.OK,
            data=dict(payload),
            cache_hit=True,
            latency_ms=latency_ms,
            confidence_penalty=self._stale_penalty if stale else 0.0,
        )
