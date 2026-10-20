# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c1run10` (session `ses_583b3b236789`, template `company_profile`)
- Claims 14, evidence 42, tool calls 6, spans 91
- Challenge: 1
- Generated 2026-10-20T10:16:26.907795+00:00
- Metrics: 19 computed, 0 pending, 3 not available

## Metrics

| Metric | Name | Kind | Target | Result |
|---|---|---|---|---|
| FA-1 | Numerical Accuracy Rate | auto | >98% | 1 ratio (met) |
| FA-2 | Citation Accuracy | auto | 100% | 1 ratio (met) |
| FA-3 | Temporal Accuracy | auto+judge | 100% | 1 ratio (met) |
| FA-4 | Entity Accuracy | auto | 100% | 1 ratio (met) |
| FA-5 | Hallucination Rate | auto | 0 | 0 count (met) |
| CO-1 | Section Coverage | auto | 100% | 1 ratio (met) |
| CO-2 | Data Source Diversity | auto | >=4 source types | 3 count (not met) |
| CO-3 | Temporal Coverage | auto | >=3 years | 3 years (met) |
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | NOT AVAILABLE: no 10-K risk-factor text was retrieved, so there is nothing to compare with |
| AD-1 | Insight Density | judge | >=3 per page | 0.315856 per_page (not met) |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 8 count (not met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | NOT AVAILABLE: the template has no forward-looking section and the report has none |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | 4 rubric_1_5 (no threshold) |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | 2 rubric_1_5 (no threshold) |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 1 ratio (met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.666667 ratio (not met) |
| AB-2 | Error Recovery Rate | auto | >=90% | NOT AVAILABLE: no tool error occurred, so recovery was not exercised |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | 5 rubric_1_5 (no threshold) |
| AB-4 | Memory Utilization | auto | >=0.3 | 1 ratio (met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 552.015 seconds (not met) |

## Judge

Median of the valid samples at temperature 0. An auto+judge metric keeps its automated value; the review beside it is a second opinion, not part of that value.

| Metric | Role | Median | Samples | Spread | Models | Flags |
|---|---|---|---|---|---|---|
| FA-3 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CO-4 | review | no 10-K risk-factor text was retrieved, so there is nothing to compar… | 0 | 0 | - | - |
| AD-1 | value | 1 | 3 | 0 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| AD-4 | review | the report has no forward-looking or scenario statement | 0 | 0 | - | - |
| CS-1 | value | 4 | 3 | 2 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-2 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CS-3 | value | 2 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-4 | review | 5 | 3 | 0 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| AB-3 | value | 5 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |

**FA-3** - The document contains no statements where the period named in the prose differs from the period of the cited evidence. All financial claims explicitly state the fiscal year (e.g., FY2026) which matches the evidence period provided. The web page entries have 'no period' listed as evidence, and the p…

**AD-1** - The report contains one explicit analytical observation: the accelerated net income growth from FY2025 to FY2026, which compares two calculated growth rates and provides an implication. No other non-obvious observations are present.
- “MSFT: NetIncome growth accelerated from +15.5% (FY2025) to +31.3% (FY2026). Comparing the two rates is an interpretation of two calculation…” - Comparison of net income growth rates across FY2025 and FY2026.

**CS-1** - The report follows a sensible progression: executive summary → scope → company overview → financial analysis → key developments → methodology → data limitations → sources → calculations → verification. Sections largely build on one another with clear transitions, though the placement of Key Develop…
- “Executive Summary Microsoft Corp describes itself: Judson Althoff, Executive Vice President & Chief Executive Officer of Commercial Busines…” - Executive Summary introduces key facts before the detailed sections, establishing a clear starting point.
- “Key Developments 2026-09-15 (web_page, tier 5): Microsoft's new code of conduct promises more control over AI development / IT Pro. Sign up…” - The Key Developments section follows the financial analysis; while acceptable, it could be positioned earlier to mainta…
- “Research Methodology The plan (version 1, produced by default) was revised 0 time(s).” - Methodology appears after content sections, which is logical for transparency but could be placed earlier for reader co…

**CS-2** - The report is internally consistent. The financial figures in the Executive Summary match the Financial Analysis table. The growth rates cited in the text (e.g., +17.8% revenue growth) align with the calculations provided in the Calculation records and the table. There are no contradictory statemen…

**CS-3** - The executive summary covers only a subset of the body’s findings, omitting net income, growth rates, key developments, and caveats. It therefore fails to provide a faithful, complete account of the report.
- “Microsoft Corp describes itself: Judson Althoff, Executive Vice President & Chief Executive Officer of Commercial Business _(FACT, confiden…” - Only lists CEO and revenue, omitting other key metrics such as net income and growth rates.
- “MSFT revenue growth in FY2026 against the prior year was +17.8%. _(CALCULATION)_ MSFT gross profit for FY2026 was $225.47 billion. _(FACT)_…” - Excludes net income, net income growth, and operating income growth, which are present in the body.
- “2026-09-15 (web_page, tier 5): Microsoft's new code of conduct promises more control over AI development / IT Pro. Sign up today and you wi…” - Key developments listed in the body are absent from the summary.

**CS-4** - All headings clearly indicate the content of their sections, tables are used for comparative figures, prose is used for narrative and argument, and the layout is easy to read with no hard‑to‑interpret elements.

**AB-3** - The plan fully addresses all requested components—business overview, financial summary, key executives, and recent developments—in a logical sequence. Each step uses appropriate tools, and the final report step consolidates all evidence. No revisions are needed, and the plan is both complete and ec…

## Attribution

14 verified claims; 19 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| financial_data_api | 28 | 12 | 63% | 6 | 43% |
| web_search | 5 | 5 | 26% | 5 | 36% |
| vector_db_search | 4 | 2 | 11% | 3 | 21% |
| news_sentiment | 5 | 0 | 0% | 0 | 0% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| insight:trend_inflection | 1 | 1 | 3 |
| narrative_thread | 5 | 0 | 0 |
| sentiment_fact_alignment | 1 | 0 | 0 |

## Score

Challenge 1 (Company Profile): PROVISIONAL (metrics missing). Matrix points 42.2429 of 50; research quality 0.838 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 20 | 20 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 14.0625 | 15 | CO-1, CO-2, CO-3, CS-4 | CO-4 |
| insight | 3.8106 | 10 | AD-1, AD-2, AD-3, CS-1, CS-3 | AD-4 |
| architecture | 4.3698 | 5 | AB-1, AB-3, AB-4, AB-5 | AB-2 |
