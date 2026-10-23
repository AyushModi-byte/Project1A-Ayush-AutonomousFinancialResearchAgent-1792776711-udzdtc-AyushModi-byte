"""Shared helpers and fixtures for test_semantic_memory and its parts (split in P57)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from memory.rerank import RerankError
from tests.unit.memory_support import (
    CLOUD,
    CURRENCY,
    CYBER,
    Rig,
    make_rig,
    meta,
    period,
)

WORDS = [
    "alpha",
    "bravo",
    "charlie",
    "delta",
    "echo",
    "foxtrot",
    "golf",
    "hotel",
    "india",
    "juliet",
    "kilo",
    "lima",
    "mike",
    "november",
    "oscar",
    "papa",
    "quebec",
    "romeo",
    "sierra",
    "tango",
    "uniform",
    "victor",
    "whiskey",
    "xray",
    "yankee",
    "zulu",
    "amber",
    "birch",
    "cedar",
    "dune",
    "elm",
    "fir",
    "grove",
    "hazel",
    "iris",
    "juniper",
    "kelp",
    "larch",
    "maple",
    "nettle",
    "olive",
    "pine",
    "quince",
    "rowan",
    "sage",
]


def passage(*swap: int, extra: str = "") -> str:
    """A 40-word passage; ``swap`` replaces those word positions, so similarity is controllable."""
    words = list(WORDS)
    for i in swap:
        words[i] = f"changed{i}"
    return " ".join(words) + extra


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return make_rig(tmp_path)


# ------------------------------ supersede
KEY = "MSFT|10-K|item_1a|cybersecurity"


# ------------------------------ statements
STATEMENT = json.dumps(
    {"ticker": "MSFT", "fiscal_label": "FY2025", "metrics": {"Revenue": {"value": "281724000000"}}}
)


# ------------------------------ recall
async def seed(rig: Rig) -> dict[str, str]:
    ids = {}
    for name, text, kw in (
        ("cyber", CYBER, {"chunk_type": "risk_factor"}),
        ("currency", CURRENCY, {"chunk_type": "risk_factor"}),
        ("cloud", CLOUD, {"chunk_type": "sec_section", "period": period("FY2025")}),
    ):
        ids[name] = (await rig.memory.store(text, meta(**kw))).record_id
    return ids


# ------------------------------ reranker
class Reversing:
    """A cross-encoder double that scores passages in the reverse of the cosine order given."""

    name = "test/cross-encoder"

    async def score(self, query: str, passages: list[str]) -> list[float]:
        return [(i + 1) / (len(passages) + 1) for i in range(len(passages))]


class Broken:
    name = "test/broken"

    async def score(self, query: str, passages: list[str]) -> list[float]:
        raise RerankError("model could not be loaded")


def enable_reranker(rig: Rig, reranker: object) -> None:
    cfg = rig.policy.retrieval.reranker.model_copy(update={"enabled": True})
    policy = rig.policy.model_copy(
        update={"retrieval": rig.policy.retrieval.model_copy(update={"reranker": cfg})}
    )
    rig.memory._recaller._policy = policy
    rig.memory._recaller._reranker = reranker  # type: ignore[assignment]


__all__ = [
    "KEY",
    "STATEMENT",
    "WORDS",
    "Broken",
    "Reversing",
    "enable_reranker",
    "passage",
    "rig",
    "seed",
]
