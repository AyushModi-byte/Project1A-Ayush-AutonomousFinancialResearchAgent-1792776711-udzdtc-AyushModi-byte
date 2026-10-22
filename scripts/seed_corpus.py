"""Seed semantic memory with verbatim 10-K extracts, labelled ``corpus=seed`` (P48; ADR-135).

    python -m scripts.seed_corpus [--limit N] [--tickers AAPL,MSFT] [--dry-run]

For each company in ``config/seed_corpus.yaml`` it asks ARA-1's own ``sec_filing_search`` tool for
the latest 10-K's business, risk-factor and MD&A sections, chunks them with the memory chunker and
writes them with the filing's URL, accession and date, ``verified=false`` and ``corpus=seed``.
The text is the filing's own: no language model writes any of it, so the corpus holds extracts, not
summaries, and nothing in it can be invented. The report says how many records were written, which
is the number to quote (the target in the config is 500; if free-tier limits stop the run short,
the report says so rather than padding the count).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated

import typer
import yaml
from pydantic import Field, ValidationError

from ara.clock import SystemClock
from ara.config import get_settings, project_root
from ara.errors import AraError
from ara.models.base import AraModel
from ara.models.enums import DocType
from ara.models.recall import StoreMetadata
from graph.wiring_memory import open_memory
from memory.chunking import chunk_sec
from memory.policy import ChunkingPolicy, load_memory_policy
from memory.semantic import SemanticMemory
from tools.sec_edgar import SecFilingSearchTool
from tools.sec_models import SecFilingArgs, SecFilingData

__all__ = ["app", "main", "seed"]

app = typer.Typer(add_completion=False, help=__doc__)
CONFIG = Path("config/seed_corpus.yaml")
REPORT = Path("results/seed_corpus_report.md")


class _Section(AraModel):
    max_chunks: int = Field(ge=1, le=40)


class SeedConfig(AraModel):
    """``config/seed_corpus.yaml``."""

    version: int
    target_records: int = Field(ge=1)
    confidence: float = Field(gt=0, le=1)
    sections: dict[str, _Section]
    universe: dict[str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class Row:
    """What happened for one company and section."""

    ticker: str
    sector: str
    section: str
    status: str  # written | already_held | failed
    records: int
    reason: str


def load_seed_config(path: Path | None = None) -> SeedConfig:
    """Load ``config/seed_corpus.yaml``."""
    raw = yaml.safe_load((path or project_root() / CONFIG).read_text(encoding="utf-8"))
    return SeedConfig.model_validate(raw)


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


async def _seed_section(
    tool: SecFilingSearchTool,
    memory: SemanticMemory | None,
    config: SeedConfig,
    session: str,
    chunking: ChunkingPolicy,
    ticker: str,
    sector: str,
    section: str,
) -> Row:
    args = SecFilingArgs(ticker=ticker, filing_type="10-K", section=section)  # type: ignore[arg-type]
    result = await tool.run(args)
    if not result.succeeded or not isinstance(result.data, dict):
        return Row(ticker, sector, section, "failed", 0, result.error or result.status.value)
    data = SecFilingData.model_validate(result.data)
    if data.section is None or not data.section.chunks:
        return Row(ticker, sector, section, "failed", 0, "the filing has no such section")
    filing = data.filing
    label = f"FY{filing.period_of_report.year}" if filing.period_of_report else None
    chunks = chunk_sec(
        data.section.chunks[: config.sections[section].max_chunks],
        ticker=ticker,
        form="10-K",
        section_key=data.section.key,
        section_title=data.section.title,
        fiscal_label=label,
        policy=chunking,
    )
    if memory is None:
        return Row(ticker, sector, section, "written", len(chunks), "dry run: nothing stored")
    base = StoreMetadata(
        ticker=ticker,
        date=_midnight(filing.filing_date),
        source_type=DocType.FILING_10K,
        confidence=config.confidence,
        verified=False,
        researcher_session=session,
        source_url=filing.url,
        accession=filing.accession,
        as_of=_midnight(filing.period_of_report) if filing.period_of_report else None,
        corpus="seed",
    )
    outcomes = await memory.ingest(chunks, base)
    created = sum(1 for o in outcomes if o.status == "created")
    return Row(
        ticker,
        sector,
        section,
        "written" if created else "already_held",
        created,
        f"{len(outcomes)} chunk(s) offered, {created} new",
    )


async def seed(
    config: SeedConfig, tickers: list[tuple[str, str]], *, dry_run: bool
) -> tuple[list[Row], int, int]:
    """Seed ``tickers`` (ticker, sector); return the rows and the store size before and after."""
    settings = get_settings()
    clock = SystemClock()
    session = f"seed-corpus-{clock.now():%Y%m%d}"
    services = await open_memory(
        settings,
        data_dir=settings.data_dir,
        chroma_dir=settings.chroma_dir,
        session_id=session,
        clock=clock,
    )
    memory = services.semantic
    if memory is None and not dry_run:
        raise typer.BadParameter(f"semantic memory is unavailable: {services.unavailable}")
    tool = SecFilingSearchTool.create(settings)
    chunking = load_memory_policy(settings.config_dir).chunking
    rows: list[Row] = []
    before = after = 0
    try:
        before = len(await memory.list_records(limit=100_000)) if memory else 0
        for ticker, sector in tickers:
            for section in config.sections:
                try:
                    row = await _seed_section(
                        tool,
                        None if dry_run else memory,
                        config,
                        session,
                        chunking,
                        ticker,
                        sector,
                        section,
                    )
                except (
                    AraError,
                    ValidationError,
                    OSError,
                ) as exc:  # one company must not stop the batch
                    row = Row(
                        ticker, sector, section, "failed", 0, f"{type(exc).__name__}: {exc}"[:200]
                    )
                rows.append(row)
                typer.echo(f"{ticker:6} {section:13} {row.status:12} {row.records:3}  {row.reason}")
        after = len(await memory.list_records(limit=100_000)) if memory else 0
    finally:
        await tool.aclose()
        services.close()
    return rows, before, after


def render(rows: list[Row], config: SeedConfig, before: int, after: int, dry_run: bool) -> str:
    """The report: what was written, what failed, and how it compares with the target."""
    written = sum(r.records for r in rows if r.status == "written") if not dry_run else 0
    companies = sorted({r.ticker for r in rows if r.status in {"written", "already_held"}})
    failed = [r for r in rows if r.status == "failed"]
    verdict = "target met" if written >= config.target_records else "below the target"
    lines = [
        "# Seed corpus report",
        "",
        f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `scripts/seed_corpus.py`"
        f"{' (dry run: nothing was stored)' if dry_run else ''}.",
        "",
        "Every record is a verbatim extract of a company's latest 10-K (business, risk factors or "
        "MD&A), fetched by ARA-1's own SEC tool, stored with its filing URL, accession and date, "
        "`verified=false` and `corpus=seed`. No language model wrote any of the text: these are "
        "extracts, not summaries.",
        "",
        f"- Target: {config.target_records} records.",
        f"- Written: **{written}** new records ({verdict}).",
        f"- Store size: {before} records before, {after} after.",
        f"- Companies with at least one section stored: {len(companies)} ({', '.join(companies)}).",
        f"- Sections that failed: {len(failed)} of {len(rows)}.",
        "",
        "| Company | Sector label | Section | Result | New records | Note |",
        "|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {r.ticker} | {r.sector} | {r.section} | {r.status} | {r.records} | {r.reason} |"
        for r in rows
    ]
    return "\n".join(lines) + "\n"


@app.command()
def main(
    tickers: Annotated[
        str | None, typer.Option(help="Comma-separated override of the universe.")
    ] = None,
    limit: Annotated[int | None, typer.Option(help="Seed at most this many companies.")] = None,
    dry_run: Annotated[bool, typer.Option(help="Fetch and chunk, but store nothing.")] = False,
    report: Annotated[Path, typer.Option(help="Where to write the report.")] = REPORT,
) -> None:
    """Seed memory and write the report."""
    config = load_seed_config()
    chosen = [(t, s) for s, ts in config.universe.items() for t in ts]
    if tickers:
        wanted = {t.strip().upper() for t in tickers.split(",") if t.strip()}
        chosen = [(t, s) for t, s in chosen if t in wanted] or [
            (t, "unlisted") for t in sorted(wanted)
        ]
    if limit is not None:
        chosen = chosen[:limit]
    rows, before, after = asyncio.run(seed(config, chosen, dry_run=dry_run))
    text = render(rows, config, before, after, dry_run)
    report.write_text(text, encoding="utf-8")
    typer.echo(f"wrote {report}")


if __name__ == "__main__":
    app()
