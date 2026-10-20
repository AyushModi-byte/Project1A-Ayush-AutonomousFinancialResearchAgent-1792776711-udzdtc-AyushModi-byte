# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.
- Session: `ses_6a1b3664e674`; trace: `tr_d612677f3491`
- Urgency: standard; format: full_report; interactive: False
- Classified as **company_profile** (llm); entities: MICROSOFT CORP

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: default; version 1; replans: 0.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | company_profile, sec_filing_search, web_search | done | 2 | Microsoft Corp (CIK 0000789019, ticker MSFT) is incorporated with its fiscal ye… |
| s2 | sec_filing_search, web_search, financial_data_api | done | 1 | Retrieved MSFT financial statements and headline metrics via financial_data_api… |
| s3 | news_sentiment, web_search, vector_db_search | done | 2 | Recent developments for Microsoft Corp (MSFT) retrieved through news sentiment … |
| s4 | financial_data_api, fact_checker | done | 2 | Headline figures for Microsoft Corp (MSFT) for FY2026 show Revenue of $331,839,… |
| report | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| company_profile | s1 | ok | True | None |
| sec_filing_search | s1 | ok | True | None |
| financial_data_api | s2 | ok | False | None |
| news_sentiment | s3 | ok | False | None |
| web_search | s3 | ok | False | None |
| financial_data_api | s4 | error | False | None |
| financial_data_api | s4 | ok | True | None |

## Coverage of required sections

| section | state |
|---|---|
| company_overview | complete |
| financial_analysis | complete |
| key_developments | complete |

## Degradations and gaps

- **data_limitations** - the planner used its template plan: no valid model plan after 2 repair passes; last problems: - [schema] All 4 model candidates for task 'reason' failed. First failure: Provider output violates PlanDraft: 1 validation error(s).. the plan is generic, not tailored to the wording of the request
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

The run was not cut short.

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 6 of 20; attempts: 6 of 40; tokens: 44737 of 120000; degraded: False.
- Errors: 1 recorded, 1 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 15 verified, 0 corrected, 4 downgraded, 0 unverifiable, 0 removed (of 19).
- Trace: results\_c1run12\traces\tr_d612677f3491.jsonl
