"""Token and latency accounting (PRD §58, OBS-004; Blueprint §3).

:class:`TokenUsage` is the canonical definition for the whole project. It lives in ``ara`` rather
than in the LLM layer because three layers need it and only one of them talks to a provider: the
budget governor spends against it (ADR-006), the evaluator reports it (AB-5, token-usage analysis),
and the adapters produce it. ``agent.llm.base`` re-exports it so provider code reads naturally,
without a second definition drifting from this one.

``reasoning_tokens`` is tracked separately because Groq's gpt-oss models bill thinking tokens that
never appear in the completion text, and those tokens count against the free tier's 8,000
tokens-per-minute ceiling (``docs/API_VIABILITY.md`` §4). A budget that ignored them would overrun
the limit while believing it had headroom.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["TokenUsage", "UsageLedger"]


class TokenUsage(BaseModel):
    """Token counts for one provider call, or a sum of several."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    """Provider-reported total. Providers disagree about whether this includes reasoning tokens, so
    it is stored exactly as given rather than recomputed."""

    @property
    def billed_tokens(self) -> int:
        """Return the count to charge against a tokens-per-minute budget.

        Prefers the provider's own total, falling back to the sum when a provider reports none.
        """
        return self.total_tokens or (self.input_tokens + self.output_tokens + self.reasoning_tokens)

    def __add__(self, other: TokenUsage) -> TokenUsage:
        """Return the element-wise sum, for aggregating across a node or a run."""
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


class UsageLedger:
    """Accumulates token and latency figures per node and per model.

    Kept deliberately mutable and outside the Pydantic state: it is written on every call, and
    rebuilding a frozen model each time would be noise. The graph copies snapshots of it into
    :class:`~ara.models.state.ResearchState` at node boundaries.

    Args:
        node_usage: Optional starting point, e.g. when resuming from a checkpoint.
    """

    __slots__ = ("_latency_counts", "_latency_ms", "_model_usage", "_node_usage")

    def __init__(self, node_usage: dict[str, TokenUsage] | None = None) -> None:
        self._node_usage: dict[str, TokenUsage] = dict(node_usage or {})
        self._model_usage: dict[str, TokenUsage] = {}
        self._latency_ms: dict[str, int] = {}
        self._latency_counts: dict[str, int] = {}

    def record_tokens(self, node: str, usage: TokenUsage, *, model: str | None = None) -> None:
        """Add ``usage`` to a node's running total, and to the model's if one is named."""
        self._node_usage[node] = self._node_usage.get(node, TokenUsage()) + usage
        if model is not None:
            self._model_usage[model] = self._model_usage.get(model, TokenUsage()) + usage

    def record_latency(self, node: str, latency_ms: int) -> None:
        """Add a latency sample for ``node``.

        Raises:
            ValueError: If ``latency_ms`` is negative, which would mean the duration was measured
                against wall-clock time across a correction rather than a monotonic counter.
        """
        if latency_ms < 0:
            raise ValueError(
                f"latency for {node!r} is negative ({latency_ms} ms); measure durations with "
                "Clock.monotonic, not wall time"
            )
        self._latency_ms[node] = self._latency_ms.get(node, 0) + latency_ms
        self._latency_counts[node] = self._latency_counts.get(node, 0) + 1

    @property
    def node_usage(self) -> dict[str, TokenUsage]:
        """Return a copy of per-node token totals."""
        return dict(self._node_usage)

    @property
    def model_usage(self) -> dict[str, TokenUsage]:
        """Return a copy of per-model token totals, for the token-usage analysis deliverable."""
        return dict(self._model_usage)

    @property
    def node_latency_ms(self) -> dict[str, int]:
        """Return a copy of per-node total latency."""
        return dict(self._latency_ms)

    @property
    def total_tokens(self) -> int:
        """Return the billed token count across every node."""
        return sum(usage.billed_tokens for usage in self._node_usage.values())

    @property
    def total_latency_ms(self) -> int:
        """Return total recorded latency across every node.

        This is a sum of node times, not wall time: with parallel retrieval it exceeds the elapsed
        run time, which is why AB-5 is measured from the run's own start and end rather than from
        here.
        """
        return sum(self._latency_ms.values())

    def mean_latency_ms(self, node: str) -> float:
        """Return the mean latency for ``node``, or 0.0 when it has no samples."""
        count = self._latency_counts.get(node, 0)
        return self._latency_ms.get(node, 0) / count if count else 0.0
