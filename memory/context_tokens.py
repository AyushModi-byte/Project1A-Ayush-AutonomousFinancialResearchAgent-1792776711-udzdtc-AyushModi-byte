"""Token estimation for the context manager (PRD §23).

No tokenizer matches every provider ARA-1 routes to (Groq gpt-oss and qwen, Gemini), and tiktoken
fetches its vocabulary from the network on first use, which offline tests forbid. So the default is
a characters-per-token heuristic, set on the cautious side and **disclosed**: every prompt the
manager builds names its counter. :class:`CalibratedCounter` closes the gap at run time from the
token counts providers report (``ModelResult.usage``), never going below a floor of the heuristic.

Anything with ``name`` and ``count`` can replace these (a real tokenizer, a provider endpoint).
"""

from __future__ import annotations

import math
from typing import Protocol

__all__ = ["CalibratedCounter", "HeuristicCounter", "TokenCounter"]


class TokenCounter(Protocol):
    """Estimates how many tokens a piece of text costs."""

    @property
    def name(self) -> str:
        """Return a label that says how the estimate was made."""
        ...

    def count(self, text: str) -> int:
        """Return the estimated token count of ``text`` (0 for empty text)."""
        ...


class HeuristicCounter:
    """Estimates tokens as ``ceil(characters / chars_per_token)``.

    Args:
        chars_per_token: Characters assumed per token. 3.5 is deliberately low for English prose
            (about 4) because financial text is dense in digits, symbols and identifiers.
    """

    def __init__(self, chars_per_token: float = 3.5) -> None:
        self._cpt = chars_per_token

    @property
    def name(self) -> str:
        """Return the label shown in every built prompt."""
        return f"heuristic({self._cpt:g} chars/token)"

    def count(self, text: str) -> int:
        """Return the estimated token count of ``text``."""
        return math.ceil(len(text) / self._cpt) if text else 0


class CalibratedCounter(HeuristicCounter):
    """A heuristic that learns the real characters-per-token ratio from provider counts.

    Args:
        chars_per_token: The starting (and reference) ratio.
        floor: The calibrated ratio never falls below ``floor * chars_per_token``, so a few
            unusual samples cannot make the manager reckless about the budget.
    """

    def __init__(self, chars_per_token: float = 3.5, *, floor: float = 0.8) -> None:
        super().__init__(chars_per_token)
        self._base = chars_per_token
        self._floor = floor
        self._chars = 0
        self._tokens = 0

    @property
    def name(self) -> str:
        """Return the label, noting how many samples calibrated it."""
        if not self._tokens:
            return super().name
        return f"calibrated({self._cpt:.2f} chars/token from {self._tokens} provider tokens)"

    def observe(self, chars: int, provider_tokens: int) -> None:
        """Record that ``chars`` characters cost ``provider_tokens`` tokens at the provider."""
        if chars <= 0 or provider_tokens <= 0:
            return
        self._chars += chars
        self._tokens += provider_tokens
        self._cpt = max(self._chars / self._tokens, self._base * self._floor)
