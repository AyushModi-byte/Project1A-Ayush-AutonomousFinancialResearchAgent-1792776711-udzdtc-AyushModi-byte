# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c3run6` (session `ses_a703497570a8`, template `risk_assessment`)
- Claims 58, evidence 210, tool calls 13, spans 234
- Challenge: 3
- Generated 2026-10-20T22:55:42.443431+00:00
- Metrics: 19 computed, 0 pending, 3 not available

## Metrics

| Metric | Name | Kind | Target | Result |
|---|---|---|---|---|
| FA-1 | Numerical Accuracy Rate | auto | >98% | 1 ratio (met) |
| FA-2 | Citation Accuracy | auto | 100% | 0.892473 ratio (not met) |
| FA-3 | Temporal Accuracy | auto+judge | 100% | 0.846154 ratio (not met) |
| FA-4 | Entity Accuracy | auto | 100% | 1 ratio (met) |
| FA-5 | Hallucination Rate | auto | 0 | 0 count (met) |
| CO-1 | Section Coverage | auto | 100% | 1 ratio (met) |
| CO-2 | Data Source Diversity | auto | >=4 source types | 5 count (met) |
| CO-3 | Temporal Coverage | auto | >=3 years | 5 years (met) |
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | 1 ratio (met) |
| AD-1 | Insight Density | judge | >=3 per page | NOT AVAILABLE: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model fail… |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 2 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 35 count (met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | 2 count (met) |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | NOT AVAILABLE: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model fail… |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | NOT AVAILABLE: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model fail… |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 0.833333 ratio (not met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.923077 ratio (met) |
| AB-2 | Error Recovery Rate | auto | >=90% | 1 ratio (met) |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | 3 rubric_1_5 (no threshold) |
| AB-4 | Memory Utilization | auto | >=0.3 | 0 ratio (not met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 1494.39 seconds (not met) |

## Judge

Median of the valid samples at temperature 0. An auto+judge metric keeps its automated value; the review beside it is a second opinion, not part of that value.

| Metric | Role | Median | Samples | Spread | Models | Flags |
|---|---|---|---|---|---|---|
| FA-3 | review | 1 of 3 judge samples were valid (at least 2 are needed): sample 1: ev… | 1 | 0 | groq/qwen/qwen3.8-27b | 2 sample(s) failed |
| CO-4 | review | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | 3 sample(s) failed |
| AD-1 | value | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | input cut; 3 sample(s) failed |
| AD-4 | review | 4.5 | 2 | 1 | groq/qwen/qwen3.8-27b, groq/openai/gpt-oss-20b | 1 sample(s) failed |
| CS-1 | value | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | input cut; 3 sample(s) failed |
| CS-2 | review | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | input cut; 3 sample(s) failed |
| CS-3 | value | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | input cut; 3 sample(s) failed |
| CS-4 | review | 0 of 3 judge samples were valid (at least 2 are needed): sample 0: ev… | 0 | 0 | - | input cut; 3 sample(s) failed |
| AB-3 | value | 3 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b | - |

**AD-4** - The document explicitly states that the scenarios are not forecasts and that no forward values are estimated. The assumptions for each scenario are clearly stated (persistence vs. reversion of reported rates) and are directly supported by the cited figures (the specific growth rates provided in the…

**AB-3** - The plan covers the query’s main components in a logical order and uses appropriate tools, but it lacks explicit justification for the revision and does not address any new gaps. Thus it is adequate but not excellent.
- “Revisions: 1 - version 2 (gap_check): change signals: restatement cue 'restated=true' in financial_data_api / added ['sig_restatement'], ch…” - The revision claims to add a restatement signal and modify s7, yet the original plan already includes a sig_restatement…

## Benchmark (gold summary)

Company: TSLA; gold summary: **AUTHORED**.

| Metric | Name | Result | Detail |
|---|---|---|---|
| BM-1 | Gold fact coverage | 0.8 ratio | facts=5 covered=4 missing=eps-diluted-fy |
| BM-2 | Numeric agreement with gold | 1 ratio | stated=4 agree=4 differ=none tolerance=0.005 |
| BM-3 | Required-theme overlap | 0.75 ratio | themes=4 covered=3 missing=incentives-tariffs |
| BM-4 | Gold risk-factor coverage | 0.5 ratio | headings=6 covered=3 risk_statements=49 method=lexical |
| BM-5 | Pairwise preference vs gold | NOT AVAILABLE: 0 of 4 pairwise samples were valid (at least 2, in both orders, are needed): sample 0: every judge … |  |

## Attribution

58 verified claims; 93 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| financial_data_api | 175 | 59 | 63% | 36 | 62% |
| sec_filing_search | 12 | 12 | 13% | 1 | 2% |
| news_sentiment | 10 | 10 | 11% | 5 | 9% |
| web_search | 10 | 9 | 10% | 11 | 19% |
| earnings_transcript | 3 | 3 | 3% | 6 | 10% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| sentiment_fact_alignment | 2 | 2 | 15 |
| conflict_resolution | 2 | 0 | 0 |
| insight:trend_inflection | 10 | 0 | 0 |
| narrative_thread | 9 | 0 | 0 |

## Score

Challenge 3 (Risk Assessment): PROVISIONAL (metrics missing). Matrix points 64.6457 of 75; research quality 0.834 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 23.9109 | 25 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 19.3333 | 20 | CO-1, CO-2, CO-3, CO-4, CS-4 | - |
| insight | 16 | 20 | AD-2, AD-3, AD-4 | AD-1, CS-1, CS-3 |
| architecture | 5.4015 | 10 | AB-1, AB-2, AB-3, AB-4, AB-5 | - |
