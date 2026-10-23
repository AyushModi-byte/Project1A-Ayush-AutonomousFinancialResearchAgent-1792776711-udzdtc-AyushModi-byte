"""Shared helpers and fixtures for test_normalizer and its parts (split in P57)."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from hypothesis import strategies as st

from agent.span_llm import FigureDraft
from ara.errors import LLMError
from ara.models.enums import Unit
from ara.models.evidence import Evidence
from ara.models.primitives import Quantity
from synthesis.normalize.spans import FigureProposal
from tests.component import norm_real as real
from tests.unit.norm_support import (
    call_record,
    make_normalizer,
)

ROOT = Path(__file__).resolve().parents[2]


# ============================================================================== the model pass
class Scripted:
    """A figure proposer that, like a model that found the figure, proposes what a passage holds.

    It answers only for passages that actually contain a scripted quote, and records every passage
    it was shown.
    """

    def __init__(self, proposals: Sequence[FigureProposal] = (), *, fail: bool = False) -> None:
        self.proposals = list(proposals)
        self.fail = fail
        self.asked: list[str] = []

    async def propose(self, text: str, *, max_figures: int) -> Sequence[FigureProposal]:
        self.asked.append(text)
        if self.fail:
            raise LLMError("the model is down", provider="scripted")
        return [p for p in self.proposals if p.quote in text]


TAX_QUOTE = "Income tax expense was $4.8 billion and $2.6 billion for the second quarter"


class FakeLlm:
    """A structured-output model that returns a canned draft and records the call."""

    def __init__(self, figures: tuple[FigureProposal, ...], fail: bool = False) -> None:
        self.figures = figures
        self.fail = fail
        self.calls: list[dict[str, Any]] = []

    async def generate_model(
        self,
        task: str,
        prompt: str,
        schema: type[Any],
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
    ) -> Any:
        self.calls.append(
            {"task": task, "prompt": prompt, "system": system, "max": max_output_tokens}
        )
        if self.fail:
            raise LLMError("quota", provider="fake")
        return SimpleNamespace(value=FigureDraft(figures=self.figures))


# ======================================================================== idempotent normal form
async def _real_evidence() -> list[Evidence]:
    n = make_normalizer()
    new, _ = await n.normalize(
        call_record("financial_data_api", (await real.financial_data("MSFT")).data)
    )
    return list(new[:60])


_EVIDENCE: list[Evidence] = asyncio.run(_real_evidence())
_ALIASES = ["Revenues", "Total net sales", "net income", "EPS", "diluted EPS", "Nonexistent", "R&D"]
_ENTITIES = ["MSFT", "msft", "Microsoft", "320193", "GOOG", "NOPE", None]

_quantities = st.one_of(
    st.builds(
        Quantity,
        value=st.decimals(min_value=Decimal("-1e6"), max_value=Decimal("1e6"), places=3),
        unit=st.just(Unit.CURRENCY),
        scale=st.sampled_from(["units", "thousands", "millions", "billions"]),
        currency=st.just("USD"),
    ),
    st.builds(
        Quantity,
        value=st.decimals(min_value=Decimal("0"), max_value=Decimal("1000"), places=3),
        unit=st.sampled_from([Unit.PERCENT, Unit.BASIS_POINTS, Unit.RATIO]),
    ),
)


# ============================================================================ the graph node
def _rt(collector: Any) -> Any:
    return SimpleNamespace(collector=collector)


__all__ = [
    "ROOT",
    "TAX_QUOTE",
    "_ALIASES",
    "_ENTITIES",
    "_EVIDENCE",
    "FakeLlm",
    "Scripted",
    "_quantities",
    "_real_evidence",
    "_rt",
]
