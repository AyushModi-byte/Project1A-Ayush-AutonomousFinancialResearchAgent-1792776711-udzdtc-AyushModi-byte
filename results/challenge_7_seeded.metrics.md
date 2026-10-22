# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c7run6` (session `ses_6adb3150a1ee`, template `sector_thematic`)
- Claims 83, evidence 71, tool calls 25, spans 250
- Challenge: 7
- Generated 2026-10-22T13:33:04.552075+00:00
- Metrics: 19 computed, 0 pending, 3 not available

## Metrics

| Metric | Name | Kind | Target | Result |
|---|---|---|---|---|
| FA-1 | Numerical Accuracy Rate | auto | >98% | 1 ratio (met) |
| FA-2 | Citation Accuracy | auto | 100% | 0.985915 ratio (not met) |
| FA-3 | Temporal Accuracy | auto+judge | 100% | 0 ratio (not met) |
| FA-4 | Entity Accuracy | auto | 100% | 0.984127 ratio (not met) |
| FA-5 | Hallucination Rate | auto | 0 | 0 count (met) |
| CO-1 | Section Coverage | auto | 100% | 1 ratio (met) |
| CO-2 | Data Source Diversity | auto | >=4 source types | 3 count (not met) |
| CO-3 | Temporal Coverage | auto | >=3 years | NOT AVAILABLE: no cited evidence carries a period, so no years are covered |
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | NOT AVAILABLE: no 10-K risk-factor text was retrieved, so there is nothing to compare with |
| AD-1 | Insight Density | judge | >=3 per page | 0 per_page (not met) |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 0 count (not met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | 3 count (met) |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | 3 rubric_1_5 (no threshold) |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | 3.5 rubric_1_5 (no threshold) |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 1 ratio (met) |
| AB-1 | Tool Efficiency | auto | >=70% | 1 ratio (met) |
| AB-2 | Error Recovery Rate | auto | >=90% | NOT AVAILABLE: no tool error occurred, so recovery was not exercised |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | 4 rubric_1_5 (no threshold) |
| AB-4 | Memory Utilization | auto | >=0.3 | 66 ratio (met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 1849.65 seconds (not met) |

## Judge

Median of the valid samples at temperature 0. An auto+judge metric keeps its automated value; the review beside it is a second opinion, not part of that value.

| Metric | Role | Median | Samples | Spread | Models | Flags |
|---|---|---|---|---|---|---|
| FA-3 | review | 5 | 3 | 0 | gemini/gemini-3.5-flash-lite | - |
| CO-4 | review | no 10-K risk-factor text was retrieved, so there is nothing to compar… | 0 | 0 | - | - |
| AD-1 | value | 0 | 3 | 0 | gemini/gemini-3.5-flash-lite | input cut |
| AD-4 | review | 5 | 3 | 0 | groq/openai/gpt-oss-20b, gemini/gemini-3.5-flash-… | - |
| CS-1 | value | 3 | 3 | 0 | gemini/gemini-3.5-flash-lite | input cut |
| CS-2 | review | 5 | 3 | 0 | gemini/gemini-3.5-flash-lite | input cut |
| CS-3 | value | 3.5 | 2 | 1 | gemini/gemini-3.5-flash-lite | input cut; 1 sample(s) failed |
| CS-4 | review | 1 of 3 judge samples were valid (at least 2 are needed): sample 1: ev… | 1 | 0 | gemini/gemini-3.5-flash-lite | 2 sample(s) failed |
| AB-3 | value | 4 | 3 | 1 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |

**FA-3** - Every statement's prose period correctly matches its cited evidence or has no conflicting period.

**AD-1** - The document consists primarily of extracted factual quotes from SEC 10-K filings and automated thematic classifications without substantive comparative synthesis or non-obvious analytical commentary connecting the facts.

**AD-4** - All passages explicitly state the assumption that a theme is raised by a keyword match in a stored passage, and the conclusion that the theme is a shared risk or opportunity follows logically from the fact that every cited passage raises it. No gaps or unsupported speculation are present.

**CS-1** - The report follows a generally recognizable thematic order (Executive Summary, Scope, Overview, Financials, Developments, Risks, Competitive Position), providing a sensible layout for a sector report. However, it suffers from some loose ends and abrupt transitions, such as a Financial Analysis sect…
- “Financial Analysis Memory holds the companies' filings as text, not as structured figures, so no financial measure is compared across compa…” - The Financial Analysis section immediately stops and states that no financial figures can be compared, leaving a notice…

**CS-2** - The report presents information about various technology companies, their risks, and opportunities based on retrieved source passages. A thorough check reveals no direct self-contradictions regarding metrics, periods, or opposite trends for the same entities.

**CS-3** - The executive summary accurately captures the main cross-cutting risks and opportunities detailed in the body of the report (such as cloud services, regulation, supply chain, macroeconomic conditions, and competition). It reflects the body's themes and confidence intervals well, with only minor str…
- “Artificial intelligence as a demand driver and a cost is a shared opportunity: stored passages for Amazon Com Inc, Meta Platforms, Inc., Mi…” - The executive summary lists AI as a theme, but it is not presented as a discrete section heading in the body, although …

**AB-3** - The plan is adequate and well-structured. It correctly uses vector_db_search to recall specific company data from memory, as requested by the query ('Based on the companies you've already researched'). It then uses web_search and news_sentiment to update this with current sector trends, which is es…
- “s1: Recall what memory holds about Palantir Technologies Inc.: its business, results, risks and outlook, with the original sources / tools:…” - The plan correctly identifies the need to retrieve previously researched data for the specific companies mentioned in t…
- “s9: Supplement the stored findings with current developments across the sector / tools: web_search, news_sentiment / sections: key_developm…” - The plan includes a step to supplement stored findings with current sector developments, which is necessary to identify…
- “report: Compose the sector or thematic report report from the gathered evidence, with every required section present or disclosed as a gap …” - The final step is designed to synthesize the gathered evidence into a thematic report, directly addressing the query's …

## Benchmark (gold summary)

Company: MSFT; gold summary: **AUTHORED**.

| Metric | Name | Result | Detail |
|---|---|---|---|
| BM-1 | Gold fact coverage | 0 ratio | facts=5 covered=0 missing=revenue-fy,operating-income-fy,net-income-fy,gross-profit-fy,eps-diluted-fy |
| BM-2 | Numeric agreement with gold | NOT AVAILABLE: the report states none of the gold facts: nothing to compare |  |
| BM-3 | Required-theme overlap | 0.75 ratio | themes=4 covered=3 missing=openai-partnership |
| BM-4 | Gold risk-factor coverage | 0.375 ratio | headings=8 covered=3 risk_statements=48 method=lexical |
| BM-5 | Pairwise preference vs gold | 1 rubric_1_5 | samples=1,1,1,1 models=gemini/gemini-3.5-flash-lite |

## Attribution

83 verified claims; 71 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| vector_db_search | 66 | 66 | 93% | 78 | 94% |
| web_search | 5 | 5 | 7% | 5 | 6% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| narrative_thread | 4 | 0 | 0 |

## Score

Challenge 7 (Sector + Memory): PROVISIONAL (metrics missing). Matrix points 74.2222 of 110; research quality 0.703 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 20.7085 | 25 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 22.9167 | 25 | CO-1, CO-2, CS-4 | CO-3, CO-4 |
| insight | 12.3958 | 35 | AD-1, AD-2, AD-3, AD-4, CS-1, CS-3 | - |
| architecture | 18.2012 | 25 | AB-1, AB-3, AB-4, AB-5 | AB-2 |
