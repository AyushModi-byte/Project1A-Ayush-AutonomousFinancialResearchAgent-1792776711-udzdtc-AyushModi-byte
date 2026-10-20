# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.
- Session: `ses_583b3b236789`; trace: `tr_50239d4f1717`
- Urgency: standard; format: full_report; interactive: False
- Classified as **company_profile** (llm); entities: MICROSOFT CORP

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: default; version 1; replans: 0.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | company_profile, sec_filing_search, web_search | done | 1 | iteration cap reached after 3 iterations; 2 observation(s) |
| s2 | sec_filing_search, web_search, financial_data_api | done | 1 | Retrieved latest annual (FY2026 ended 2026-06-30) financial data for Microsoft … |
| s3 | news_sentiment, web_search, vector_db_search | done | 2 | Recent developments for Microsoft (MSFT) were successfully gathered from multip… |
| s4 | financial_data_api, fact_checker | done | 2 | Headline figures for Microsoft Corp (MSFT) have been successfully cross-referen… |
| report | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| sec_filing_search | s1 | ok | True | None |
| financial_data_api | s2 | ok | True | None |
| news_sentiment | s3 | ok | False | None |
| web_search | s3 | ok | False | None |
| financial_data_api | s4 | ok | False | None |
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
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

The run was not cut short.

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 4 of 20; attempts: 4 of 40; tokens: 47719 of 120000; degraded: False.
- Errors: 0 recorded, 0 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 14 verified, 0 corrected, 0 downgraded, 0 unverifiable, 0 removed (of 14).
- Trace: results\_c1run10\traces\tr_50239d4f1717.jsonl
