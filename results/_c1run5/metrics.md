# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c1run5` (session `ses_c328c7189c73`, template `full_report`)
- Claims 25, evidence 55, tool calls 10, spans 158
- Challenge: 1
- Generated 2026-10-18T20:41:06.306486+00:00
- Metrics: 17 computed, 4 pending, 1 not available

## Metrics

| Metric | Name | Kind | Target | Result |
|---|---|---|---|---|
| FA-1 | Numerical Accuracy Rate | auto | >98% | 1 ratio (met) |
| FA-2 | Citation Accuracy | auto | 100% | 1 ratio (met) |
| FA-3 | Temporal Accuracy | auto+judge | 100% | 0.916667 ratio (not met) |
| FA-4 | Entity Accuracy | auto | 100% | 1 ratio (met) |
| FA-5 | Hallucination Rate | auto | 0 | 0 count (met) |
| CO-1 | Section Coverage | auto | 100% | 1 ratio (met) |
| CO-2 | Data Source Diversity | auto | >=4 source types | 3 count (not met) |
| CO-3 | Temporal Coverage | auto | >=3 years | 3 years (met) |
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | 1 ratio (met) |
| AD-1 | Insight Density | judge | >=3 per page | PENDING: pending P40: the judge is not built yet; no value is estimated |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 12 count (met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | 1 count (not met) |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | PENDING: pending P40: the judge is not built yet; no value is estimated |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | PENDING: pending P40: the judge is not built yet; no value is estimated |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 0.833333 ratio (not met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.7 ratio (met) |
| AB-2 | Error Recovery Rate | auto | >=90% | NOT AVAILABLE: no tool error occurred, so recovery was not exercised |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | PENDING: pending P40: the judge is not built yet; no value is estimated |
| AB-4 | Memory Utilization | auto | >=0.3 | 0 ratio (not met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 189.556 seconds (met) |

## Attribution

25 verified claims; 26 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| financial_data_api | 32 | 12 | 46% | 10 | 40% |
| sec_filing_search | 8 | 8 | 31% | 8 | 32% |
| web_search | 5 | 5 | 19% | 5 | 20% |
| earnings_transcript | 1 | 1 | 4% | 1 | 4% |
| news_sentiment | 9 | 0 | 0% | 0 | 0% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| insight:trend_inflection | 1 | 1 | 3 |
| conflict_resolution | 1 | 0 | 0 |
| insight:growth_vs_risk_text | 3 | 0 | 0 |
| narrative_thread | 7 | 0 | 0 |
| sentiment_fact_alignment | 2 | 0 | 0 |

## Score

Challenge 1 (Company Profile): PROVISIONAL (metrics missing). Matrix points 41.8055 of 50; research quality 0.827 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 19.7222 | 20 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 13.75 | 15 | CO-1, CO-2, CO-3, CO-4, CS-4 | - |
| insight | 5 | 10 | AD-2, AD-3, AD-4 | AD-1, CS-1, CS-3 |
| architecture | 3.3333 | 5 | AB-1, AB-4, AB-5 | AB-2, AB-3 |

## Notes

- Metrics marked pending have no engine yet; they carry no value and are left out of every score, which is therefore provisional.
