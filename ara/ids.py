"""Identifier and fingerprint generation (CLAUDE.md §2: injectable RNG, deterministic tests).

Three kinds of identity, each with different requirements:

* **Opaque run identities** — trace, span, session, call, error ids. Random, prefixed so a bare id
  says what it is, and produced by an injected UUID factory so a test can make a run reproducible.
* **Citation handles** — evidence and calculation ids, rendered in reports as ``[E12]`` and
  ``[C3]``. These are *sequential*, because a reader needs stable, short, ordered markers, and a
  random hex string in a bibliography is unusable.
* **Content fingerprints** — :func:`content_hash` for deduplicating memory records, and
  :func:`args_fingerprint` for the circular-reasoning guard (Blueprint §9: "fingerprint repeat").
  Both are deterministic functions of their input, never of the clock or the RNG, which is the whole
  point: the same filing section must hash the same way tomorrow.

``args_fingerprint`` canonicalises its arguments before hashing, so ``{"a": 1, "b": 2}`` and
``{"b": 2, "a": 1}`` are recognised as the same call. Without that, the circular-reasoning guard
would miss a repeat whose keys happened to be ordered differently.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from typing import Any, Final

__all__ = [
    "IdFactory",
    "args_fingerprint",
    "content_hash",
]

#: Length of the random part of an opaque id. 12 hex characters is 48 bits: ample for one run's
#: spans while staying readable in a trace line.
_RANDOM_HEX: Final[int] = 12

#: Length of hash digests stored on models. 32 hex characters is half a SHA-256, which keeps
#: collision risk negligible for a corpus of this size while halving the storage.
_HASH_HEX: Final[int] = 32


def content_hash(text: str) -> str:
    """Return a stable hash of ``text`` for deduplication.

    Normalises whitespace first, so the same passage extracted by two parsers with different line
    wrapping deduplicates correctly (PRD §24 dedupes by content hash).
    """
    normalised = " ".join(text.split())
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()[:_HASH_HEX]


def args_fingerprint(tool: str, args: dict[str, Any]) -> str:
    """Return a stable fingerprint of a tool call, for cache keys and the circular-reasoning guard.

    Args:
        tool: Tool identifier.
        args: Call arguments. Keys are sorted and values serialised canonically, so argument order
            cannot disguise a repeated call.

    Raises:
        TypeError: If an argument is not JSON-serialisable. A fingerprint that silently fell back to
            ``repr`` would differ between runs for the same logical call, which would both break the
            cache and blind the guard.
    """
    canonical = json.dumps(
        {"tool": tool, "args": args}, sort_keys=True, separators=(",", ":"), default=_unsupported
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:_HASH_HEX]


def _unsupported(value: Any) -> str:
    """Reject values that cannot be canonically serialised."""
    raise TypeError(
        f"tool argument of type {type(value).__name__} is not JSON-serialisable, so it cannot be "
        "fingerprinted deterministically"
    )


class IdFactory:
    """Generates the identifiers for one run.

    Args:
        uuid_factory: Source of randomness, injected so a test can make ids deterministic. Defaults
            to :func:`uuid.uuid4`.

    The evidence and calculation counters live on the instance, so each run numbers its citations
    from one. Two concurrent runs therefore each produce ``[E1]`` — which is correct, because
    citation markers are scoped to the report they appear in.
    """

    __slots__ = ("_calc_seq", "_evidence_seq", "_uuid")

    def __init__(self, *, uuid_factory: Callable[[], uuid.UUID] = uuid.uuid4) -> None:
        self._uuid = uuid_factory
        self._evidence_seq = 0
        self._calc_seq = 0

    def _random(self, length: int = _RANDOM_HEX) -> str:
        return self._uuid().hex[:length]

    # ----------------------------------------------------------------- opaque identities
    def session_id(self) -> str:
        """Return a new session identifier, which doubles as the checkpoint thread id."""
        return f"ses_{self._random()}"

    def trace_id(self) -> str:
        """Return a new trace identifier. One per run; names the trace file."""
        return f"tr_{self._random()}"

    def span_id(self) -> str:
        """Return a new span identifier."""
        return f"sp_{self._random(8)}"

    def call_id(self) -> str:
        """Return a new logical tool-call identifier."""
        return f"call_{self._random(8)}"

    def error_id(self) -> str:
        """Return a new error-record identifier."""
        return f"err_{self._random(8)}"

    def report_id(self) -> str:
        """Return a new report identifier."""
        return f"rep_{self._random(8)}"

    def episode_id(self) -> str:
        """Return a new episode identifier."""
        return f"ep_{self._random()}"

    def conflict_id(self) -> str:
        """Return a new conflict identifier."""
        return f"cf_{self._random(8)}"

    def insight_id(self) -> str:
        """Return a new insight identifier."""
        return f"ins_{self._random(8)}"

    def thread_id(self) -> str:
        """Return a new narrative-thread identifier."""
        return f"th_{self._random(8)}"

    def triangulation_id(self) -> str:
        """Return a new triangulation identifier."""
        return f"tri_{self._random(8)}"

    def claim_id(self) -> str:
        """Return a new claim identifier."""
        return f"cl_{self._random(8)}"

    def assumption_id(self) -> str:
        """Return a new assumption identifier."""
        return f"asm_{self._random(8)}"

    def plan_id(self) -> str:
        """Return a new plan identifier."""
        return f"plan_{self._random(8)}"

    # ----------------------------------------------------------------- citation handles
    def next_evidence_id(self) -> str:
        """Return the next sequential evidence id, e.g. ``E1``, ``E2``.

        Sequential because these become the ``[E12]`` markers a reader follows (PRD §45).
        """
        self._evidence_seq += 1
        return f"E{self._evidence_seq}"

    def next_calc_id(self) -> str:
        """Return the next sequential calculation id, e.g. ``C1``."""
        self._calc_seq += 1
        return f"C{self._calc_seq}"

    @property
    def evidence_count(self) -> int:
        """Return how many evidence ids have been issued."""
        return self._evidence_seq

    @property
    def calc_count(self) -> int:
        """Return how many calculation ids have been issued."""
        return self._calc_seq
