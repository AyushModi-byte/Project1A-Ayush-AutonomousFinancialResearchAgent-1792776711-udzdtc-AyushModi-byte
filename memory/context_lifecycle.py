"""Session end and tool-output ingestion for the context manager (PRD §23; MEM-001).

:func:`run_write_back` hands the snapshot to each registered hook (semantic memory in P19, episodic
memory in P20) and reports each outcome; one failing hook never stops the others.
:func:`chunk_output` turns a large tool output into evidence records, so the prompt can carry a
digest and ids.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from ara.models.enums import EvidenceKind
from ara.models.evidence import Evidence
from ara.models.primitives import Provenance
from memory.chunking import split_text
from memory.context_models import ContextSnapshot, HookResult
from memory.context_policy import IngestPolicy

__all__ = ["WriteBackHook", "chunk_output", "output_text", "run_write_back"]

WriteBackHook = Callable[[ContextSnapshot], Awaitable[None]]


async def run_write_back(
    snapshot: ContextSnapshot, hooks: Sequence[tuple[str, WriteBackHook]]
) -> list[HookResult]:
    """Run every hook with the snapshot; a hook that raises is reported, not propagated."""
    results: list[HookResult] = []
    for name, hook in hooks:
        try:
            await hook(snapshot)
        except Exception as exc:  # noqa: BLE001 - a hook is foreign code: report it, keep going
            results.append(HookResult(name=name, ok=False, error=str(exc)[:500]))
        else:
            results.append(HookResult(name=name, ok=True))
    return results


def output_text(payload: Any) -> str:
    """Serialise a tool payload deterministically (sorted keys) so identical output hashes alike."""
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)


def chunk_output(
    text: str, provenance: Provenance, policy: IngestPolicy, next_id: Callable[[], str]
) -> list[Evidence]:
    """Split ``text`` into textual evidence records, one per chunk, each with a new id."""
    pieces = split_text(text, policy.chunk) or [text]
    return [
        Evidence(
            evidence_id=next_id(),
            kind=EvidenceKind.TEXTUAL,
            text=piece,
            as_of=provenance.retrieved_at,
            source=provenance,
            extraction_confidence=1.0,
        )
        for piece in pieces
    ]
