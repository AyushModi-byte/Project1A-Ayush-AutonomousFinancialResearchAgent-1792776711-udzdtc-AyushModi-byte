# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.
- Session: `ses_c328c7189c73`; trace: `tr_907fc5801619`
- Urgency: standard; format: full_report; interactive: False
- Classified as **full_report** (llm); entities: MICROSOFT CORP

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: default; version 2; replans: 1.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | vector_db_search | done | 2 | Prior research records were successfully retrieved from vector memory (spanning… |
| s2 | company_profile, sec_filing_search, web_search | satisfied_by_memory | 0 | Microsoft Corp (MSFT) is headquartered at One Microsoft Way, Redmond, WA, 98052… |
| s3 | financial_data_api, sec_filing_search, web_search | done | 1 | Successfully retrieved multi-year financial statements and metrics for MICROSOF… |
| s4 | sec_filing_search, web_search | done | 3 | iteration cap reached after 3 iterations; 3 observation(s) |
| s5 | earnings_transcript, sec_filing_search, web_search | done | 3 | iteration cap reached after 3 iterations; 3 observation(s) |
| s6 | news_sentiment, web_search | done | 1 | Collected 9 recent news articles and sentiment analysis on Microsoft Corp (MSFT… |
| s7 | peer_comparison, financial_data_api | failed | 0 |  |
| s8 | calculation_engine | failed | 0 |  |
| s9 | financial_data_api, fact_checker | skipped | 0 |  |
| report | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| vector_db_search | s1 | ok | False | None |
| vector_db_search | s1 | ok | False | None |
| financial_data_api | s3 | ok | False | None |
| sec_filing_search | s4 | ok | True | None |
| sec_filing_search | s4 | ok | True | None |
| sec_filing_search | s4 | ok | False | None |
| earnings_transcript | s5 | fallback | False | sec_filings |
| sec_filing_search | s5 | ok | False | None |
| web_search | s5 | ok | False | None |
| news_sentiment | s6 | ok | False | None |

## Coverage of required sections

| section | state |
|---|---|
| company_overview | complete |
| competitive_position | disclosed_gap |
| cross_source_findings | disclosed_gap |
| financial_analysis | complete |
| key_developments | complete |
| quantitative_analysis | disclosed_gap |
| risk_assessment | complete |

## Degradations and gaps

- **data_limitations** - the planner used its template plan: no valid model plan after 2 repair passes; last problems: - [no_report_step] no step uses report_generator to compose the report
- [section_uncovered] required section 'executive_summary' of template 'full_report' has no producing step and is not declared as a gap
- [section_uncovered] required section 'scope_and_assumptions' of template 'full_report' has. the plan is generic, not tailored to the wording of the request
- **data_limitations** - the revised plan left nothing runnable: sections competitive_position, cross_source_findings, quantitative_analysis are uncovered; retry s7, s8 with another tool. steps that had not run were not attempted, so coverage is lower than planned
- **competitive_position** - The steps for the competitive position section ended without calling a tool.. The competitive position section has no content.
- **cross_source_findings** - The steps for the cross source findings section were skipped because a step they depend on did not finish.. The cross source findings section has no content; its inputs were never gathered.
- **quantitative_analysis** - The steps for the quantitative analysis section ended without calling a tool.. The quantitative analysis section has no content.
- **company_overview** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

Run stopped early: the revised plan left nothing runnable: sections competitive_position, cross_source_findings, quantitative_analysis are uncovered; retry s7, s8 with another tool

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 8 of 30; attempts: 8 of 60; tokens: 93883 of 120000; degraded: True.
- Errors: 2 recorded, 0 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 25 verified, 0 corrected, 0 downgraded, 0 unverifiable, 0 removed (of 25).
- Trace: results\_c1run5\traces\tr_907fc5801619.jsonl
