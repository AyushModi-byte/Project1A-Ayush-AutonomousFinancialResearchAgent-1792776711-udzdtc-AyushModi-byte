# Evaluation of one run

> Mode of the run: **live**.

- Run: `results\_c1run9` (session `ses_ab037c1a2307`, template `company_profile`)
- Claims 20, evidence 29, tool calls 6, spans 86
- Challenge: 1
- Generated 2026-10-19T09:28:28.207362+00:00
- Metrics: 20 computed, 0 pending, 2 not available

## Metrics

| Metric | Name | Kind | Target | Result |
|---|---|---|---|---|
| FA-1 | Numerical Accuracy Rate | auto | >98% | 1 ratio (met) |
| FA-2 | Citation Accuracy | auto | 100% | 1 ratio (met) |
| FA-3 | Temporal Accuracy | auto+judge | 100% | NOT AVAILABLE: no statement or table states a period, so there is nothing to check |
| FA-4 | Entity Accuracy | auto | 100% | 1 ratio (met) |
| FA-5 | Hallucination Rate | auto | 0 | 0 count (met) |
| CO-1 | Section Coverage | auto | 100% | 1 ratio (met) |
| CO-2 | Data Source Diversity | auto | >=4 source types | 3 count (not met) |
| CO-3 | Temporal Coverage | auto | >=3 years | 1 years (not met) |
| CO-4 | Risk Factor Coverage vs 10-K | auto+judge | >=80% | 1 ratio (met) |
| AD-1 | Insight Density | judge | >=3 per page | 0 per_page (not met) |
| AD-2 | Cross-Source Synthesis | auto | >=5 per report | 0 count (not met) |
| AD-3 | Quantitative Reasoning | auto | >=10 original calculations | 0 count (not met) |
| AD-4 | Forward-Looking Analysis | auto+judge | >=2 forward-looking sections | NOT AVAILABLE: the template has no forward-looking section and the report has none |
| CS-1 | Logical Flow | judge | rubric 1-5 (source gives no threshold) | 2 rubric_1_5 (no threshold) |
| CS-2 | Internal Consistency | auto+judge | 0 contradictions | 0 count (met) |
| CS-3 | Executive Summary Quality | judge | rubric (source gives no threshold) | 2 rubric_1_5 (no threshold) |
| CS-4 | Professional Formatting | auto+judge | template + length (source gives no nume… | 1 ratio (met) |
| AB-1 | Tool Efficiency | auto | >=70% | 0.833333 ratio (met) |
| AB-2 | Error Recovery Rate | auto | >=90% | 1 ratio (met) |
| AB-3 | Planning Quality | judge | qualitative (source gives no threshold) | 5 rubric_1_5 (no threshold) |
| AB-4 | Memory Utilization | auto | >=0.3 | 0.5 ratio (met) |
| AB-5 | Latency | auto | <5 minutes for a single-company analysis | 418.359 seconds (not met) |

## Judge

Median of the valid samples at temperature 0. An auto+judge metric keeps its automated value; the review beside it is a second opinion, not part of that value.

| Metric | Role | Median | Samples | Spread | Models | Flags |
|---|---|---|---|---|---|---|
| FA-3 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CO-4 | review | 5 | 3 | 0 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| AD-1 | value | 0 | 3 | 0 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| AD-4 | review | the report has no forward-looking or scenario statement | 0 | 0 | - | - |
| CS-1 | value | 2 | 3 | 0 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-2 | review | 5 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| CS-3 | value | 2 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |
| CS-4 | review | 2 | 3 | 0 | groq/qwen/qwen3.8-27b, gemini/gemini-3.5-flash-li… | - |
| AB-3 | value | 5 | 3 | 1 | groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b, g… | - |

**FA-3** - The document consists of a list of evidence entries rather than a narrative report containing claims. Each entry includes a date (e.g., 2026-07-23) and a text snippet. In every case, the date provided in the entry header matches the date mentioned within the text snippet (e.g., 'July 23, 2026' in t…

**CO-4** - All material risks identified in the filing—competition for Office, server products, search advertising, internal product development, and R&D expenses—are explicitly referenced in the report’s risk statements. No filing risk is omitted.

**AD-1** - No non‑obvious analytical observations are present in the report; all statements are factual or descriptive.

**CS-1** - The report follows a recognizable sequence—summary, scope, overview, analysis, developments, risk, methodology, limitations, sources, and notes—but the content of several sections does not logically follow the preceding ones. The "Financial Analysis" section focuses on supply‑chain statements inste…
- “## Financial Analysis The 10-K states, on supply: "based and on-premises business solutions for financial management, enterprise resource p…” - The section titled "Financial Analysis" discusses supply‑chain constraints rather than financial metrics, creating a mi…
- “## Risk Assessment 2026-07-21 (web_page, tier 5): Microsoft and Mistral expand strategic partnership to give enterprises and regulated indu…” - Risk Assessment repeats a key development event already listed in Key Developments, indicating redundancy and weak prog…

**CS-2** - The report contains no self-contradictions. The market capitalization figure is consistent across sections, and the various partnership announcements and risk factors do not conflict with one another.

**CS-3** - The executive summary is extremely limited, containing only one fact (market capitalization) while the body covers a comprehensive profile including company overview, financial analysis, key developments, and risk assessment. It fails to capture the main findings of the report and omits all materia…
- “Microsoft Corp describes itself: MSFT market capitalisation 3,928,487,227,500 USD _(FACT, confidence 0.40)_” - The executive summary contains only a single data point (market capitalization) and omits all other major findings from…
- “This thread rests on one kind of source (regulatory_filing) and is not corroborated across source types. _(UNCERTAINTY)_” - The body explicitly states that the supply chain thread 'rests on one kind of source (regulatory_filing) and is not cor…
- “Databricks and Microsoft expand partnership to help enterprises bring business context to enterprise AI” - The body lists several significant recent developments, including the expansion of the partnership with Databricks, whi…

**CS-4** - The document has significant formatting and structural issues. Headings like 'Financial Analysis' and 'Risk Assessment' do not match their content, which consists of raw, truncated snippets rather than analyzed prose. The 'Sources' table is malformed with broken rows. The 'Executive Summary' is ina…
- “## Financial Analysis The 10-K states, on supply: "based and on-premises business solutions for financial management, enterprise resource p…” - The heading 'Financial Analysis' promises a financial review, but the section contains a single, truncated quote about …
- “## Risk Assessment 2026-07-21 (web_page, tier 5): Microsoft and Mistral expand strategic partnership to give enterprises and regulated indu…” - The heading 'Risk Assessment' implies an analysis of risks, but the section is a list of raw, truncated source snippets…
- “/, / 10-K / MSFT 10-K via sec_filing_search, as of 2026-06-30 / 2026-07-29 / https://www.sec.gov/Archives/edgar/data/789019/000119312526323…” - The 'Sources' table contains malformed rows with empty or comma-filled marker cells (e.g., '/,/' and '/,,,,/'), making …
- “## Executive Summary Microsoft Corp describes itself: MSFT market capitalisation 3,928,487,227,500 USD _(FACT, confidence 0.40)_” - The 'Executive Summary' section contains only a single, low-confidence fact about market capitalization, which is insuf…

**AB-3** - The plan fully addresses all components of the query—business overview, financial summary, key executives, and recent developments—in a logical sequence. Each step uses appropriate tools and the final compilation step ensures a standardized report format. No revisions are needed, and the plan is co…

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

20 verified claims; 14 evidence records cited.

| Tool | Evidence | Cited | Share of cited | Claims supported | Share of claims |
|---|---|---|---|---|---|
| sec_filing_search | 13 | 7 | 50% | 11 | 55% |
| web_search | 5 | 5 | 36% | 6 | 30% |
| vector_db_search | 2 | 2 | 14% | 3 | 15% |
| news_sentiment | 9 | 0 | 0% | 0 | 0% |

| Synthesis strategy | Produced | In the report | Evidence cited |
|---|---|---|---|
| narrative_thread | 1 | 1 | 3 |

## Score

Challenge 1 (Company Profile): PROVISIONAL (metrics missing). Matrix points 37.9671 of 50; research quality 0.796 (provisional).

| Dimension | Points | Of | Metrics used | Missing |
|---|---|---|---|---|
| accuracy | 20 | 20 | FA-1, FA-2, FA-4, FA-5, CS-2 | FA-3 |
| completeness | 12.25 | 15 | CO-1, CO-2, CO-3, CO-4, CS-4 | - |
| insight | 1 | 10 | AD-1, AD-2, AD-3, CS-1, CS-3 | AD-4 |
| architecture | 4.7171 | 5 | AB-1, AB-2, AB-3, AB-4, AB-5 | - |
