# Palantir Technologies Inc.: Contradiction investigation

_Contradiction investigation · report rep_aa3cb10c v2_

> This document is automated research output compiled from the cited sources. It is not investment advice, a recommendation to buy, sell or hold any security, or a prediction of any price. Statements tagged INTERPRETATION are analysis under the stated assumptions, not facts.

**Statement tags.** FACT: reported by a cited source. CALCULATION: computed by the calculation engine from cited inputs. INTERPRETATION: analysis under stated premises, not a fact. UNCERTAINTY: a stated gap or doubt. Markers such as [E12] point to the Sources section; [C3] to a calculation record.

## Executive Summary

The filings show growth: 3 of 3 measures grew in the latest fiscal year. [E69][E77][E75][E83][E73][E81][C7][C3][C5] _(INTERPRETATION)_

The claim that the news says the company is struggling is only partly supported by the tone of the retrieved coverage (1 of 9 scored articles negative). [E93][E94][E95][E96][E97][E98][E99][E100][E101] _(INTERPRETATION, confidence 0.05)_

The news claims of struggle are mostly about price, valuation, sentiment or legal matters (1 of 1), which the filings neither support nor refute. The two views describe different things. [E112] _(INTERPRETATION, confidence 0.35)_

Palantir Technologies Inc. describes itself: PLTR market capitalisation 455,036,034,297 USD [E58] _(FACT, confidence 0.40)_ PLTR revenue for FY2025 was $4.48 billion. [E69] _(FACT)_

PLTR revenue growth in FY2025 against the prior year was +56.2%. [E69][E77][C7] _(CALCULATION)_ PLTR gross profit for FY2025 was $3.69 billion. [E71] _(FACT)_ PLTR gross profit growth in FY2025 against the prior year was +60.3%. [E71][E79][C1] _(CALCULATION)_ PLTR operating income for FY2025 was $1.41 billion. [E73] _(FACT)_

## Scope & Assumptions

**Question asked:** Research Palantir Technologies. Note: Recent news reports suggest the company is struggling, but their financial statements show strong growth. Investigate and explain the apparent contradiction.

**Companies researched:** Palantir Technologies Inc. (PLTR).
**Report shape:** Contradiction investigation, at most 10 page(s).

**Data currency.** Evidence was retrieved 2026-10-21; the most recent as-of date among the sources is 2026-10-21. Each statement about a current state (market value, headcount, officers) carries the as-of date of its source.
This run used live providers within the free-tier budget.

**Assumptions made to answer the question.**

- time_window: the most recent completed fiscal period, with every figure stamped with its as-of date. A request with no window most plausibly wants current standing; the as-of stamp lets the reader see what 'current' meant. Not assumed: the last 12 months; year to date; a multi-year trend.
- audience: a general investment analyst. No stakeholder was given, so the report is pitched at a generalist and says so. Not assumed: portfolio manager; risk officer; client relationship manager.

## Financial Analysis

**Premise 1 - the financial statements show strong growth**

| Measure | Fiscal year | Year-over-year growth | Calculation |
| --- | --- | --- | --- |
| Revenue | FY2025 | +56.2% | C7 |
| NetIncome | FY2025 | +251.6% | C3 |
| OperatingIncome | FY2025 | +355.5% | C5 |

_Source: [E69][E77][E75][E83][E73][E81][C7][C3][C5]_
_Each rate was computed by the calculation engine from two filed annual figures._

Premise 1 holds on the filings: all 3 tested measures grew in their latest year. [E69][E77][E75][E83][E73][E81][C7][C3][C5] _(INTERPRETATION)_ _Assumptions: growth is year over year on annual figures; only the measures listed were tested._

**Palantir Technologies Inc.: headline annual figures (USD)**

| Metric | FY2025 | FY2024 | FY2023 |
| --- | --- | --- | --- |
| Revenue | $4.48 billion | $2.87 billion | $2.23 billion |
| Revenue growth, year over year | +56.2% | +28.8% | n/a |
| Gross profit | $3.69 billion | $2.30 billion | $1.79 billion |
| Gross profit growth, year over year | +60.3% | +28.2% | n/a |
| Operating income | $1.41 billion | $310.40 million | $119.97 million |
| Operating income growth, year over year | +355.5% | +158.7% | n/a |
| Net income | $1.63 billion | $462.19 million | $209.83 million |
| Net income growth, year over year | +251.6% | +120.3% | n/a |

_Source: [E69][E77][E85][E71][E79][E87][E73][E81][E89][E75][E83][E91][C7][C8][C1][C2][C5][C6][C3][C4]_
_Fiscal years as labelled by Palantir Technologies Inc.'s filings; 'n/a' means the retrieved data holds no value for that year. Growth rows are calculation-engine records._

PLTR: GrossProfit growth accelerated from +28.2% (FY2024) to +60.3% (FY2025). Comparing the two rates is an interpretation of two calculations, not a forecast, and states no figure the calculation engine did not compute. [E79][E87][E71][C2][C1] _(INTERPRETATION)_

PLTR: NetIncome growth accelerated from +120.3% (FY2024) to +251.6% (FY2025). Comparing the two rates is an interpretation of two calculations, not a forecast, and states no figure the calculation engine did not compute. [E83][E91][E75][C4][C3] _(INTERPRETATION)_

PLTR: OperatingIncome growth accelerated from +158.7% (FY2024) to +355.5% (FY2025). Comparing the two rates is an interpretation of two calculations, not a forecast, and states no figure the calculation engine did not compute. [E81][E89][E73][C6][C5] _(INTERPRETATION)_

PLTR: Revenue growth accelerated from +28.8% (FY2024) to +56.2% (FY2025). Comparing the two rates is an interpretation of two calculations, not a forecast, and states no figure the calculation engine did not compute. [E77][E85][E69][C8][C7] _(INTERPRETATION)_

## Key Developments

**Premise 2 - news says the company is struggling: claims ledger**

| Claim | Dimension | What the source says | Source, date, tier | Test | Verdict |
| --- | --- | --- | --- | --- | --- |
| CL-1 | valuation | If PLTR is up substantially over the past year, are there valuation-related red flags with Palantir? | finance.yahoo.com, 2026-02-04, tier 4 | not testable from filings | a market view: the filings neither support nor refute it; the claim is unverified press |

_Source: [E112]_
_Press claims are quoted, never restated as fact. Tier 5 is an unvetted page._

Of 1 struggle claims found in the news, 1 concern price, valuation, sentiment or legal matters (not testable from filings) and 0 concern operating results (0 supported by the filings). [E112] _(INTERPRETATION, confidence 0.35)_ _Assumptions: a claim is a sentence containing a configured cue; the cues are listed in config/drafter.yaml._

Premise 2 is only partly supported by the tone of the retrieved coverage: of 9 scored articles, 6 were positive, 2 neutral and 1 negative. [E93][E94][E95][E96][E97][E98][E99][E100][E101] _(INTERPRETATION, confidence 0.05)_ _Assumptions: a score is a model's reading of the article, not a measured fact._

2026-07-08 (web_page, tier 4): Palantir: profits, procurement and power | FT Film - Financial Times. Palantir is one of the world's most controversial technology companies. Its extraordinary growth was steered by a revolving door of executives moving between Palantir and the corridors of power in Washington and Westminster. [E116] _(FACT, confidence 0.35)_

2026-06-29 (web_page, tier 4): Palantir Stock (PLTR) Rises on Nvidia Government AI Partnership - Barron's. ## Image 1: Barron's. This copy is for your personal, non-commercial use only. # Palantir Teams Up With Nvidia for Government AI. # Palantir Stock Nears Fresh Low. Choose Barron's as a preferred source of financial news. [E113] _(FACT, confidence 0.35)_

2026-06-25 (web_page, tier 4): Palantir Stock Nears Fresh Low Amid Freefall - Barron's. ## Image 1: Barron's. Choose Barron's as a preferred source of financial news. The stock sank Thursday for a seventh straight trading session, putting it on track to close at a 12-month low. [E114] _(FACT, confidence 0.35)_

2026-04-22 (web_page, tier 5): Palantir’s Controversial Manifesto Raises Concerns Over UK Contracts - Startup Ecosystem Canada. ## Palantir’s Controversial Manifesto Raises Concerns Over UK Contracts. [E119] _(FACT, confidence 0.05)_

2026-03-22 (web_page, tier 5): The Pentagon Just Dropped a Bombshell for Palantir Stock Investors - The Motley Fool. # The Pentagon Just Dropped a Bombshell for Palantir Stock Investors. **Palantir Technologies** (PLTR +5.51%) has been one of the most controversial stocks of the past few years. [E111] _(FACT, confidence 0.05)_

2026-02-17 (web_page, tier 5): Palantir — Colorado’s largest public company — is leaving Denver for Miami - The Denver Post. # Palantir — Colorado’s largest public company — is leaving Denver for Miami. [E110] _(FACT, confidence 0.05)_

2026-02-04 (web_page, tier 4): Will Palantir (PLTR) Stock Hit $200 in 2026? - Yahoo Finance. # Will Palantir (PLTR) Stock Hit $200 in 2026? * Palantir (PLTR) reported Q4 revenue of $4.475B up 56% year over year. * Palantir guides 2026 revenue growth to 61%. The stock has spent the past half-year in an aimless range-bound pattern, much to the chagrin of some Palantir investors. [E112] _(FACT, confidence 0.35)_

2026-02-02 (web_page, tier 4): Palantir Achieves Another Revenue Record With $1.41 Billion Quarter - The Wall Street Journal. # Palantir Achieves Another Revenue Record With $1.41 Billion Quarter. ## The company, which has been criticized over its role in Trump administration’s immigration crackdown, posts net profit of $609 million. [E117] _(FACT, confidence 0.35)_

2025-11-01 (web_page, tier 4): Prediction: 1 Value Stock That Will Be Worth More Than Palantir by the End of 2026 - Yahoo Finance. # Prediction: 1 Value Stock That Will Be Worth More Than Palantir by the End of 2026 One beaten-down value stock in particular looks well positioned to outperform and surpass Palantir in value as soon as next year. ## The value stock that could outpace … [E118] _(FACT, confidence 0.35)_

## Competitive Position

**Peer comparison, as reported**

| Company | Metric | Period | Value | Scope |
| --- | --- | --- | --- | --- |
| CRM | Gross margin | FY2025 | 77.2% | company |
| DDOG | Gross margin | FY2025 | 80.0% | company |
| NOW | Gross margin | FY2025 | 77.5% | company |
| NVDA | Gross margin | FY2025 | 75.0% | company |
| Palantir Technologies Inc. | Gross margin | FY2025 | 82.4% | company |
| SNOW | Gross margin | FY2025 | 66.5% | company |
| TEAM | Gross margin | FY2025 | 82.8% | company |
| ZS | Gross margin | FY2025 | 76.9% | company |
| CRM | Net income | FY2025 | $6.20 billion | company |
| NOW | Net income | FY2025 | $1.75 billion | company |
| SNOW | Net income | FY2025 | -$1.29 billion | company |
| TEAM | Net income | FY2025 | -$256.70 million | company |
| CRM | Net margin | FY2025 | 16.4% | company |
| DDOG | Net margin | FY2025 | 3.1% | company |
| NOW | Net margin | FY2025 | 13.2% | company |
| NVDA | Net margin | FY2025 | 55.8% | company |
| Palantir Technologies Inc. | Net margin | FY2025 | 36.3% | company |
| SNOW | Net margin | FY2025 | -35.6% | company |
| TEAM | Net margin | FY2025 | -4.9% | company |
| ZS | Net margin | FY2025 | -1.6% | company |
| CRM | Operating margin | FY2025 | 19.0% | company |
| DDOG | Operating margin | FY2025 | -1.3% | company |
| NOW | Operating margin | FY2025 | 13.7% | company |
| NVDA | Operating margin | FY2025 | 62.4% | company |
| Palantir Technologies Inc. | Operating margin | FY2025 | 31.6% | company |
| SNOW | Operating margin | FY2025 | -40.2% | company |
| TEAM | Operating margin | FY2025 | -2.5% | company |
| ZS | Operating margin | FY2025 | -4.8% | company |
| CRM | Revenue | FY2025 | $37.90 billion | company |
| NOW | Revenue | FY2025 | $13.28 billion | company |
| SNOW | Revenue | FY2025 | $3.63 billion | company |
| TEAM | Revenue | FY2025 | $5.22 billion | company |

_Source: [E187][E151][E149][E148][E147][E186][E150][E152][E185][E183][E182][E184][E191][E163][E161][E160][E159][E190][E162][E164][E189][E157][E155][E154][E153][E188][E156][E158][E181][E179][E178][E180]_
_Values are each company's reported figure; no peer value is averaged or imputed._

## Cross-Source Findings

**Conflict log: the news claim against the filings**

| Claim | Cause class | Resolution rule | Disclosure |
| --- | --- | --- | --- |
| CL-1 | valuation vs operations | different objects (market view vs reported results): both stand, neither overrides | a market view: the filings neither support nor refute it; the claim is unverified press |

_Source: [E112]_
_Nothing was averaged or discarded; each row says what each side describes._

Open: whether the market view is right cannot be settled from filings. Price, valuation and sentiment claims stay unresolved and are not predictions. [E55] _(UNCERTAINTY)_

Open: the press claims above rest on tier 5 pages, not corroborated by a primary source. [E55] _(UNCERTAINTY)_

Palantir Technologies Inc.: news sentiment is positive (over 9 items), while revenue rose 56.2% (Revenue FY2025 vs FY2024): the two point the same way; an interpretation of two signals, not a forecast. [E100][E101][E93][E94][E95][E96][E97][E98][E99][E69][E77][C7] _(INTERPRETATION, confidence 0.05)_

PLTR: Revenue rose 56.2% in FY2025 against FY2024, yet a 10-K source raises regulation as a risk: "We were founded in 2003 and started building software for the intelligence community in the United States to assist in counterterrorism investigations and operations." Both are reported; the records do not say whether the risk explains or offsets the growth, so this is an interpretation. [E69][E77][E68][C7] _(INTERPRETATION)_

**Independent corroboration of headline figures**

| Company | Metric | Period | Independent origins | Outcome |
| --- | --- | --- | --- | --- |
| CRM | Net income | FY2025 | 1 | single source |
| CRM | Revenue | FY2025 | 1 | single source |
| NOW | Net income | FY2025 | 1 | single source |
| NOW | Revenue | FY2025 | 1 | single source |
| Palantir Technologies Inc. | Gross profit | FY2025 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Gross profit | FY2023 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Gross profit | FY2024 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Net income | FY2023 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Net income | FY2025 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Net income | FY2024 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Operating income | FY2025 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Operating income | FY2023 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Operating income | FY2024 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Revenue | FY2024 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Revenue | FY2025 | 2 | agreed within tolerance |
| Palantir Technologies Inc. | Revenue | FY2023 | 2 | agreed within tolerance |
| SNOW | Net income | FY2025 | 1 | single source |
| SNOW | Revenue | FY2025 | 1 | single source |
| TEAM | Net income | FY2025 | 1 | single source |
| TEAM | Revenue | FY2025 | 1 | single source |

_Source: [E185][E181][E183][E179][E71][E72][E87][E88][E79][E80][E91][E92][E75][E76][E83][E84][E73][E74][E89][E90][E81][E82][E77][E78][E69][E70][E85][E86][E182][E178][E184][E180]_
_Two sources that copy one upstream dataset count as one origin._

## Quantitative Analysis

**Calculation records**

| Record | Calculation | Company | Period | Result |
| --- | --- | --- | --- | --- |
| C15 | margin | CRM | FY2025 | 16.4% |
| C16 | margin | NOW | FY2025 | 13.2% |
| C1 | growth yoy | Palantir Technologies Inc. | FY2025 | 60.3% |
| C10 | margin | Palantir Technologies Inc. | FY2024 | 80.2% |
| C11 | margin | Palantir Technologies Inc. | FY2023 | 80.6% |
| C12 | margin | Palantir Technologies Inc. | FY2025 | 31.6% |
| C13 | margin | Palantir Technologies Inc. | FY2024 | 10.8% |
| C14 | margin | Palantir Technologies Inc. | FY2023 | 5.4% |
| C17 | margin | Palantir Technologies Inc. | FY2025 | 36.3% |
| C18 | margin | Palantir Technologies Inc. | FY2024 | 16.1% |
| C19 | margin | Palantir Technologies Inc. | FY2023 | 9.4% |
| C2 | growth yoy | Palantir Technologies Inc. | FY2024 | 28.2% |
| C3 | growth yoy | Palantir Technologies Inc. | FY2025 | 251.6% |
| C4 | growth yoy | Palantir Technologies Inc. | FY2024 | 120.3% |
| C5 | growth yoy | Palantir Technologies Inc. | FY2025 | 355.5% |
| C6 | growth yoy | Palantir Technologies Inc. | FY2024 | 158.7% |
| C7 | growth yoy | Palantir Technologies Inc. | FY2025 | 56.2% |
| C8 | growth yoy | Palantir Technologies Inc. | FY2024 | 28.8% |
| C9 | margin | Palantir Technologies Inc. | FY2025 | 82.4% |
| C20 | margin | SNOW | FY2025 | -35.6% |
| C21 | margin | TEAM | FY2025 | -4.9% |

_Source: [C15][C16][C1][C10][C11][C12][C13][C14][C17][C18][C19][C2][C3][C4][C5][C6][C7][C8][C9][C20][C21]_
_Every result was computed by the calculation engine from the cited inputs._

## Research Methodology

The plan (version 1, produced by default) was revised 0 time(s).

**Tools used.**

| Tool | Calls | Outcomes | Evidence records | Cited in this report |
|---|---|---|---|---|
| financial_data_api | 4 | ok 4 | 26 | 24 |
| news_sentiment | 2 | ok 2 | 9 | 9 |
| peer_comparison | 3 | error 1, partial 2 | 32 | 32 |
| sec_filing_search | 2 | error 1, ok 1 | 1 | 1 |
| vector_db_search | 5 | ok 5 | 7 | 2 |
| web_search | 2 | ok 2 | 10 | 9 |

**Fallbacks.**

No call was served by a fallback source.

**Failures.** 3 failure(s) were recorded; 0 were recovered by a retry, an alternative source or memory, and the rest are disclosed in Data Limitations.

**Memory.** Long-term memory was consulted before any external call: 17 record(s) returned, 7 replaced an external call, 0 used in this report.

**Synthesis.** 1 conflict(s) detected and 1 resolved by rule (never averaged); 20 figure(s) checked for independent corroboration; 21 new calculation(s) by the calculation engine; 6 narrative thread(s); 5 insight(s).

**Budget.** 15 of 35 logical calls, 16 of 70 attempts, 113429 of 120000 model tokens.

How claims were checked is in Confidence & Verification Notes; what could not be found is in Data Limitations.

## Data Limitations

**Recorded degradations.**

- **Data Limitations** - the planner used its template plan: no valid model plan after 2 repair passes; last problems: - [schema] All 4 model candidates for task 'reason' failed. First failure: Provider output violates PlanDraft: 1 validation error(s). Tried: asking the model for a plan, then repairing it. Impact: the plan is generic, not tailored to the wording of the request Suggested action: Re-run later or with a larger budget for a tailored plan.
- **Cross-Source Findings** - synthesis was incomplete Tried: thesis summary for th_2f524e425e failed (LLMRateLimitError); thesis summary for th_40909b0b8a failed (LLMRateLimitError); thesis summary for th_59455c45e7 failed (LLMRateLimitError); thesis summary for th_59924d8d95 failed (LLMRateLimitError); 1 stance proposal(s) for PLTR/overall were refused (not in the text). Impact: some disagreements, trends or cross-source observations may be missing Suggested action: Treat the absence of a listed conflict, insight or thread as not checked for the items named above.
- **Confidence & Verification Notes** - 2 statement(s) failed verification and were removed Tried: every claim was checked against the evidence, calculations and citations. Impact: the report omits what could not be supported; the appendix says which Suggested action: Treat every statement in this run as unverified.

**Omitted for length** (lowest-priority blocks, to meet the page target):

- financial_analysis: chart (priority 5) - Palantir Technologies Inc.: annual figures, USD billions
- cross_source_findings: paragraph (priority 4) - PLTR GrossProfit rose 28.2% in FY2024 against FY2023.
- cross_source_findings: paragraph (priority 4) - PLTR Revenue changed +56.2% (Revenue FY2025 vs FY2024).
- cross_source_findings: paragraph (priority 4) - PLTR Revenue rose 28.8% in FY2024 against FY2023.
- cross_source_findings: paragraph (priority 4) - PLTR OperatingIncome rose 158.7% in FY2024 against FY2023.
- cross_source_findings: paragraph (priority 4) - PLTR NetIncome rose 120.3% in FY2024 against FY2023.
- financial_analysis: paragraph (priority 4) - PLTR Revenue rose 56.2% in FY2025 against FY2024.

**Stated uncertainties.**

- Open: whether the market view is right cannot be settled from filings. Price, valuation and sentiment claims stay unresolved and are not predictions. [E55]
- Open: the press claims above rest on tier 5 pages, not corroborated by a primary source. [E55]

## Sources

| Marker | Type | Title | Published | URL / accession | Retrieved | Tier |
| --- | --- | --- | --- | --- | --- | --- |
| [E55] | company_profile | PLTR company_profile via vector_db_search, as of 2026-10-21 | n/a | https://data.sec.gov/submissions/CIK0001321655.json | 2026-10-21 | 1 |
| [E58] | company_profile | PLTR company_profile via vector_db_search, as of 2026-10-21 | n/a | https://financialmodelingprep.com/stable/market-capitalization?symbol=PLTR | 2026-10-21 | 2 |
| [E68] | 10-K | PLTR 10-K via sec_filing_search, as of 2025-12-31 | 2026-02-17 | https://www.sec.gov/Archives/edgar/data/1321655/000132165526000011/pltr-20251231.htm (0001321655-26-000011) | 2026-10-21 | 1 |
| [E69], [E71], [E73] | xbrl_companyfacts | PLTR xbrl_companyfacts via financial_data_api, as of 2025-12-31 | 2026-02-17 | https://data.sec.gov/api/xbrl/companyfacts/CIK0001321655.json (0001321655-26-000011) | 2026-10-21 | 1 |
| [E70], [E72], [E74], [E76] | financial_statement | PLTR financial_statement via financial_data_api, as of 2025-12-31 | n/a | https://financialmodelingprep.com/stable/income-statement?symbol=PLTR&period=annual&limit=3 | 2026-10-21 | 2 |
| [E75] | xbrl_companyfacts | PLTR xbrl_companyfacts via financial_data_api, as of 2025-12-31 | 2026-04-24 | https://data.sec.gov/api/xbrl/companyfacts/CIK0001321655.json (0001321655-26-000019) | 2026-10-21 | 1 |
| [E77], [E79], [E81] | xbrl_companyfacts | PLTR xbrl_companyfacts via financial_data_api, as of 2024-12-31 | 2026-02-17 | https://data.sec.gov/api/xbrl/companyfacts/CIK0001321655.json (0001321655-26-000011) | 2026-10-21 | 1 |
| [E78], [E80], [E82], [E84] | financial_statement | PLTR financial_statement via financial_data_api, as of 2024-12-31 | n/a | https://financialmodelingprep.com/stable/income-statement?symbol=PLTR&period=annual&limit=3 | 2026-10-21 | 2 |
| [E83] | xbrl_companyfacts | PLTR xbrl_companyfacts via financial_data_api, as of 2024-12-31 | 2026-04-24 | https://data.sec.gov/api/xbrl/companyfacts/CIK0001321655.json (0001321655-26-000019) | 2026-10-21 | 1 |
| [E85], [E87], [E89] | xbrl_companyfacts | PLTR xbrl_companyfacts via financial_data_api, as of 2023-12-31 | 2026-02-17 | https://data.sec.gov/api/xbrl/companyfacts/CIK0001321655.json (0001321655-26-000011) | 2026-10-21 | 1 |
| [E86], [E88], [E90], [E92] | financial_statement | PLTR financial_statement via financial_data_api, as of 2023-12-31 | n/a | https://financialmodelingprep.com/stable/income-statement?symbol=PLTR&period=annual&limit=3 | 2026-10-21 | 2 |
| [E91] | xbrl_companyfacts | PLTR xbrl_companyfacts via financial_data_api, as of 2023-12-31 | 2026-04-24 | https://data.sec.gov/api/xbrl/companyfacts/CIK0001321655.json (0001321655-26-000019) | 2026-10-21 | 1 |
| [E93] | news_article | PLTR news_article via news_sentiment, as of 2026-10-19 | n/a | https://tradingview.com/news/stocktwits:a91254cbd094b:0-pltr-stock-gains-after-palantir-expands-federal-push-with-knox-systems-partnership | 2026-10-21 | 5 |
| [E94] | news_article | PLTR news_article via news_sentiment, as of 2026-10-19 | n/a | https://tradingkey.com/news/market-movers/262223954-market-movers-pltr-20261019 | 2026-10-21 | 5 |
| [E95] | news_article | PLTR news_article via news_sentiment, as of 2026-10-16 | n/a | https://quiverquant.com/news/Palantir+slips+as+tech+weakness+and+insider-sale+filings+weigh+on+sentiment | 2026-10-21 | 5 |
| [E96] | news_article | PLTR news_article via news_sentiment, as of 2026-09-23 | n/a | https://tradingkey.com/news/market-movers/262182908-market-movers-pltr-20260923 | 2026-10-21 | 5 |
| [E97] | news_article | PLTR news_article via news_sentiment, as of 2026-10-21 | n/a | https://finance.yahoo.com/markets/stocks/articles/palantir-technologies-pltr-signs-knox-032018411.html | 2026-10-21 | 4 |
| [E98] | news_article | PLTR news_article via news_sentiment, as of 2026-10-13 | n/a | https://simplywall.st/stocks/us/software/nasdaq-pltr/palantir-technologies/news/is-palantir-technologies-pltr-fully-valued-after-its-soverei | 2026-10-21 | 5 |
| [E99] | news_article | PLTR news_article via news_sentiment, as of 2026-10-20 | n/a | https://stocktitan.net/sec-filings/PLTR/form-4-palantir-technologies-inc-insider-trading-activity-87db6b89a60f.html | 2026-10-21 | 5 |
| [E100] | news_article | PLTR news_article via news_sentiment, as of 2026-10-14 | n/a | https://stocktitan.net/sec-filings/PLTR/form-4-palantir-technologies-inc-insider-trading-activity-0a6ea37c1408.html | 2026-10-21 | 5 |
| [E101] | news_article | PLTR news_article via news_sentiment, as of 2026-10-08 | n/a | https://stockstory.org/us/stocks/nasdaq/pltr/news/why-up-down/palantir-technologies-doximity-snowflake-and-teradata-shares-skyrocket-what-you-need-to-know | 2026-10-21 | 5 |
| [E110] | web_page | PLTR web_page via web_search, as of 2026-02-17 | n/a | https://denverpost.com/2026/02/17/palantir-moving-headquarters-miami | 2026-10-21 | 5 |
| [E111] | web_page | PLTR web_page via web_search, as of 2026-03-22 | n/a | https://fool.com/investing/2026/03/22/the-pentagon-just-dropped-a-bombshell-for-palantir | 2026-10-21 | 5 |
| [E112] | web_page | PLTR web_page via web_search, as of 2026-02-04 | n/a | https://finance.yahoo.com/news/palantir-pltr-stock-hit-200-134802575.html | 2026-10-21 | 4 |
| [E113] | web_page | PLTR web_page via web_search, as of 2026-06-29 | n/a | https://barrons.com/articles/palantir-stock-nvidia-partnership-b2091c5f | 2026-10-21 | 4 |
| [E114] | web_page | PLTR web_page via web_search, as of 2026-06-25 | n/a | https://barrons.com/articles/palantir-stock-nears-new-low-7ba7feab | 2026-10-21 | 4 |
| [E116] | web_page | PLTR web_page via web_search, as of 2026-07-08 | n/a | https://ft.com/video/dcd7cdd5-5163-49cc-af3a-03773efbfc59 | 2026-10-21 | 4 |
| [E117] | web_page | PLTR web_page via web_search, as of 2026-02-02 | n/a | https://wsj.com/business/earnings/ppalantir-earnings-q4-2025-pltr-stock-791cbd24?gaa_at=eafs&gaa_n=AWEtsqfuT-Sne3KCu-FEHIlS_i1Esdh-vJTepY513SiJofmIFAEjMzAFQNNW&gaa_sig=5H6buvtz566tJrSUOInYS3LHUODFSNnBdxENEAqWJG3CHDLTc1cPqfMIASZ5-GFT_lm7gTjtCf4jsPcCkbb-4Q%3D%3D&gaa_ts=69811865 | 2026-10-21 | 4 |
| [E118] | web_page | PLTR web_page via web_search, as of 2025-11-01 | n/a | https://finance.yahoo.com/news/prediction-1-value-stock-worth-171000445.html | 2026-10-21 | 4 |
| [E119] | web_page | PLTR web_page via web_search, as of 2026-04-22 | n/a | https://startupecosystem.ca/news/palantirs-controversial-manifesto-raises-concerns-over-uk-contracts | 2026-10-21 | 5 |
| [E147], [E153], [E159] | financial_statement | PLTR financial_statement via peer_comparison, as of 2025-12-31 | n/a | https://financialmodelingprep.com/stable/ratios?symbol=PLTR&period=annual&limit=2 | 2026-10-21 | 2 |
| [E148], [E154], [E160] | financial_statement | NVDA financial_statement via peer_comparison, as of 2025-01-26 | n/a | https://financialmodelingprep.com/stable/ratios?symbol=NVDA&period=annual&limit=2 | 2026-10-21 | 2 |
| [E149], [E155], [E161] | xbrl_companyfacts | NOW xbrl_companyfacts via peer_comparison, as of 2025-12-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001373715.json | 2026-10-21 | 1 |
| [E150], [E156], [E162] | xbrl_companyfacts | TEAM xbrl_companyfacts via peer_comparison, as of 2025-06-30 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001650372.json | 2026-10-21 | 1 |
| [E151], [E157], [E163] | xbrl_companyfacts | DDOG xbrl_companyfacts via peer_comparison, as of 2025-12-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001561550.json | 2026-10-21 | 1 |
| [E152], [E158], [E164] | xbrl_companyfacts | ZS xbrl_companyfacts via peer_comparison, as of 2025-07-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001713683.json | 2026-10-21 | 1 |
| [E178] | xbrl_companyfacts | SNOW xbrl_companyfacts via peer_comparison, as of 2025-01-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001640147.json (0001640147-26-000008) | 2026-10-21 | 1 |
| [E179] | xbrl_companyfacts | NOW xbrl_companyfacts via peer_comparison, as of 2025-12-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001373715.json (0001373715-26-000007) | 2026-10-21 | 1 |
| [E180] | xbrl_companyfacts | TEAM xbrl_companyfacts via peer_comparison, as of 2025-06-30 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001650372.json (0001650372-26-000036) | 2026-10-21 | 1 |
| [E181] | xbrl_companyfacts | CRM xbrl_companyfacts via peer_comparison, as of 2025-01-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001108524.json (0001108524-26-000060) | 2026-10-21 | 1 |
| [E182] | xbrl_companyfacts | SNOW xbrl_companyfacts via peer_comparison, as of 2025-01-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001640147.json (0001640147-26-000019) | 2026-10-21 | 1 |
| [E183] | xbrl_companyfacts | NOW xbrl_companyfacts via peer_comparison, as of 2025-12-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001373715.json (0001373715-26-000039) | 2026-10-21 | 1 |
| [E184] | xbrl_companyfacts | TEAM xbrl_companyfacts via peer_comparison, as of 2025-06-30 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001650372.json (0001650372-26-000044) | 2026-10-21 | 1 |
| [E185] | xbrl_companyfacts | CRM xbrl_companyfacts via peer_comparison, as of 2025-01-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001108524.json (0001108524-26-000085) | 2026-10-21 | 1 |
| [E186], [E188], [E190] | xbrl_companyfacts | SNOW xbrl_companyfacts via peer_comparison, as of 2025-01-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001640147.json | 2026-10-21 | 1 |
| [E187], [E189], [E191] | xbrl_companyfacts | CRM xbrl_companyfacts via peer_comparison, as of 2025-01-31 | n/a | https://data.sec.gov/api/xbrl/companyfacts/CIK0001108524.json | 2026-10-21 | 1 |

**Calculation records.**

- [C1] growth_yoy: `current / prior - 1` = 0.603062295256 ratio. Inputs from current: E71, prior: E79.
- [C2] growth_yoy: `current / prior - 1` = 0.281848501622 ratio. Inputs from current: E79, prior: E87.
- [C3] growth_yoy: `current / prior - 1` = 2.515941495922 ratio. Inputs from current: E75, prior: E83.
- [C4] growth_yoy: `current / prior - 1` = 1.202740378887 ratio. Inputs from current: E83, prior: E91.
- [C5] growth_yoy: `current / prior - 1` = 3.555416668009 ratio. Inputs from current: E73, prior: E81.
- [C6] growth_yoy: `current / prior - 1` = 1.587424770352 ratio. Inputs from current: E81, prior: E89.
- [C7] growth_yoy: `current / prior - 1` = 0.561833909322 ratio. Inputs from current: E69, prior: E77.
- [C8] growth_yoy: `current / prior - 1` = 0.287861368838 ratio. Inputs from current: E77, prior: E85.
- [C9] margin: `gross_profit / revenue` = 0.823665172142 ratio. Inputs from gross_profit: E71, revenue: E69.
- [C10] margin: `gross_profit / revenue` = 0.802481724875 ratio. Inputs from gross_profit: E79, revenue: E77.
- [C11] margin: `gross_profit / revenue` = 0.806245988786 ratio. Inputs from gross_profit: E87, revenue: E85.
- [C12] margin: `operating_income / revenue` = 0.315949516540 ratio. Inputs from operating_income: E73, revenue: E69.
- [C13] margin: `operating_income / revenue` = 0.108323937090 ratio. Inputs from operating_income: E81, revenue: E77.
- [C14] margin: `operating_income / revenue` = 0.053917012582 ratio. Inputs from operating_income: E89, revenue: E85.
- [C15] margin: `net_income / revenue` = 0.163530808814 ratio. Inputs from net_income: E185, revenue: E181.
- [C16] margin: `net_income / revenue` = 0.131646332279 ratio. Inputs from net_income: E183, revenue: E179.
- [C17] margin: `net_income / revenue` = 0.363099677663 ratio. Inputs from net_income: E75, revenue: E69.
- [C18] margin: `net_income / revenue` = 0.161294318946 ratio. Inputs from net_income: E83, revenue: E77.
- [C19] margin: `net_income / revenue` = 0.094302862187 ratio. Inputs from net_income: E91, revenue: E85.
- [C20] margin: `net_income / revenue` = -0.355507782382 ratio. Inputs from net_income: E182, revenue: E178.
- [C21] margin: `net_income / revenue` = -0.049220524825 ratio. Inputs from net_income: E184, revenue: E180.

## Confidence & Verification Notes

**Statements in this report:** 29 (FACT 13, CALCULATION 2, INTERPRETATION 12, UNCERTAINTY 2).
Mean stated confidence 0.57; 15 statement(s) below 0.7.

| Verdict | Claims |
| --- | --- |
| verified | 27 |
| corrected | 0 |
| removed | 2 |
| downgraded | 2 |
| unverifiable | 0 |

0 statement(s) carry no verification result.

**Not simply verified.**

- CL17 - downgraded: the figure rests on 1 independent origin (domain:fool.com); 2 are required to call it corroborated
- CL49 - downgraded: the figure rests on 1 independent origin (fmp); 2 are required to call it corroborated

**Omitted for length.** 23 checked claim(s) are not in this report because their blocks were dropped to meet the page target (listed in Data Limitations); they are not counted above.

**Removed from the draft (not in this report).**

- CL15: the sentence is an investment recommendation ('price target'); ARA-1 gives neither
- CL37: not correctable from the evidence: the claimed figure 0.47 is not within tolerance of the cited evidence (-2.1172, 92.606, 93.3465)