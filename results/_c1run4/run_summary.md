# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.
- Session: `ses_b1ee2edafe01`; trace: `tr_2bfa6bfc6e9a`
- Urgency: standard; format: full_report; interactive: False
- Classified as **full_report** (llm); entities: MICROSOFT CORP

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: llm; version 3; replans: 2.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | company_profile, sec_filing_search, financial_data_api | done | 1 | iteration cap reached after 3 iterations; 2 observation(s) |
| s2 | sec_filing_search, financial_data_api, web_search | done | 2 | Microsoft's 10-K filing outlines primary risk factors including cybersecurity t… |
| s3 | sec_filing_search, vector_db_search | done | 2 | iteration cap reached after 3 iterations; 2 observation(s) |
| s4 | calculation_engine | failed | 0 |  |
| s5 | peer_comparison, financial_data_api, vector_db_search | done | 2 | Successfully gathered peer comparison data for Microsoft (MSFT) and direct peer… |
| s6 | news_sentiment, web_search, earnings_transcript | done | 1 | Retrieved recent news sentiment for MSFT, indicating an overall positive sentim… |
| s7 | web_search, news_sentiment, vector_db_search | done | 2 | Cross-verification of MSFT key developments and operational figures was perform… |
| s8 | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| sec_filing_search | s1 | ok | True | None |
| sec_filing_search | s2 | ok | False | None |
| sec_filing_search | s2 | ok | False | None |
| financial_data_api | s3 | error | False | None |
| vector_db_search | s3 | partial | False | None |
| sec_filing_search | s3 | ok | False | None |
| peer_comparison | s5 | ok | False | None |
| financial_data_api | s5 | ok | False | None |
| news_sentiment | s6 | ok | False | None |
| web_search | s7 | ok | False | None |
| news_sentiment | s7 | ok | False | None |

## Coverage of required sections

| section | state |
|---|---|
| company_overview | complete |
| competitive_position | complete |
| cross_source_findings | complete |
| financial_analysis | complete |
| key_developments | complete |
| quantitative_analysis | disclosed_gap |
| risk_assessment | complete |

## Degradations and gaps

- **data_limitations** - the revised plan left nothing runnable: sections quantitative_analysis are uncovered; retry s4 with another tool. steps that had not run were not attempted, so coverage is lower than planned
- **cross_source_findings** - synthesis was incomplete. some disagreements, trends or cross-source observations may be missing
- **quantitative_analysis** - The steps for the quantitative analysis section ended without calling a tool.. The quantitative analysis section has no content.
- **company_overview** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **outlook_scenarios** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

Run stopped early: the revised plan left nothing runnable: sections quantitative_analysis are uncovered; retry s4 with another tool

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 13 of 30; attempts: 15 of 60; tokens: 86394 of 120000; degraded: True.
- Errors: 4 recorded, 1 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 26 verified, 0 corrected, 4 downgraded, 0 unverifiable, 0 removed (of 30).
- Trace: results\_c1run4\traces\tr_2bfa6bfc6e9a.jsonl
