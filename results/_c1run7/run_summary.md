# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.
- Session: `ses_636d61f50428`; trace: `tr_883b40f4b506`
- Urgency: standard; format: full_report; interactive: False
- Classified as **company_profile** (llm); entities: MICROSOFT CORP

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: llm; version 1; replans: 0.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | company_profile, sec_filing_search, financial_data_api, web_search | satisfied_by_memory | 0 | Microsoft Corporation (MSFT) is headquartered at One Microsoft Way, Redmond, WA… |
| s2 | financial_data_api, sec_filing_search, vector_db_search | done | 3 | iteration cap reached after 3 iterations; 2 observation(s) |
| s3 | news_sentiment, web_search, earnings_transcript | done | 2 | Identified recent strategic developments, cloud/AI product launches, and key co… |
| s4 | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| financial_data_api | s2 | ok | False | None |
| financial_data_api | s2 | error | False | None |
| sec_filing_search | s2 | ok | True | None |
| news_sentiment | s3 | ok | False | None |
| web_search | s3 | ok | False | None |

## Coverage of required sections

| section | state |
|---|---|
| company_overview | complete |
| financial_analysis | complete |
| key_developments | complete |

## Degradations and gaps

- **cross_source_findings** - synthesis was incomplete. some disagreements, trends or cross-source observations may be missing
- **company_overview** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

The run was not cut short.

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 7 of 20; attempts: 7 of 40; tokens: 39688 of 120000; degraded: False.
- Errors: 1 recorded, 1 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 13 verified, 0 corrected, 0 downgraded, 0 unverifiable, 0 removed (of 13).
- Trace: results\_c1run7\traces\tr_883b40f4b506.jsonl
