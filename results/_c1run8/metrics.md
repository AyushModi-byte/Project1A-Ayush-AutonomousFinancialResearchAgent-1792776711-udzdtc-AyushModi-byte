# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c1run8` (session `ses_122b7e19a3e8`, template `company_profile`)
- Claims 13, evidence 36, tool calls 5, spans 100
- Challenge: 1
- Generated 2026-10-19T08:58:00.687867+00:00
- Metrics: 20 computed, 0 pending, 2 not available

## Metrics

| Metric | Name | Kind | Target | Result |
|---|---|---|---|---|
| FA-1 | Numerical Accuracy Rate | auto | >98% | 1 ratio (met) |
| FA-2 | Citation Accuracy | auto | 100% | 1 ratio (met) |
| FA-3 | Temporal Accuracy | auto+judge | 100% | 1 ratio (met) |
| FA-4 | Entity Accuracy | auto | 100% | 1 ratio (met) |
| FA-5 | Hallucination Rate | auto | 0 | 0 count (met) |
| CO-1 | Section Coverage | auto | 100% | 1 ratio (met) |
| CO-2 | Data Source Diversity | auto | >=4 source types | 2 count (not met) |
| CO-3 | Temporal Coverage | auto | >=3 years | 3 years (met) |
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | NOT AVAILABLE: no 10-K risk-factor text was retrieved, so there is nothing to compare with |
| AD-1 | Insight Density | judge | >=3 per page | 0.588235 per_page (not met) |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 8 count (not met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | NOT AVAILABLE: the template has no forward-looking section and the report has none |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | 3 rubric_1_5 (no threshold) |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | 3 rubric_1_5 (no threshold) |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 1 ratio (met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.6 ratio (not met) |
| AB-2 | Error Recovery Rate | auto | >=90% | 1 ratio (met) |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | 5 rubric_1_5 (no threshold) |
| AB-4 | Memory Utilization | auto | >=0.3 | 0.4 ratio (met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 205.686 seconds (met) |

## Judge

Median of the valid samples at temperature 0. An auto+judge metric keeps its automated value; the review beside it is a second opinion, not part of that value.

| Metric | Role | Median | Samples | Spread | Models | Flags |
|---|---|---|---|---|---|---|
| FA-3 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CO-4 | review | no 10-K risk-factor text was retrieved, so there is nothing to compar… | 0 | 0 | - | - |
| AD-1 | value | 2 | 3 | 0 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| AD-4 | review | the report has no forward-looking or scenario statement | 0 | 0 | - | - |
| CS-1 | value | 3 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-2 | review | 5 | 3 | 0 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-3 | value | 3 | 3 | 1 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CS-4 | review | 2 | 3 | 2 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| AB-3 | value | 5 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |

**FA-3** - The document contains no statements where the prose period differs from the cited evidence period. All financial claims explicitly state the fiscal year (e.g., FY2026) which matches the evidence period. The news items provide dates in the prose that match the dates in the evidence titles. There are…

**AD-1** - The report contains two INTERPRETATION statements that compare FY2025 and FY2026 growth rates, which are non-obvious analytical observations.
- “MSFT: EPSDiluted growth accelerated from +15.6% (FY2025) to +31.6% (FY2026). Comparing the two rates is an interpretation of two calculatio…” - Comparison of growth rates shows acceleration.
- “MSFT: NetIncome growth accelerated from +15.5% (FY2025) to +31.3% (FY2026). Comparing the two rates is an interpretation of two calculation…” - Comparison of net income growth rates shows acceleration.

**CS-1** - The report follows a generally sensible order: summary, scope, overview, financials, developments, methodology, limitations, sources. However, the missing Company Overview creates a discontinuity, and the transition from Key Developments to Methodology is abrupt. Overall, the sections mostly connec…
- “_Company profile · report rep_82950768 v1_” - The document starts with a title and metadata, but the first substantive section is the Executive Summary, which is app…
- “## Company Overview _Not completed: the run holds no recorded evidence, calculation or synthesis record this section could cite Tried: ever…” - The Company Overview section is empty, creating a gap in the logical flow between Scope & Assumptions and Financial Ana…
- “## Key Developments 2026-07-27 (web_page, tier 5): Synopsys Advances Agentic AI Chip Design with AMD and Microsoft - Jul 27, 2026. _(FACT, …” - Key Developments are listed after Financial Analysis, which is acceptable, but the transition from analysis to events i…
- “## Research Methodology The plan (version 1, produced by default) was revised 0 time(s).” - Methodology follows Key Developments; while it explains data collection, it feels slightly out of place after the event…

**CS-2** - The report contains no statements that contradict each other regarding the same company, metric, period, or trend. All figures and growth rates are consistent across sections.

**CS-3** - The executive summary accurately reflects the financial figures presented in the body's 'Financial Analysis' section. However, it is not a complete or faithful account of the entire report. It omits the 'Key Developments' section, which contains significant recent news items, and it fails to includ…
- “MSFT revenue for FY2026 was $331.84 billion. _(FACT)_ MSFT revenue growth in FY2026 against the prior year was +17.8%. _(CALCULATION)_” - The summary provides specific financial figures (Revenue, Operating Income, Net Income) and growth rates that are direc…
- “## Key Developments” - The summary omits the 'Key Developments' section, which lists several material recent events (datacenter expansions, AI…
- “**Sections not completed:** Company Overview.” - The summary fails to carry over the body's explicit caveats regarding data limitations, specifically that the 'Company …
- “**Data currency.** Evidence was retrieved between 2026-10-17 and 2026-10-19; the most recent as-of date among the sources is 2026-10-17.” - The summary does not mention the 'Scope & Assumptions' or the specific data currency dates (as-of 2026-10-17), which ar…

**CS-4** - The document contains significant formatting and content mismatches. The 'Company Overview' section is empty of actual content, replaced by an error message. The 'Key Developments' section presents raw log data instead of a readable summary. The 'Data Limitations' section exposes internal system er…
- “## Company Overview _Not completed: the run holds no recorded evidence, calculation or synthesis record this section could cite Tried: ever…” - The section heading promises a company profile, but the content is a system error message stating the section was not c…
- “2026-07-27 (web_page, tier 5): Synopsys Advances Agentic AI Chip Design with AMD and Microsoft - Jul 27, 2026. _(FACT, confidence 0.05)_” - The 'Key Developments' section lists raw, unformatted log entries (dates, source types, confidence scores) rather than …
- “- **Data Limitations** - the planner used its template plan: no valid model plan after 2 repair passes; last problems: - no step uses repor…” - The 'Data Limitations' section contains raw, unformatted error logs and internal planner debugging information (e.g., '…

**AB-3** - The plan fully addresses all requested components—business overview, financial summary, key executives, and recent developments—in a logical sequence. Each step uses appropriate tools, and the final report step consolidates all evidence. No revisions are needed, and the plan is both complete and ec…

## Benchmark (gold summary)

Company: MSFT; gold summary: **NOT_AUTHORED**.

| Metric | Name | Result | Detail |
|---|---|---|---|
| BM-1 | Gold fact coverage | NOT AVAILABLE: the gold summary for MSFT is NOT AUTHORED: a person writes it from the company's filings (evaluatio… |  |
| BM-2 | Numeric agreement with gold | NOT AVAILABLE: the gold summary for MSFT is NOT AUTHORED: a person writes it from the company's filings (evaluatio… |  |
| BM-3 | Required-theme overlap | NOT AVAILABLE: the gold summary for MSFT is NOT AUTHORED: a person writes it from the company's filings (evaluatio… |  |
| BM-4 | Gold risk-factor coverage | NOT AVAILABLE: the gold summary for MSFT is NOT AUTHORED: a person writes it from the company's filings (evaluatio… |  |
| BM-5 | Pairwise preference vs gold | NOT AVAILABLE: the gold summary for MSFT is NOT AUTHORED: a person writes it from the company's filings (evaluatio… |  |

## Attribution

13 verified claims; 17 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| financial_data_api | 24 | 12 | 71% | 8 | 62% |
| web_search | 5 | 5 | 29% | 5 | 38% |
| news_sentiment | 5 | 0 | 0% | 0 | 0% |
| vector_db_search | 2 | 0 | 0% | 0 | 0% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| insight:trend_inflection | 2 | 2 | 6 |
| insight:sentiment_fact_divergence | 1 | 0 | 0 |
| narrative_thread | 5 | 0 | 0 |
| sentiment_fact_alignment | 1 | 0 | 0 |

## Score

Challenge 1 (Company Profile): PROVISIONAL (metrics missing). Matrix points 41.9743 of 50; research quality 0.857 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 20 | 20 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 13.125 | 15 | CO-1, CO-2, CO-3, CS-4 | CO-4 |
| insight | 3.9922 | 10 | AD-1, AD-2, AD-3, CS-1, CS-3 | AD-4 |
| architecture | 4.8571 | 5 | AB-1, AB-2, AB-3, AB-4, AB-5 | - |
