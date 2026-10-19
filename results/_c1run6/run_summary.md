# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.
- Session: `ses_d5ff112f33da`; trace: `tr_aed6963cea57`
- Urgency: standard; format: full_report; interactive: False
- Classified as **company_profile** (llm); entities: MICROSOFT CORP

## Assumptions

- **metric_focus**: revenue, profitability, cash flow and balance-sheet strength (alternatives: valuation multiples, growth drivers only, risk factors only)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: llm; version 1; replans: 0.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | company_profile | satisfied_by_memory | 0 | Microsoft (MSFT) is headquartered at One Microsoft Way, Redmond, WA, 98052-6399… |
| s2 | financial_data_api | done | 2 | Retrieved latest financial figures for MSFT from financial_data_api for the mos… |
| s3 | web_search, news_sentiment | done | 1 | Within the last 6 months (as of October 2026), Microsoft has been involved in s… |
| s4 | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| financial_data_api | s2 | error | False | None |
| financial_data_api | s2 | ok | False | None |
| web_search | s3 | ok | False | None |

## Coverage of required sections

| section | state |
|---|---|
| company_overview | complete |
| financial_analysis | complete |
| key_developments | complete |

## Degradations and gaps

- **company_overview** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

The run was not cut short.

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 6 of 20; attempts: 6 of 40; tokens: 35187 of 120000; degraded: False.
- Errors: 1 recorded, 1 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 11 verified, 0 corrected, 0 downgraded, 0 unverifiable, 0 removed (of 11).
- Trace: results\_c1run6\traces\tr_aed6963cea57.jsonl
