# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c6run9` (session `ses_45f434706e55`, template `disambiguated_analysis`)
- Claims 30, evidence 179, tool calls 15, spans 198
- Challenge: 6
- Generated 2026-10-22T09:46:32.238986+00:00
- Metrics: 21 computed, 0 pending, 1 not available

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
| CO-3 | Temporal Coverage | auto | >=3 years | 4 years (met) |
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | 1 ratio (met) |
| AD-1 | Insight Density | judge | >=3 per page | 0 per_page (not met) |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 40 count (met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | NOT AVAILABLE: the template has no forward-looking section and the report has none |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | 2 rubric_1_5 (no threshold) |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | 5 rubric_1_5 (no threshold) |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 1 ratio (met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.866667 ratio (met) |
| AB-2 | Error Recovery Rate | auto | >=90% | 1 ratio (met) |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | 3 rubric_1_5 (no threshold) |
| AB-4 | Memory Utilization | auto | >=0.3 | 0 ratio (not met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 239.353 seconds (met) |

## Judge

Median of the valid samples at temperature 0. An auto+judge metric keeps its automated value; the review beside it is a second opinion, not part of that value.

| Metric | Role | Median | Samples | Spread | Models | Flags |
|---|---|---|---|---|---|---|
| FA-3 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CO-4 | review | 4 | 3 | 0 | groq/qwen/qwen3.8-27b | - |
| AD-1 | value | 0 | 3 | 5 | groq/openai/gpt-oss-20b, gemini/gemini-3.5-flash-… | - |
| AD-4 | review | the report has no forward-looking or scenario statement | 0 | 0 | - | - |
| CS-1 | value | 2 | 3 | 1 | groq/openai/gpt-oss-20b, gemini/gemini-3.5-flash-… | - |
| CS-2 | review | 5 | 3 | 0 | gemini/gemini-3.5-flash-lite | - |
| CS-3 | value | 5 | 3 | 3 | groq/openai/gpt-oss-20b, gemini/gemini-3.5-flash-… | - |
| CS-4 | review | 4 | 3 | 0 | gemini/gemini-3.5-flash-lite | - |
| AB-3 | value | 3 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |

**FA-3** - The document contains no statements where the period named in the prose differs from the period of the cited evidence. All financial claims (JPM revenue, net income, MS EPS) explicitly state periods (e.g., FY2025, FY2025Q3) that match the corresponding evidence periods. The remaining items are sour…

**CO-4** - The report's risk statements are direct excerpts from the company's 10-K filing. They cover the majority of the material risks listed in the filing, including regulatory, legal, geopolitical, and general economic/market risks. The only risks from the filing not explicitly covered by the report's st…

**AD-1** - No non‑obvious analytical observations are present in the report; all statements are facts, calculations, or data gaps.

**CS-1** - The document follows a standard institutional report template, starting with an executive summary, scope, and financial figures. However, it suffers from noticeable structural flaws and disjointed transitions. Most notably, Morgan Stanley's quarterly earnings metrics are randomly inserted into the …
- “Incomplete section (disclosed gap): The sources for the key developments section answered but held nothing usable for this request (web_sea…” - The key developments section is entirely empty due to missing sources, creating a dead end in the report's flow.

**CS-2** - The document contains no internal contradictions across its financial figures, calculations, or textual descriptions.

**CS-3** - The executive summary is concise, accurate, and completely faithful to the body of the report. It explicitly states that the report is incomplete due to missing key developments from sources, captures the exact financial figures and calculations presented for JPMorgan Chase, and aligns with the dat…
- “This report is incomplete. Key developments could not be completed from the available sources, so conclusions that depend on it are not off…” - Accurately reflects the report's disclosure that key developments are incomplete and explicitly points to data limitati…
- “JPM revenue for FY2025 was $182.45 billion.” - Correctly states JPMorgan Chase's FY2025 revenue matching the body's Financial Analysis table.
- “JPM revenue growth in FY2025 against the prior year was +2.8%.” - Accurately carries over the calculation result for JPM's year-over-year revenue growth from the body.
- “JPM net income for FY2025 was $57.00 billion.” - Faithfully reflects JPM's net income for FY2025 as reported in the body's table.

**CS-4** - The document is well structured with appropriate headings, a clear financial table comparing figures, and prose where explanations or arguments are presented. The sections are logical and easy to read, with only minor standard metadata/length omissions noted cleanly at the end.

**AB-3** - The initial plan covers the main aspects of the query with a logical order and appropriate tools, but it omits detailed substeps for key developments. Revision 2 is largely redundant and does not fix the gap, while revision 3 partially remedies the issue by adding the missing step. Overall the plan…
- “Declared gap in key_developments: its steps were removed to fit the call budget (recheck, s6, s7)” - The plan acknowledges missing substeps for key developments, indicating a gap in coverage.

## Benchmark (gold summary)

Company: none; gold summary: **NO_GOLD**.

| Metric | Name | Result | Detail |
|---|---|---|---|
| BM-1 | Gold fact coverage | NOT AVAILABLE: no gold summary exists for the run's companies (Banks, JPM, BAC, C, WFC, GS, MS); summaries exist f… |  |
| BM-2 | Numeric agreement with gold | NOT AVAILABLE: no gold summary exists for the run's companies (Banks, JPM, BAC, C, WFC, GS, MS); summaries exist f… |  |
| BM-3 | Required-theme overlap | NOT AVAILABLE: no gold summary exists for the run's companies (Banks, JPM, BAC, C, WFC, GS, MS); summaries exist f… |  |
| BM-4 | Gold risk-factor coverage | NOT AVAILABLE: no gold summary exists for the run's companies (Banks, JPM, BAC, C, WFC, GS, MS); summaries exist f… |  |
| BM-5 | Pairwise preference vs gold | NOT AVAILABLE: no gold summary exists for the run's companies (Banks, JPM, BAC, C, WFC, GS, MS); summaries exist f… |  |

## Attribution

30 verified claims; 26 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| sec_filing_search | 25 | 13 | 50% | 13 | 43% |
| financial_data_api | 144 | 12 | 46% | 16 | 53% |
| web_search | 5 | 1 | 4% | 1 | 3% |
| news_sentiment | 5 | 0 | 0% | 0 | 0% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| narrative_thread | 13 | 2 | 12 |
| conflict_resolution | 7 | 0 | 0 |
| insight:growth_vs_risk_text | 4 | 0 | 0 |
| sentiment_fact_alignment | 1 | 0 | 0 |

## Score

Challenge 6 (Ambiguous Query): PROVISIONAL (metrics missing). Matrix points 62.25 of 85; research quality 0.811 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 20 | 20 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 13.5 | 15 | CO-1, CO-2, CO-3, CO-4, CS-4 | - |
| insight | 11.25 | 25 | AD-1, AD-2, AD-3, CS-1, CS-3 | AD-4 |
| architecture | 17.5 | 25 | AB-1, AB-2, AB-3, AB-4, AB-5 | - |
