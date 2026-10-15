"""What the per-claim checks found, and what the pipeline decided to do about it (P31)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ara.models.evidence import Evidence
from verification.claims import Subject
from verification.mapping import Mapped
from verification.models import Fix, Issue, Severity

__all__ = ["Assessment", "Decision"]


@dataclass(frozen=True, slots=True)
class Assessment:
    """Everything the checks found out about one claim."""

    subject: Subject
    mapped: Mapped
    issues: tuple[Issue, ...]
    supporting: tuple[Evidence, ...] = ()
    consulted: bool = False

    def with_issues(self, extra: Sequence[Issue]) -> Assessment:
        """Return this assessment with more findings."""
        return Assessment(
            self.subject, self.mapped, (*self.issues, *extra), self.supporting, self.consulted
        )

    def has(self, severity: Severity) -> bool:
        """Return True when some finding has ``severity``."""
        return any(i.severity is severity for i in self.issues)


@dataclass(frozen=True, slots=True)
class Decision:
    """One claim's disposition: verified, downgraded, unverifiable, fix or remove."""

    assessment: Assessment
    verdict: str
    fix: Fix | None = None
