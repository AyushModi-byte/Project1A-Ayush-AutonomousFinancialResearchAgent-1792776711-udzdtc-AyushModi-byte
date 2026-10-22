"""Precision@k of memory recall on a labelled recall set (P48; ADR-135).

    python -m scripts.eval_recall [--k 3] [--report results/recall_precision.md]

The labelled set is built from the store itself and needs no model: every seed record's
``chunk_key`` names the 10-K section it was cut from (``business``, ``risk_factors``,
``mdna``), so for a company and a brief topic the relevant passages are the ones cut from the
section that answers the topic. A hit is relevant when its ``chunk_key`` carries that section. The
queries are the brief topics in ``config/recall.yaml`` exactly as the agent puts them, with the
ticker as a hard filter, so the number measures the retrieval the Challenge 7 run uses.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer

from ara.clock import SystemClock
from ara.config import get_settings
from ara.models.recall import MemoryFilter
from graph.wiring_memory import open_memory
from memory.recall_policy import load_recall_policy

__all__ = ["app", "main"]

app = typer.Typer(add_completion=False, help=__doc__)
# brief topic (by position in config/recall.yaml `brief.topics`) -> the 10-K section that answers it
TOPIC_ITEMS = ("business", "risk_factors", "mdna")


def _item(chunk_key: str | None) -> str | None:
    parts = (chunk_key or "").split("|")
    return parts[2] if len(parts) > 2 else None


async def measure(k: int) -> tuple[list[tuple[str, int, int, int]], list[str]]:
    """Return (topic, queries, hits, relevant) per topic, and the tickers measured."""
    settings = get_settings()
    services = await open_memory(
        settings,
        data_dir=settings.data_dir,
        chroma_dir=settings.chroma_dir,
        session_id="eval-recall",
        clock=SystemClock(),
    )
    memory = services.semantic
    if memory is None:
        raise typer.BadParameter(f"semantic memory is unavailable: {services.unavailable}")
    topics = load_recall_policy().brief.topics
    try:
        held = await memory.list_records(limit=100_000)
        tickers = sorted({r.ticker for r in held if r.corpus == "seed" and r.ticker})
        rows: list[tuple[str, int, int, int]] = []
        for topic, item in zip(topics, TOPIC_ITEMS, strict=True):
            queries = hits = relevant = 0
            for ticker in tickers:
                found = await memory.search(
                    topic, top_k=k, memory_filter=MemoryFilter(ticker=ticker)
                )
                queries += 1
                hits += len(found.hits)
                relevant += sum(1 for h in found.hits if _item(h.record.chunk_key) == item)
            rows.append((topic, queries, hits, relevant))
    finally:
        services.close()
    return rows, tickers


def render(rows: list[tuple[str, int, int, int]], tickers: list[str], k: int) -> str:
    """The report: precision@k per topic and overall."""
    total_hits = sum(r[2] for r in rows)
    total_rel = sum(r[3] for r in rows)
    lines = [
        "# Memory recall precision",
        "",
        f"Precision@{k} over {len(tickers)} seeded companies ({', '.join(tickers)}). Labels come "
        "from each record's `chunk_key` (the 10-K section it was cut from), not from a model: "
        "a hit is "
        "relevant when it was cut from the section that answers the topic (business; risk "
        "factors; outlook and developments: MD&A). The ticker is a hard filter, as in "
        "the Challenge 7 run.",
        "",
        "| Topic | Queries | Hits | Relevant | Precision |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {t} | {q} | {h} | {r} | {r / h:.3f} |" if h else f"| {t} | {q} | 0 | 0 | n/a |"
        for t, q, h, r in rows
    ]
    overall = f"{total_rel / total_hits:.3f}" if total_hits else "n/a"
    lines += ["", f"**Overall precision@{k}: {overall}** ({total_rel} of {total_hits} hits).", ""]
    return "\n".join(lines)


@app.command()
def main(
    k: Annotated[int, typer.Option(help="Hits per query.")] = 3,
    report: Annotated[Path, typer.Option(help="Where to write the report.")] = Path(
        "results/recall_precision.md"
    ),
) -> None:
    """Measure and write the report."""
    rows, tickers = asyncio.run(measure(k))
    text = render(rows, tickers, k)
    report.write_text(text, encoding="utf-8")
    typer.echo(text)


if __name__ == "__main__":
    app()
