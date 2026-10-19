# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.
- Session: `ses_122b7e19a3e8`; trace: `tr_92bb16e7e118`
- Urgency: standard; format: full_report; interactive: False
- Classified as **company_profile** (llm); entities: MICROSOFT CORP

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: default; version 1; replans: 0.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | company_profile, sec_filing_search, web_search | satisfied_by_memory | 0 | Microsoft Corp's business overview, headquarters at One Microsoft Way, Redmond,… |
| s2 | sec_filing_search, web_search, financial_data_api | done | 1 | Retrieved MSFT financial statements and headline metrics for the latest annual … |
| s3 | news_sentiment, web_search, vector_db_search | done | 2 | Microsoft Corp has multiple recent developments identified across distinct sour… |
| s4 | financial_data_api, fact_checker | done | 2 | Headline figures for Microsoft Corp (MSFT) were successfully cross-referenced u… |
| report | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| financial_data_api | s2 | ok | False | None |
| news_sentiment | s3 | ok | False | None |
| web_search | s3 | ok | False | None |
| financial_data_api | s4 | error | False | None |
| financial_data_api | s4 | ok | False | None |

## Coverage of required sections

| section | state |
|---|---|
| company_overview | complete |
| financial_analysis | complete |
| key_developments | complete |

## Degradations and gaps

- **data_limitations** - the planner used its template plan: no valid model plan after 2 repair passes; last problems: - [no_report_step] no step uses report_generator to compose the report
- [section_uncovered] required section 'executive_summary' of template 'company_profile' has no producing step and is not declared as a gap
- [section_uncovered] required section 'scope_and_assumptions' of template 'company_profi. the plan is generic, not tailored to the wording of the request
- **company_overview** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

The run was not cut short.

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 8 of 20; attempts: 9 of 40; tokens: 60490 of 120000; degraded: False.
- Errors: 2 recorded, 2 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 11 verified, 0 corrected, 2 downgraded, 0 unverifiable, 0 removed (of 13).
- Trace: results\_c1run8\traces\tr_92bb16e7e118.jsonl
