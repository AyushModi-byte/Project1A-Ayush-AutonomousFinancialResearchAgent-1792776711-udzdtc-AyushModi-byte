"""Models for the long-term memory service (PRD §24; Blueprint §7; ADR-067)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from pydantic import Field

from ara.models.base import AraModel
from ara.models.enums import Verdict
from ara.models.evidence import Evidence
from ara.models.memory import MemoryHit
from ara.models.report import Claim, VerifResult

__all__ = [
    "CallLookup",
    "FinalizeReport",
    "LedgerSnapshot",
    "PlanRecallReport",
    "Substitution",
    "VerifiedClaim",
    "WriteItem",
    "WriteReport",
    "verified_claims_from",
]


class Substitution(AraModel):
    """Memory evidence that can stand in for one external call.

    Args:
        substitution_id: Stable per (tool, arguments), so a repeated lookup is the same id.
        tool: The tool whose call this replaces.
        ticker: The entity every record is tagged with.
        evidence: One record per recalled passage, carrying the original source's provenance.
        hits: The same passages as :class:`~ara.models.memory.MemoryHit`, ``satisfied_step`` set.
        ttl_seconds: How long a result of this source type is reused (``config/ttl.yaml``).
        oldest_age_seconds: Age of the oldest passage used, against that lifetime.
        disclosures: What the report must say: unverified passages, a partial document.
    """

    substitution_id: str
    tool: str
    ticker: str
    evidence: tuple[Evidence, ...]
    hits: tuple[MemoryHit, ...]
    ttl_seconds: int
    oldest_age_seconds: float = Field(ge=0.0)
    disclosures: tuple[str, ...] = ()


class CallLookup(AraModel):
    """The outcome of asking whether memory can replace a call (the reason is never dropped)."""

    tool: str
    substitution: Substitution | None = None
    reason: str | None = None
    """Why not, in one sentence, when ``substitution`` is ``None``."""


class PlanRecallReport(AraModel):
    """Recall at planning time: hits plus what could not be recalled and why."""

    hits: tuple[MemoryHit, ...]
    skipped_entities: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    contamination_blocked: int = Field(default=0, ge=0)


class WriteItem(AraModel):
    """What happened to one piece of evidence on write."""

    evidence_id: str
    status: str
    record_id: str | None = None
    reason: str


class WriteReport(AraModel):
    """The outcome of :meth:`LongTermMemory.write_incremental`."""

    items: tuple[WriteItem, ...]

    @property
    def written(self) -> int:
        """Return how many pieces of evidence ended up in the store (new or refreshed)."""
        return sum(1 for i in self.items if i.status in {"created", "updated", "queued"})

    @property
    def rejected(self) -> tuple[WriteItem, ...]:
        """Return the items refused before reaching the store."""
        return tuple(i for i in self.items if i.status == "rejected")


class VerifiedClaim(AraModel):
    """A claim the verification pass accepted, with the evidence it stands on."""

    claim_id: str
    evidence_ids: tuple[str, ...]
    confidence: float = Field(ge=0.0, le=1.0)


class FinalizeReport(AraModel):
    """The outcome of :meth:`LongTermMemory.finalize_session`."""

    upgraded: tuple[str, ...] = ()
    """Record ids moved to ``verified=True``."""
    already_verified: tuple[str, ...] = ()
    unmatched_evidence_ids: tuple[str, ...] = ()
    """Evidence this session never wrote (for example, evidence recalled from memory)."""
    claims_considered: int = Field(default=0, ge=0)


class LedgerSnapshot(AraModel):
    """Counters behind AB-4 and the memory audit trail."""

    external_calls: dict[str, int]
    calls_avoided: dict[str, int]
    lookups: int
    misses: dict[str, int]
    records_used: tuple[str, ...]
    contamination_blocked: int
    writes_rejected: dict[str, int]

    @property
    def total_external_calls(self) -> int:
        """Return the external calls actually made."""
        return sum(self.external_calls.values())

    @property
    def total_calls_avoided(self) -> int:
        """Return the external calls memory replaced."""
        return sum(self.calls_avoided.values())

    @property
    def ab4(self) -> float | None:
        """Return AB-4: memory hits (calls avoided) / external API calls made (PRD §62, E1).

        ``None`` when no external call was made, because the ratio is undefined and a made-up 0 or
        1 would be a score nobody measured.
        """
        total = self.total_external_calls
        return None if total == 0 else self.total_calls_avoided / total


def verified_claims_from(
    claims: Iterable[Claim], results: Sequence[VerifResult]
) -> list[VerifiedClaim]:
    """Return the claims the verifier accepted unchanged, as input for ``finalize_session``.

    Only ``VERIFIED`` verdicts count: a corrected claim says something other than what the evidence
    was written for, and a downgraded or removed one is not verified.
    """
    accepted = {r.claim_id: r for r in results if r.verdict is Verdict.VERIFIED}
    return [
        VerifiedClaim(
            claim_id=c.claim_id,
            evidence_ids=c.evidence_ids,
            confidence=min(c.confidence, accepted[c.claim_id].confidence),
        )
        for c in claims
        if c.claim_id in accepted and c.evidence_ids
    ]
