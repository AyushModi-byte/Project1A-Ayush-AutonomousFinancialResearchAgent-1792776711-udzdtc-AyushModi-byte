"""Rate-of-change / temporal-sensitivity detector (P21; FR-010, PRD §15).

Some questions are about things that change while the report is being written: a pending merger,
a guidance revision, breaking news, "what's happening". For those, an undated number is a latent
error (the FA-3 temporal-confusion failure), so the profile carries ``temporal_sensitivity`` and an
``as_of_date``, and every later piece of evidence must be stamped with when it was true.

The detector is cues, not judgement. A *strong* cue (a pending-deal word, "what's happening")
is enough on its own; *weak* cues ("recent", "news", "consensus") need company. Weights and the
threshold are in ``config/query_analysis.yaml``. Recency after retrieval - a source that turns out
to be stale - is a different check, added in P26; this one only reads the request.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from agent.query_config import TemporalConfig
from agent.text_norm import straighten_apostrophes

__all__ = ["TemporalReading", "detect_temporal_sensitivity"]


@dataclass(frozen=True, slots=True)
class TemporalReading:
    """What the detector found."""

    sensitive: bool
    signals: tuple[str, ...]
    """Signal names that fired, strongest first (for example ``("whats_happening",)``)."""
    score: float
    as_of: date | None
    """The date the answer must be current to; None when the request is not time-sensitive."""
    as_of_requirement: str | None
    """One sentence for the plan and the report's scope section."""


def _contains(text: str, phrases: tuple[str, ...]) -> bool:
    """Return True when any phrase occurs on word boundaries."""
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text) for phrase in phrases
    )


def detect_temporal_sensitivity(
    query: str, config: TemporalConfig, *, today: date
) -> TemporalReading:
    """Read a request for rate-of-change cues.

    Args:
        query: The raw request.
        config: Cue lists, weights and threshold.
        today: The as-of date to stamp on a sensitive request (injected, so tests need no clock).
    """
    text = straighten_apostrophes(query.lower())
    strong = [name for name, phrases in config.strong.items() if _contains(text, phrases)]
    weak = [name for name, phrases in config.weak.items() if _contains(text, phrases)]
    score = len(strong) * config.strong_weight + len(weak) * config.weak_weight
    sensitive = score >= config.threshold
    signals = tuple(strong + weak) if sensitive else ()
    requirement = (
        f"Subject changes quickly ({', '.join(signals)}): every fact must carry the date it was "
        f"true, results are as of {today.isoformat()}, and anything older than the run must be "
        "disclosed as possibly stale."
        if sensitive
        else None
    )
    return TemporalReading(
        sensitive=sensitive,
        signals=signals,
        score=score,
        as_of=today if sensitive else None,
        as_of_requirement=requirement,
    )
