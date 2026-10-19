# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.
- Session: `ses_c4df21c964c4`; trace: `tr_b92fd01ecada`
- Urgency: standard; format: full_report; interactive: False
- Classified as **full_report** (llm); entities: MICROSOFT CORP

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: default; version 1; replans: 0.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | vector_db_search | done | 1 | Prior research check completed; vector database search returned no stored findi… |
| s2 | company_profile, sec_filing_search, web_search | done | 1 | Microsoft Corp (CIK: 0000789019) has been profiled successfully via company_pro… |
| s3 | financial_data_api, sec_filing_search, web_search | failed | 0 |  |
| s4 | sec_filing_search, web_search | pending | 0 |  |
| s5 | earnings_transcript, sec_filing_search, web_search | pending | 0 |  |
| s6 | news_sentiment, web_search | pending | 0 |  |
| s7 | peer_comparison, financial_data_api | pending | 0 |  |
| s8 | calculation_engine | pending | 0 |  |
| s9 | financial_data_api, fact_checker | pending | 0 |  |
| report | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| vector_db_search | s1 | partial | False | None |
| company_profile | s2 | ok | False | None |

## Coverage of required sections

| section | state |
|---|---|
| company_overview | complete |
| competitive_position | disclosed_gap |
| cross_source_findings | disclosed_gap |
| financial_analysis | disclosed_gap |
| key_developments | disclosed_gap |
| quantitative_analysis | disclosed_gap |
| risk_assessment | disclosed_gap |

## Degradations and gaps

- **data_limitations** - during s3: the token allowance is spent (30551 of 25000). steps that had not run were not attempted, so coverage is lower than planned
- **financial_analysis** - The run's budget ended the research before the financial analysis section was covered.. The financial analysis section is missing or thinner than planned.
- **key_developments** - The steps for the key developments section ended without calling a tool.. The key developments section has no content.
- **risk_assessment** - The steps for the risk assessment section ended without calling a tool.. The risk assessment section has no content.
- **competitive_position** - The steps for the competitive position section ended without calling a tool.. The competitive position section has no content.
- **cross_source_findings** - The steps for the cross source findings section ended without calling a tool.. The cross source findings section has no content.
- **quantitative_analysis** - The steps for the quantitative analysis section ended without calling a tool.. The quantitative analysis section has no content.
- **outlook_scenarios** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

Run stopped early: during s3: the token allowance is spent (30551 of 25000)

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 2 of 30; attempts: 2 of 60; tokens: 30551 of 25000; degraded: True.
- Errors: 1 recorded, 0 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 4 verified, 0 corrected, 3 downgraded, 0 unverifiable, 0 removed (of 7).
- Trace: results\_c1run1\traces\tr_b92fd01ecada.jsonl
