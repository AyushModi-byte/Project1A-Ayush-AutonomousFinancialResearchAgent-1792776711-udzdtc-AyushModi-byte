# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c1run12` (session `ses_6a1b3664e674`, template `company_profile`)
- Claims 19, evidence 126, tool calls 7, spans 108
- Challenge: 1
- Generated 2026-10-20T16:29:43.314456+00:00
- Metrics: 20 computed, 0 pending, 2 not available

## Metrics

| Metric | Name | Kind | Target | Result |
|---|---|---|---|---|
| FA-1 | Numerical Accuracy Rate | auto | >98% | 1 ratio (met) |
| FA-2 | Citation Accuracy | auto | 100% | 1 ratio (met) |
| FA-3 | Temporal Accuracy | auto+judge | 100% | 0.888889 ratio (not met) |
| FA-4 | Entity Accuracy | auto | 100% | 1 ratio (met) |
| FA-5 | Hallucination Rate | auto | 0 | 0 count (met) |
| CO-1 | Section Coverage | auto | 100% | 1 ratio (met) |
| CO-2 | Data Source Diversity | auto | >=4 source types | 3 count (not met) |
| CO-3 | Temporal Coverage | auto | >=3 years | 3 years (met) |
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | NOT AVAILABLE: no 10-K risk-factor text was retrieved, so there is nothing to compare with |
| AD-1 | Insight Density | judge | >=3 per page | 0.632111 per_page (not met) |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 10 count (met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | NOT AVAILABLE: the template has no forward-looking section and the report has none |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | 4 rubric_1_5 (no threshold) |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | 2 rubric_1_5 (no threshold) |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 1 ratio (met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.571429 ratio (not met) |
| AB-2 | Error Recovery Rate | auto | >=90% | 1 ratio (met) |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | 5 rubric_1_5 (no threshold) |
| AB-4 | Memory Utilization | auto | >=0.3 | 0 ratio (not met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 812.766 seconds (not met) |

## Judge

Median of the valid samples at temperature 0. An auto+judge metric keeps its automated value; the review beside it is a second opinion, not part of that value.

| Metric | Role | Median | Samples | Spread | Models | Flags |
|---|---|---|---|---|---|---|
| FA-3 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CO-4 | review | no 10-K risk-factor text was retrieved, so there is nothing to compar… | 0 | 0 | - | - |
| AD-1 | value | 3 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| AD-4 | review | the report has no forward-looking or scenario statement | 0 | 0 | - | - |
| CS-1 | value | 4 | 3 | 0 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-2 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CS-3 | value | 2 | 3 | 0 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-4 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| AB-3 | value | 5 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |

**FA-3** - The prose periods for all financial claims (FY2026, FY2025, FY2024) align with the periods specified in their corresponding evidence fields. The web page citations contain internal dates that match the citation headers, and the 'no period' evidence fields for descriptive or market data do not confl…

**AD-1** - The report contains two explicit interpretations regarding the acceleration of EPS and Net Income growth, which relate multiple data points to draw a trend. Additionally, a key development fact draws a non-obvious comparison between Microsoft's capital expenditure trajectory and NVIDIA's gross marg…
- “MSFT: EPSDiluted growth accelerated from +15.6% (FY2025) to +31.6% (FY2026). Comparing the two rates is an interpretation of two calculatio…” - Relates two growth rates to identify a trend (acceleration).
- “MSFT: NetIncome growth accelerated from +15.5% (FY2025) to +31.3% (FY2026). Comparing the two rates is an interpretation of two calculation…” - Relates two growth rates to identify a trend (acceleration).
- “Microsoft’s capital expenditures reached $116 billion in the year ended June 2026, nearly 5x the level four years earlier, while NVIDIA has…” - Draws a comparison between Microsoft's capex growth and NVIDIA's gross margin performance.

**CS-1** - The report follows a sensible progression: summary, scope, overview, financials, developments, then methodology and limitations. Claims are introduced before use, and transitions are generally smooth. Minor ordering choices (methodology after analysis) create small gaps, but overall coherence is st…
- “Executive Summary” - Provides high‑level facts before any context, which is acceptable but repeats later in Company Overview.
- “Key Developments” - Placed after Financial Analysis; the flow is logical but could be earlier to set context for numbers.
- “Research Methodology” - Appears after Key Developments; methodology is usually earlier, but still understandable.

**CS-2** - The report is internally consistent. The financial figures in the Executive Summary match the Financial Analysis table. The growth rates cited in the 'Key Developments' section (18% revenue growth) are consistent with the calculated growth rate (17.8%) within the context of rounding and source diff…

**CS-3** - The executive summary covers only a subset of the body’s financial figures and ignores major findings (net income, EPS), key developments, and stated uncertainties. It therefore provides an incomplete and somewhat misleading snapshot of the report’s content.
- “MSFT revenue for FY2026 was $331.84 billion.” - Summary omits other key financial metrics such as net income, diluted EPS, and operating income growth.
- “MSFT operating income for FY2026 was $155.24 billion.” - Summary fails to mention the body’s caveats, uncertainties about executive officer listings, and key developments.

**CS-4** - The document uses headings that accurately reflect the content of each section. Tables are appropriately used for structured data such as executive officers, financial metrics, and source lists, while prose is used for narrative descriptions and interpretations. The formatting is clear and readable…

**AB-3** - The plan fully addresses all requested components—business overview, financial summary, key executives, and recent developments—in a logical sequence. Each step uses appropriate tools, and the final report step consolidates all evidence. No revisions are needed, and the plan is both complete and ec…

## Benchmark (gold summary)

Company: MSFT; gold summary: **AUTHORED**.

| Metric | Name | Result | Detail |
|---|---|---|---|
| BM-1 | Gold fact coverage | 1 ratio | facts=5 covered=5 missing=none |
| BM-2 | Numeric agreement with gold | 1 ratio | stated=5 agree=5 differ=none tolerance=0.005 |
| BM-3 | Required-theme overlap | 0.75 ratio | themes=4 covered=3 missing=segment-mix |
| BM-4 | Gold risk-factor coverage | 0 ratio | headings=8 covered=0 risk_statements=0 method=lexical |
| BM-5 | Pairwise preference vs gold | 5 rubric_1_5 | samples=5,2,5,5 models=groq/openai/gpt-oss-20b+groq/qwen/qwen3.8-27b+gemini/gemini-3.5-flash-lite |

## Attribution

19 verified claims; 41 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| company_profile | 21 | 21 | 51% | 6 | 32% |
| financial_data_api | 93 | 15 | 37% | 7 | 37% |
| web_search | 5 | 5 | 12% | 5 | 26% |
| news_sentiment | 7 | 0 | 0% | 0 | 0% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| insight:trend_inflection | 2 | 2 | 6 |
| conflict_resolution | 1 | 0 | 0 |
| narrative_thread | 6 | 0 | 0 |
| sentiment_fact_alignment | 1 | 0 | 0 |

## Score

Challenge 1 (Company Profile): PROVISIONAL (metrics missing). Matrix points 41.2989 of 50; research quality 0.784 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 19.6296 | 20 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 14.0625 | 15 | CO-1, CO-2, CO-3, CS-4 | CO-4 |
| insight | 4.4214 | 10 | AD-1, AD-2, AD-3, CS-1, CS-3 | AD-4 |
| architecture | 3.1854 | 5 | AB-1, AB-2, AB-3, AB-4, AB-5 | - |
