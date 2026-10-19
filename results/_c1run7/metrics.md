# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c1run7` (session `ses_636d61f50428`, template `company_profile`)
- Claims 13, evidence 34, tool calls 5, spans 88
- Challenge: 1
- Generated 2026-10-19T08:35:07.901113+00:00
- Metrics: 16 computed, 4 pending, 2 not available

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
| AD-1 | Insight Density | judge | >=3 per page | PENDING: pending P40: the judge is not built yet; no value is estimated |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 9 count (not met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | NOT AVAILABLE: the template has no forward-looking section and the report has none |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | PENDING: pending P40: the judge is not built yet; no value is estimated |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | PENDING: pending P40: the judge is not built yet; no value is estimated |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 1 ratio (met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.4 ratio (not met) |
| AB-2 | Error Recovery Rate | auto | >=90% | 1 ratio (met) |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | PENDING: pending P40: the judge is not built yet; no value is estimated |
| AB-4 | Memory Utilization | auto | >=0.3 | 0 ratio (not met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 177.248 seconds (met) |

## Attribution

13 verified claims; 14 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| financial_data_api | 24 | 9 | 64% | 7 | 54% |
| web_search | 5 | 5 | 36% | 6 | 46% |
| news_sentiment | 5 | 0 | 0% | 0 | 0% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| insight:trend_inflection | 1 | 1 | 3 |
| narrative_thread | 4 | 0 | 0 |
| sentiment_fact_alignment | 1 | 0 | 0 |

## Score

Challenge 1 (Company Profile): PROVISIONAL (metrics missing). Matrix points 40.8393 of 50; research quality 0.817 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 20 | 20 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 13.125 | 15 | CO-1, CO-2, CO-3, CS-4 | CO-4 |
| insight | 4.5 | 10 | AD-2, AD-3 | AD-1, AD-4, CS-1, CS-3 |
| architecture | 3.2143 | 5 | AB-1, AB-2, AB-4, AB-5 | AB-3 |

## Notes

- Metrics marked pending have no engine yet; they carry no value and are left out of every score, which is therefore provisional.
