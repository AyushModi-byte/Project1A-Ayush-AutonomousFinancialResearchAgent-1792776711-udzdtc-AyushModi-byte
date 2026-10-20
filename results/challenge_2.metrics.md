# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c2run3` (session `ses_594667700121`, template `earnings_analysis`)
- Claims 18, evidence 66, tool calls 10, spans 118
- Challenge: 2
- Generated 2026-10-20T19:19:23.657991+00:00
- Metrics: 21 computed, 0 pending, 1 not available

## Metrics

| Metric | Name | Kind | Target | Result |
|---|---|---|---|---|
| FA-1 | Numerical Accuracy Rate | auto | >98% | 1 ratio (met) |
| FA-2 | Citation Accuracy | auto | 100% | 1 ratio (met) |
| FA-3 | Temporal Accuracy | auto+judge | 100% | 0.5 ratio (not met) |
| FA-4 | Entity Accuracy | auto | 100% | 1 ratio (met) |
| FA-5 | Hallucination Rate | auto | 0 | 0 count (met) |
| CO-1 | Section Coverage | auto | 100% | 1 ratio (met) |
| CO-2 | Data Source Diversity | auto | >=4 source types | 3 count (not met) |
| CO-3 | Temporal Coverage | auto | >=3 years | 2 years (not met) |
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | NOT AVAILABLE: no 10-K risk-factor text was retrieved, so there is nothing to compare with |
| AD-1 | Insight Density | judge | >=3 per page | 0 per_page (not met) |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 12 count (met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | 0 count (not met) |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | 3 rubric_1_5 (no threshold) |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | 1 rubric_1_5 (no threshold) |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 1 ratio (met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.8 ratio (met) |
| AB-2 | Error Recovery Rate | auto | >=90% | 1 ratio (met) |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | 4 rubric_1_5 (no threshold) |
| AB-4 | Memory Utilization | auto | >=0.3 | 0 ratio (not met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 553.752 seconds (not met) |

## Judge

Median of the valid samples at temperature 0. An auto+judge metric keeps its automated value; the review beside it is a second opinion, not part of that value.

| Metric | Role | Median | Samples | Spread | Models | Flags |
|---|---|---|---|---|---|---|
| FA-3 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CO-4 | review | no 10-K risk-factor text was retrieved, so there is nothing to compar… | 0 | 0 | - | - |
| AD-1 | value | 0 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| AD-4 | review | the report has no forward-looking or scenario statement | 0 | 0 | - | - |
| CS-1 | value | 3 | 3 | 3 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-2 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CS-3 | value | 1 | 3 | 0 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-4 | review | 5 | 3 | 2 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| AB-3 | value | 4 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |

**FA-3** - The document contains no prose statements that name a specific fiscal period (e.g., FY2026Q3, Q2 2026) which conflicts with the period of the cited evidence. The only statement explicitly naming a period in the prose is the first one, which names 'FY2026Q3' and cites evidence with 'no period' (whic…

**AD-1** - The report contains only factual statements, uncertainties, and source citations; it does not include any analysis that relates multiple facts, draws comparisons, or presents implications. Therefore no non‑obvious analytical observations are present to list.

**CS-1** - The report is structured in a sensible, recognizable order for an earnings analysis, moving from scope to financial tables to key developments and quantitative metrics. However, it suffers from a missing executive summary and a key developments section that reads as a raw chronological list of exce…

**CS-2** - The report contains no self-contradictions. The financial figures (Revenue, Net Income, EPS) and their year-over-year growth percentages are consistent across the Financial Analysis table, the Quantitative Analysis calculation records, and the cited sources. The descriptions of the quarter's perfor…

**CS-3** - The executive summary is empty and does not summarize the body’s findings, caveats, or gaps, making it misleading/absent.
- “_Not completed: the run holds no recorded evidence, calculation or synthesis record this section could cite Tried: every evidence record, c…” - Executive summary contains no content and does not reflect the body.

**CS-4** - The document uses headings that accurately reflect the content of each section (e.g., 'Financial Analysis' contains the financial table, 'Key Developments' contains the narrative). Tables are appropriately used for comparing financial figures and listing sources, while prose is used for the argumen…

**AB-3** - The plan is adequate to good. It covers all parts of the query (financials, consensus, earnings call) in a workable order with suitable tools. There are no revisions, so the criterion regarding revisions is vacuously satisfied or not applicable, but the initial plan is solid. It is not 'Excellent' …
- “s1: Retrieve recent quarterly financial statements and verify earnings figures from memory records. / tools: financial_data_api, sec_filing…” - The plan covers the query's main components (financials, consensus comparison, earnings call takeaways) in a logical or…
- “s2: Fetch consensus estimates and actual earnings results via web search. / tools: web_search, news_sentiment, vector_db_search / sections:…” - The plan includes a step to fetch consensus estimates and actual results, addressing the comparison requirement.
- “s3: Extract key takeaways from the latest earnings call transcript. / tools: earnings_transcript, sec_filing_search, web_search / sections:…” - The plan includes a step to extract key takeaways from the earnings call, addressing the qualitative analysis requireme…
- “s4: Generate the final earnings analysis report incorporating all required sections. / tools: report_generator / sections: executive_summar…” - The plan includes a final step to generate the report, integrating all previous steps.

## Benchmark (gold summary)

Company: AAPL; gold summary: **AUTHORED**.

| Metric | Name | Result | Detail |
|---|---|---|---|
| BM-1 | Gold fact coverage | 0 ratio | facts=5 covered=0 missing=revenue-fy,gross-profit-fy,operating-income-fy,net-income-fy,eps-diluted-fy |
| BM-2 | Numeric agreement with gold | NOT AVAILABLE: the report states none of the gold facts: nothing to compare |  |
| BM-3 | Required-theme overlap | 0.5 ratio | themes=4 covered=2 missing=tariffs-supply-chain,regulatory-antitrust |
| BM-4 | Gold risk-factor coverage | 0 ratio | headings=6 covered=0 risk_statements=0 method=lexical |
| BM-5 | Pairwise preference vs gold | 4.5 rubric_1_5 | samples=5,5,4,4 models=groq/qwen/qwen3.8-27b+gemini/gemini-3.5-flash-lite+groq/openai/gpt-oss-20b |

## Attribution

18 verified claims; 18 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| web_search | 10 | 10 | 56% | 11 | 61% |
| financial_data_api | 48 | 6 | 33% | 0 | 0% |
| earnings_transcript | 2 | 1 | 6% | 3 | 17% |
| sec_filing_search | 1 | 1 | 6% | 1 | 6% |
| news_sentiment | 5 | 0 | 0% | 0 | 0% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| narrative_thread | 5 | 0 | 0 |
| sentiment_fact_alignment | 2 | 0 | 0 |

## Score

Challenge 2 (Earnings Analysis): PROVISIONAL (metrics missing). Matrix points 50.3335 of 70; research quality 0.703 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 22.9167 | 25 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 17.0833 | 20 | CO-1, CO-2, CO-3, CS-4 | CO-4 |
| insight | 3.75 | 15 | AD-1, AD-2, AD-3, AD-4, CS-1, CS-3 | - |
| architecture | 6.5835 | 10 | AB-1, AB-2, AB-3, AB-4, AB-5 | - |
