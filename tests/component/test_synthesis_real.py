"""Synthesis over real recorded MSFT, NVDA, AAPL and TSLA evidence (P30).

The evidence is what the production extractors made of responses the providers actually sent (the
P07-P13 cassettes): five years of Microsoft and NVIDIA statements from FMP, Yahoo and SEC XBRL,
NVIDIA's 10-K risk factors, an Apple earnings release and peer matrix, a week of Tesla news with
sentiment scores, Microsoft web pages and profile text. The calculations come from the **real**
calculation engine; nothing is typed in except one labelled addition:

**Disclosed gap in the recorded set.** No company has both recorded sentiment and recorded
fundamentals: Tesla has seven scored articles but no statements, and its mean score (-0.17) is
neutral under the configured band anyway. To demonstrate alignment on real fundamentals, three
*synthetic* negative news items about Microsoft are added (ids ``SYN1``..``SYN3``, test-only,
CLAUDE.md section 0.2). The divergence insight below is therefore a demonstration of the rule on
real growth figures, not a finding about Microsoft's coverage.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal

from ara.models.enums import ClaimKind, InsightKind
from ara.models.evidence import Evidence
from synthesis.bundle import SynthesisBundle, trace_problems
from synthesis.narrative import uncited
from tests.component import norm_real as real
from tests.unit.norm_support import call_record, make_normalizer, quantity_of
from tests.unit.synth_support import compose, news

NOW = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
_CACHE: list[tuple[list[Evidence], SynthesisBundle]] = []


async def _world() -> tuple[list[Evidence], SynthesisBundle]:
    if not _CACHE:
        normalizer = make_normalizer()
        evidence: list[Evidence] = []
        for tool, result in (
            ("financial_data_api", await real.financial_data("MSFT")),
            ("financial_data_api", await real.financial_data("NVDA")),
            ("sec_filing_search", await real.sec_section()),
            ("news_sentiment", await real.news_sentiment()),
            ("earnings_transcript", await real.transcript()),
            ("peer_comparison", await real.peer_matrix()),
            ("web_search", await real.web_search()),
            ("company_profile", await real.profile()),
        ):
            new, _ = await normalizer.normalize(call_record(tool, result.data))
            evidence.extend(new)
        evidence += [  # SYNTHETIC, labelled in the module docstring
            news("SYN1", "MSFT", "-0.80", 1),
            news("SYN2", "MSFT", "-0.70", 2),
            news("SYN3", "MSFT", "-0.60", 3),
        ]
        _CACHE.append((evidence, await compose(evidence, now=NOW)))
    return _CACHE[0]


async def test_the_bundle_has_at_least_five_cross_source_instances() -> None:
    _, bundle = await _world()
    assert bundle.cross_source_instances >= 5
    assert len(bundle.threads) >= 5
    assert all(len(set(t.source_types)) >= 2 for t in bundle.threads if not t.single_source)


async def test_there_is_an_alignment_insight_on_real_microsoft_growth() -> None:
    _, bundle = await _world()
    (divergence,) = [i for i in bundle.insights if i.kind is InsightKind.SENTIMENT_FACT_DIVERGENCE]
    assert divergence.entity_ids == ("MSFT",)
    assert divergence.label is ClaimKind.INTERPRETATION
    assert "news sentiment is negative (mean score -0.70 over 3 items)" in divergence.statement
    assert "Revenue rose" in divergence.statement
    assert set(divergence.evidence_ids) >= {"SYN1", "SYN2", "SYN3"}
    (alignment,) = [a for a in bundle.alignments if a.entity_id == "MSFT"]
    assert alignment.verdict == "divergent"


async def test_the_recorded_tesla_sentiment_is_neutral_and_has_no_fundamentals_to_meet() -> None:
    _, bundle = await _world()
    assert not [a for a in bundle.alignments if a.entity_id == "TSLA"]
    assert any("TSLA" in n and "no factual trend" in n for n in bundle.notes)


async def test_every_sentence_of_every_thread_and_insight_is_traceable() -> None:
    evidence, bundle = await _world()
    problems = trace_problems(
        bundle.threads,
        bundle.insights,
        {e.evidence_id for e in evidence},
        {c.calc_id for c in bundle.calculations},
    )
    assert problems == []
    assert all(uncited(t.thesis) == [] for t in bundle.threads)
    assert all(re.search(r"\[[A-Z]+\d+\]", i.statement) for i in bundle.insights)
    assert all(i.label is ClaimKind.INTERPRETATION and i.premises for i in bundle.insights)


async def test_the_calculations_are_the_engines_and_agree_with_arithmetic_done_here() -> None:
    evidence, bundle = await _world()
    by_id = {e.evidence_id: e for e in evidence}
    checked = 0
    for calc in bundle.calculations:
        if calc.calc_type.value != "growth_yoy":
            continue
        cur = quantity_of(by_id[calc.input_evidence["current"]])
        prior = quantity_of(by_id[calc.input_evidence["prior"]])
        assert abs(calc.result.value - (cur.base_value / prior.base_value - 1)) < Decimal("1e-9")
        checked += 1
    assert checked >= 10
    assert bundle.original_calculations == len(bundle.calculations) >= 10  # AD-3 headroom


async def test_microsofts_revenue_growth_is_reported_with_three_independent_origins() -> None:
    _, bundle = await _world()
    thread = next(t for t in bundle.threads if t.theme == "Revenue trend" and "MSFT" in t.thesis)
    assert thread.single_source is False
    assert "held by 3 independent origins (high)" in thread.thesis
    assert {"regulatory_filing", "structured_data"} <= set(thread.source_types)


async def test_a_company_with_only_provider_data_gets_a_thread_labelled_single_source() -> None:
    _, bundle = await _world()
    nvda = [t for t in bundle.threads if t.theme == "Revenue trend" and "NVDA" in t.thesis]
    assert nvda
    assert nvda[0].single_source is True
    assert "rests on one kind of source (structured_data)" in nvda[0].thesis


async def test_nvidias_filing_text_is_read_for_risks_beside_its_growth() -> None:
    _, bundle = await _world()
    rules = {i.rule for i in bundle.insights if "NVDA" in i.entity_ids}
    assert "growth_vs_risk_text" in rules
    risk = next(t for t in bundle.threads if t.theme == "risk disclosure" and "NVDA" in t.thesis)
    assert "10-K" in risk.thesis


async def test_figures_that_were_not_settled_are_not_computed_from() -> None:
    _, bundle = await _world()
    assert any("was not settled (range_reported)" in n for n in bundle.notes)
    assert not any("DepreciationAndAmortization" in c.formula for c in bundle.calculations)


async def test_the_bundle_says_what_it_could_not_do() -> None:
    _, bundle = await _world()
    assert any("management tone was not scored" in n for n in bundle.notes)
    assert any("no stance classifier" in n for n in bundle.notes)
