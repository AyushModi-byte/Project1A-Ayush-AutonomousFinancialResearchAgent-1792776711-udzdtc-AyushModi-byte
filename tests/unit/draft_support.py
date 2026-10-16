"""Builders for the P37 drafter tests: a synthetic run's evidence, bundle and draft.

Everything here is invented test data about a fictional company (CLAUDE.md section 0.2: fixtures
live under ``tests/`` only). The bundle comes from the **production** synthesis classes
(``tests.unit.synth_support.compose``) with the real calculation engine behind them, so the drafter
is tested against records shaped exactly as the graph produces them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from agent.degradation import DegradationReport
from agent.draft_config import load_drafter_config
from agent.drafter import Draft, Drafter, DraftInputs
from ara.models.enums import EntityKind, Unit
from ara.models.evidence import Evidence
from ara.models.primitives import EntityRef, Quantity
from synthesis.bundle import SynthesisBundle
from tests.unit.conflict_support import make_evidence
from tests.unit.synth_support import compose, passage, statement
from tools.report_config import load_policy, load_template

NOW = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)
ACME = EntityRef(name="ACME CORP", kind=EntityKind.COMPANY, ticker="ACME", cik="0000000001")


def with_tool(item: Evidence, tool: str, **update: Any) -> Evidence:
    """Return ``item`` as if ``tool`` had produced it."""
    source = item.source.model_copy(update={"tool": tool})
    return item.model_copy(update={"source": source, **update})


def profile_facts() -> list[Evidence]:
    """A description, headquarters, fiscal year end, two executives, a headcount."""
    text = (
        "Acme is a maker of widgets for businesses. Our mission is to make widgets for everyone. "
        "We sell through partners in many countries."
    )
    facts = [
        with_tool(passage("E1", "ACME", text), "company_profile"),
        with_tool(
            passage("E2", "ACME", "ACME fiscal year ends June 30", doc_type="company_profile"),
            "company_profile",
        ),
        with_tool(
            passage(
                "E3", "ACME", "ACME headquarters: 1 Acme Way, Springfield, US", doc_type="10-K"
            ),
            "company_profile",
        ),
        with_tool(
            passage("E4", "ACME", "Ada Lovelace, Chief Executive Officer"),
            "company_profile",
            scope="executive_officer",
        ),
        with_tool(
            passage(
                "E5",
                "ACME",
                "Grace Hopper, Chief Financial Officer",
                doc_type="company_profile",
                tier=2,
            ),
            "company_profile",
            scope="executive_officer",
        ),
        with_tool(
            make_evidence(
                "E6",
                "5400",
                entity="ACME",
                metric="Employees",
                period=None,
                unit="count",
                currency=None,
                kind="textual",
                text="ACME had 5,400 employees",
                as_of="2026-10-05T00:00:00",
                doc_type="company_profile",
                tier=2,
                url="https://fmp.test/profile",
            ),
            "company_profile",
        ),
    ]
    # A textual point-in-time fact that also carries its number, as the profile extractor writes it.
    facts[-1] = facts[-1].model_copy(
        update={"quantity": Quantity(value=Decimal(5400), unit=Unit.COUNT)}
    )
    return facts


def figures() -> list[Evidence]:
    """Revenue and net income for three fiscal years, each from two independent origins."""
    out: list[Evidence] = []
    n = 10
    for metric, values in (
        ("Revenue", ("100000000000", "112000000000", "125440000000")),
        ("NetIncome", ("20000000000", "23000000000", "27600000000")),
    ):
        for year, value in zip(("FY2023", "FY2024", "FY2025"), values, strict=True):
            out.append(statement(f"E{n}", "ACME", metric, year, value, "fmp"))
            out.append(statement(f"E{n + 1}", "ACME", metric, year, value, "sec"))
            n += 2
    return out


def news_item() -> Evidence:
    """A dated current-report item (a key development)."""
    return passage(
        "E90",
        "ACME",
        "Acme announced a new partner programme for resellers on 2026-09-30.",
        doc_type="8-K",
    )


def risk_item() -> Evidence:
    """A filing passage that raises a risk."""
    return passage(
        "E91",
        "ACME",
        "Competition in the widget market is intense and may adversely affect our results.",
    )


async def bundle_for(evidence: list[Evidence]) -> SynthesisBundle:
    """Run the production synthesis over ``evidence`` and return its bundle."""
    return await compose(evidence)


async def draft(
    evidence: list[Evidence],
    *,
    template: str = "full_report",
    bundle: SynthesisBundle | None = None,
    degradation: DegradationReport | None = None,
) -> tuple[Draft, DraftInputs]:
    """Draft a report over ``evidence`` with the production drafter."""
    held = bundle if bundle is not None else await bundle_for(evidence)
    inputs = DraftInputs(
        report_id="rep_test",
        now=NOW,
        template=load_template(template),
        policy=load_policy(),
        entities=(ACME,),
        evidence=tuple(evidence),
        calculations=held.calculations,
        bundle=held,
        confidence=held.confidence,
        degradation=degradation,
    )
    return Drafter(load_drafter_config()).draft(inputs), inputs
