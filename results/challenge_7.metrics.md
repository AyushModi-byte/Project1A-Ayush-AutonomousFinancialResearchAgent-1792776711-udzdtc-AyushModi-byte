# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c7run5` (session `ses_0154c45a8a43`, template `sector_thematic`)
- Claims 55, evidence 39, tool calls 20, spans 194
- Challenge: 7
- Generated 2026-10-22T12:49:44.385607+00:00
- Metrics: 20 computed, 0 pending, 2 not available

## Metrics

| Metric | Name | Kind | Target | Result |
|---|---|---|---|---|
| FA-1 | Numerical Accuracy Rate | auto | >98% | 1 ratio (met) |
| FA-2 | Citation Accuracy | auto | 100% | 0.882353 ratio (not met) |
| FA-3 | Temporal Accuracy | auto+judge | 100% | 0.5 ratio (not met) |
| FA-4 | Entity Accuracy | auto | 100% | 0.947368 ratio (not met) |
| FA-5 | Hallucination Rate | auto | 0 | 0 count (met) |
| CO-1 | Section Coverage | auto | 100% | 1 ratio (met) |
| CO-2 | Data Source Diversity | auto | >=4 source types | 4 count (met) |
| CO-3 | Temporal Coverage | auto | >=3 years | 2 years (not met) |
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | NOT AVAILABLE: no 10-K risk-factor text was retrieved, so there is nothing to compare with |
| AD-1 | Insight Density | judge | >=3 per page | 0 per_page (not met) |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 0 count (not met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | 3 count (met) |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | 3 rubric_1_5 (no threshold) |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | 5 rubric_1_5 (no threshold) |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 0.833333 ratio (not met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.95 ratio (met) |
| AB-2 | Error Recovery Rate | auto | >=90% | NOT AVAILABLE: no tool error occurred, so recovery was not exercised |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | 3 rubric_1_5 (no threshold) |
| AB-4 | Memory Utilization | auto | >=0.3 | 14.5 ratio (met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 475.621 seconds (not met) |

## Judge

Median of the valid samples at temperature 0. An auto+judge metric keeps its automated value; the review beside it is a second opinion, not part of that value.

| Metric | Role | Median | Samples | Spread | Models | Flags |
|---|---|---|---|---|---|---|
| FA-3 | review | 5 | 3 | 0 | gemini/gemini-3.5-flash-lite | - |
| CO-4 | review | no 10-K risk-factor text was retrieved, so there is nothing to compar… | 0 | 0 | - | - |
| AD-1 | value | 0 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | input cut |
| AD-4 | review | 5 | 3 | 4 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-1 | value | 3 | 3 | 0 | gemini/gemini-3.5-flash-lite | input cut |
| CS-2 | review | 5 | 3 | 0 | gemini/gemini-3.5-flash-lite | input cut |
| CS-3 | value | 5 | 3 | 0 | gemini/gemini-3.5-flash-lite | input cut |
| CS-4 | review | 5 | 3 | 0 | gemini/gemini-3.5-flash-lite | - |
| AB-3 | value | 3 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |

**FA-3** - Every prose period mentioned in the document correctly matches its cited evidence period, or has no conflicting period in the evidence.

**AD-1** - The report consists primarily of restated facts, definitions, disclaimers, and statements of data gaps. The thematic observations (e.g., 'Supply chain... is a shared risk') are explicitly defined in the report as 'configured keyword match[es]' rather than analytical insights, and the report explici…

**AD-4** - The document consists of a list of themes and the specific companies associated with them, along with a stated assumption that these associations are based on keyword matches in stored passages. The text does not contain forward-looking scenarios, financial projections, or causal conclusions that r…

**CS-1** - The report follows a generally logical macro structure typical of automated financial research: Executive Summary, Scope, Company Overview, Financial Analysis, Key Developments, Risk Assessment, Competitive Position, Cross-Source Findings, Quantitative Analysis, Research Methodology, Data Limitatio…
- “Company description (company_profile, as of 2026-10-20): AMZN market capitalisation 2,832,805,969,000 USD _(FACT, confidence 0.40)_” - The Company Overview section immediately dives into Amazon details with no introductory context regarding why Amazon ap…
- “Memory holds the companies' filings as text, not as structured figures, so no financial measure is compared across companies here; the figu…” - The Financial Analysis section states it cannot perform financial comparison due to text-only storage, leaving this sec…

**CS-2** - A thorough examination of the report reveals no self-contradictions regarding companies, metrics, periods, or trends. The statements are internally consistent.

**CS-3** - The executive summary perfectly captures all the main thematic risk and opportunity findings from the body, including the specific companies involved in each theme, and faithfully carries over the stated limitation regarding Amazon and Alphabet holding only profile facts.

**CS-4** - The document follows a clear thematic sector report structure with appropriate headings, utilizes tables effectively for comparing cross-source findings and quantitative metrics, and presents arguments in readable prose. There are no notable formatting issues.

**AB-3** - The plan gathers company‑level data and then composes a report, which is a workable order. However, it lacks an explicit synthesis step for themes, risks, and opportunities, and no revisions are provided to address this gap. Thus the plan is adequate but not fully complete.
- “- s1: Recall what memory holds about Palantir Technologies Inc.: its business, results, risks and outlook, with the original sources / tool…” - The plan lists detailed recall steps for each company but does not explicitly include a step to synthesize cross‑cuttin…
- “- report: Compose the sector or thematic report report from the gathered evidence, with every required section present or disclosed as a ga…” - The report step is generic and may not guarantee that themes and cross‑cutting risks/opportunities are explicitly ident…

## Benchmark (gold summary)

Company: MSFT; gold summary: **AUTHORED**.

| Metric | Name | Result | Detail |
|---|---|---|---|
| BM-1 | Gold fact coverage | 0 ratio | facts=5 covered=0 missing=revenue-fy,operating-income-fy,net-income-fy,gross-profit-fy,eps-diluted-fy |
| BM-2 | Numeric agreement with gold | NOT AVAILABLE: the report states none of the gold facts: nothing to compare |  |
| BM-3 | Required-theme overlap | 0.75 ratio | themes=4 covered=3 missing=openai-partnership |
| BM-4 | Gold risk-factor coverage | 0.125 ratio | headings=8 covered=1 risk_statements=19 method=lexical |
| BM-5 | Pairwise preference vs gold | 1.5 rubric_1_5 | samples=2,1,2,1 models=gemini/gemini-3.5-flash-lite |

## Attribution

55 verified claims; 34 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| vector_db_search | 29 | 29 | 85% | 50 | 91% |
| web_search | 5 | 5 | 15% | 5 | 9% |
| news_sentiment | 5 | 0 | 0% | 0 | 0% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| conflict_resolution | 1 | 0 | 0 |
| narrative_thread | 3 | 0 | 0 |

## Score

Challenge 7 (Sector + Memory): PROVISIONAL (metrics missing). Matrix points 78.2327 of 110; research quality 0.761 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 22.2072 | 25 | FA-1, FA-2, FA-3, FA-4, FA-5, CS-2 | - |
| completeness | 21.875 | 25 | CO-1, CO-2, CO-3, CS-4 | CO-4 |
| insight | 14.5833 | 35 | AD-1, AD-2, AD-3, AD-4, CS-1, CS-3 | - |
| architecture | 19.5672 | 25 | AB-1, AB-3, AB-4, AB-5 | AB-2 |
