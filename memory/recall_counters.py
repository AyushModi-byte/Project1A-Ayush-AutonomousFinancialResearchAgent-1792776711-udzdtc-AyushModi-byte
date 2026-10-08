"""Substitution accounting for AB-4 (PRD §62; Blueprint §3 ``memory_hits``).

AB-4 is *memory hits divided by external API calls* (ERROR_LOG E1: a division, not a product). A
"memory hit" here is an external call that memory **replaced**, counted once per call however many
passages answered it; a passage that merely came back from the store, or was shown to the planner,
is not a hit. The denominator is the external calls actually made. Both counts are fed by the code
that does the thing - :meth:`SubstitutionLedger.record_avoided` when a substitution is handed out,
:meth:`~SubstitutionLedger.record_external_call` when the executor spends a real call - and nothing
here invents or estimates either.
"""

from __future__ import annotations

from collections import Counter

from ara.models.memory import MemoryHit
from memory.recall_models import LedgerSnapshot

__all__ = ["SubstitutionLedger"]


class SubstitutionLedger:
    """Mutable counters, kept outside the frozen state models (like ``UsageLedger``)."""

    def __init__(self) -> None:
        self._external: Counter[str] = Counter()
        self._avoided: Counter[str] = Counter()
        self._misses: Counter[str] = Counter()
        self._rejected: Counter[str] = Counter()
        self._records: dict[str, None] = {}
        self._by_substitution: dict[str, tuple[str, tuple[str, ...]]] = {}
        self._lookups = 0
        self._blocked = 0

    # ------------------------------------------------------------------ feeding
    def record_external_call(self, tool: str, count: int = 1) -> None:
        """Count external API calls that were actually made."""
        if count < 0:
            raise ValueError("count must not be negative")
        self._external[tool] += count

    def record_lookup(self, miss_reason: str | None) -> None:
        """Count one ``recall_before_call``; a reason means memory could not answer."""
        self._lookups += 1
        if miss_reason is not None:
            self._misses[miss_reason] += 1

    def record_avoided(self, substitution_id: str, tool: str, hits: tuple[MemoryHit, ...]) -> None:
        """Count one external call replaced by memory (idempotent per substitution id)."""
        if substitution_id in self._by_substitution:
            return
        ids = tuple(h.record_id for h in hits)
        self._by_substitution[substitution_id] = (tool, ids)
        self._avoided[tool] += 1
        for record_id in ids:
            self._records.setdefault(record_id)

    def void(self, substitution_id: str) -> bool:
        """Take back a substitution the caller decided not to use (the call was made after all)."""
        entry = self._by_substitution.pop(substitution_id, None)
        if entry is None:
            return False
        tool, _ = entry
        self._avoided[tool] -= 1
        if self._avoided[tool] == 0:
            del self._avoided[tool]
        remaining = {rid for _, ids in self._by_substitution.values() for rid in ids}
        self._records = {rid: None for rid in self._records if rid in remaining}
        return True

    def record_contamination_blocked(self, count: int = 1) -> None:
        """Count recalled records dropped because they were tagged with another entity."""
        self._blocked += count

    def record_write_rejected(self, reason: str) -> None:
        """Count a piece of evidence refused at write time."""
        self._rejected[reason] += 1

    # ------------------------------------------------------------------ reading
    def snapshot(self) -> LedgerSnapshot:
        """Return an immutable copy of the counters."""
        return LedgerSnapshot(
            external_calls=dict(self._external),
            calls_avoided=dict(self._avoided),
            lookups=self._lookups,
            misses=dict(self._misses),
            records_used=tuple(self._records),
            contamination_blocked=self._blocked,
            writes_rejected=dict(self._rejected),
        )
