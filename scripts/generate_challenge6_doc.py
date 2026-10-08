"""Regenerate ``docs/challenges/challenge_6_disambiguation_logic.md`` (P22).

    python scripts/generate_challenge6_doc.py            # write the file
    python scripts/generate_challenge6_doc.py --check    # exit 1 if the file is out of date

The decision records are produced by the real disambiguator over the real recorded SEC
company-tickers table (``tests/fixtures/sec_filing_search/registry.json``), with the clock fixed at
the date below so the output is deterministic. Prompts 42-49 will regenerate it from live runs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from agent.disambig_config import load_defaults, load_disambiguation_config, load_reference_facts
from agent.disambig_doc import render_disambiguation_doc
from agent.disambiguation import Disambiguator
from agent.entity_resolver import TickerTable
from agent.query_analyzer import QueryAnalyzer
from agent.query_config import load_query_analysis_config
from ara.config import project_root
from ara.models.planning import Request
from tools.sec_index import parse_tickers

OUTPUT = Path("docs/challenges/challenge_6_disambiguation_logic.md")
NOW = datetime(2026, 10, 9, 12, 0, tzinfo=UTC)
REGISTRY = Path("tests/fixtures/sec_filing_search/registry.json")
CHALLENGE_6 = "What's happening with the banks?"
CONTRASTS = ("Analyze Amazon", "What's happening in the markets?")


class _Clock:
    def now(self) -> datetime:
        return NOW

    def monotonic(self) -> float:
        return 0.0


async def build() -> str:
    """Render the document."""
    root = project_root()
    recording = json.loads((root / REGISTRY).read_text(encoding="utf-8"))
    body = next(
        i["response_body"]
        for i in recording["interactions"]
        if i["response_body"].startswith('{"0":')
    )
    qconfig = load_query_analysis_config()
    table = TickerTable(parse_tickers(json.loads(body)), qconfig)
    analyzer = QueryAnalyzer(llm=None, table=table, config=qconfig, clock=_Clock())
    config = load_disambiguation_config()
    disambiguator = Disambiguator(
        config=config,
        defaults=load_defaults(),
        facts=load_reference_facts(),
        table=table,
        clock=_Clock(),
    )
    records = []
    for query in (CHALLENGE_6, *CONTRASTS):
        request = Request(query=query, received_at=NOW)
        records.append(disambiguator.decide(request, await analyzer.analyze(request)))
    return render_disambiguation_doc(
        records,
        config,
        provenance=(
            "Produced by the rule-based path (no language model) over the recorded SEC "
            "company-tickers table, with the clock fixed at 2026-10-09. It documents the logic and "
            "the defaults; it is not the record of a live run."
        ),
    )


def main() -> int:
    """Write or check the document."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the file is out of date")
    args = parser.parse_args()
    text = asyncio.run(build())
    path = project_root() / OUTPUT
    if args.check:
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        if current != text:
            print(f"{OUTPUT} is out of date; run: python scripts/generate_challenge6_doc.py")
            return 1
        print(f"{OUTPUT} is current.")
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"wrote {OUTPUT} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
