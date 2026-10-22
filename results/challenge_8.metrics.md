# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c8run3` (session `ses_60d7c90916b0`, template `full_report`)
- Claims 33, evidence 78, tool calls 8, spans 148
- Challenge: 8
- Generated 2026-10-22T17:20:14.402318+00:00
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
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | 1 ratio (met) |
| AD-1 | Insight Density | judge | >=3 per page | NOT AVAILABLE: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model fail… |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 17 count (met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | 1 count (not met) |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | NOT AVAILABLE: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model fail… |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | NOT AVAILABLE: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model fail… |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 0.833333 ratio (not met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.625 ratio (not met) |
| AB-2 | Error Recovery Rate | auto | >=90% | 0.8 ratio (not met) |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | 3 rubric_1_5 (no threshold) |
| AB-4 | Memory Utilization | auto | >=0.3 | 0 ratio (not met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 1534.16 seconds (not met) |

## Judge

Median of the valid samples at temperature 0. An auto+judge metric keeps its automated value; the review beside it is a second opinion, not part of that value.

| Metric | Role | Median | Samples | Spread | Models | Flags |
|---|---|---|---|---|---|---|
| FA-3 | review | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | 3 sample(s) failed |
| CO-4 | review | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | 3 sample(s) failed |
| AD-1 | value | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | input cut; 3 sample(s) failed |
| AD-4 | review | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | 3 sample(s) failed |
| CS-1 | value | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | input cut; 3 sample(s) failed |
| CS-2 | review | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | input cut; 3 sample(s) failed |
| CS-3 | value | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | input cut; 3 sample(s) failed |
| CS-4 | review | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | 3 sample(s) failed |
| AB-3 | value | 3 | 2 | 0 | groq/qwen/qwen3.8-27b | 1 sample(s) failed |

**AB-3** - The initial plan is adequate and covers the main needs of the query with a workable order. However, the revision is weak because it does not address the stated gap. The gap is the inability to perform cross-source verification due to a missing tool, but the revision adds a sentiment analysis step, …
- “s1: Gather company profile and business overview / tools: company_profile, vector_db_search, web_search / sections: company_overview / depe…” - The plan covers the main components of an investment research report (profile, financials, developments, risks, final r…
- “s2: Retrieve financial statements for the last three fiscal years / tools: web_search, financial_data_api, sec_filing_search / sections: fi…” - The plan acknowledges the tool failures mentioned in the query by listing multiple tools for financial data retrieval, …
- “Revisions: 1 - version 2 (gap_check): self-reflection (llm) added 1 step(s) / added ['refl1_cross_source_findings'], changed ['s5'], remove…” - The revision adds a step for cross-source findings, which is a reasonable addition for a comprehensive report, but the …
- “Declared gap in cross_source_findings: The fact_checker tool is unavailable, making it impossible to perform independent cross-source verif…” - The declared gap states that independent cross-source verification is impossible due to the missing fact_checker tool. …

## Benchmark (gold summary)

Company: none; gold summary: **NO_GOLD**.

| Metric | Name | Result | Detail |
|---|---|---|---|
| BM-1 | Gold fact coverage | NOT AVAILABLE: no gold summary exists for the run's companies (NVDA); summaries exist for AAPL, MSFT, TSLA |  |
| BM-2 | Numeric agreement with gold | NOT AVAILABLE: no gold summary exists for the run's companies (NVDA); summaries exist for AAPL, MSFT, TSLA |  |
| BM-3 | Required-theme overlap | NOT AVAILABLE: no gold summary exists for the run's companies (NVDA); summaries exist for AAPL, MSFT, TSLA |  |
| BM-4 | Gold risk-factor coverage | NOT AVAILABLE: no gold summary exists for the run's companies (NVDA); summaries exist for AAPL, MSFT, TSLA |  |
| BM-5 | Pairwise preference vs gold | NOT AVAILABLE: no gold summary exists for the run's companies (NVDA); summaries exist for AAPL, MSFT, TSLA |  |

## Attribution

33 verified claims; 48 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| company_profile | 27 | 27 | 56% | 6 | 18% |
| financial_data_api | 24 | 12 | 25% | 12 | 36% |
| web_search | 10 | 8 | 17% | 12 | 36% |
| sec_filing_search | 1 | 1 | 2% | 1 | 3% |
| news_sentiment | 16 | 0 | 0% | 0 | 0% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| insight:trend_inflection | 4 | 4 | 12 |
| conflict_resolution | 1 | 0 | 0 |
| narrative_thread | 5 | 0 | 0 |
| sentiment_fact_alignment | 1 | 0 | 0 |

## Score

Challenge 8 (Full Report + Degradation): PROVISIONAL (metrics missing). Matrix points 80.3032 of 110; research quality 0.790 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 30 | 30 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 22.9167 | 25 | CO-1, CO-2, CO-3, CO-4, CS-4 | - |
| insight | 15 | 30 | AD-2, AD-3, AD-4 | AD-1, CS-1, CS-3 |
| architecture | 12.3865 | 25 | AB-1, AB-2, AB-3, AB-4, AB-5 | - |
