"""The hook through which a rehearsal can fail a physical tool attempt (PRD §73; ADR-136).

Lives in ``tools`` so the executor can depend on the protocol while the injector that satisfies it
stays in ``agent`` (Blueprint §13). The executor calls :meth:`FaultGate.strike` inside each attempt,
so an injected failure meets the same retry, breaker and fallback machinery a real one does.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

__all__ = ["FaultGate"]


@runtime_checkable
class FaultGate(Protocol):
    """Decides, per physical attempt, whether to fail it."""

    def strike(self, name: str) -> None:
        """Raise a typed ``ara.errors`` exception to fail this attempt of ``name``, or return."""
        ...
