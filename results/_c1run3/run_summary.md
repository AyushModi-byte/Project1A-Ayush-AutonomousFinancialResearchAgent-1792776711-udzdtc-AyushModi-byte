# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.
- Session: `ses_72b4efe2f434`; trace: `tr_41a29f622ad0`
- Urgency: standard; format: full_report; interactive: False
- Classified as **company_profile** (llm); entities: MICROSOFT CORP

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: llm; version 2; replans: 1.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | company_profile | satisfied_by_memory | 0 | Microsoft Corporation (MSFT) is headquartered at One Microsoft Way, Redmond, WA… |
| s2 | financial_data_api, sec_filing_search | done | 3 | iteration cap reached after 3 iterations; 3 observation(s) |
| s3 | web_search, news_sentiment | failed | 0 |  |
| s4 | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| financial_data_api | s2 | partial | False | None |
| sec_filing_search | s2 | ok | True | None |
| sec_filing_search | s2 | ok | False | None |

## Coverage of required sections

| section | state |
|---|---|
| company_overview | complete |
| financial_analysis | complete |
| key_developments | disclosed_gap |

## Degradations and gaps

- **data_limitations** - the revised plan left nothing runnable: sections key_developments are uncovered; retry s3 with another tool. steps that had not run were not attempted, so coverage is lower than planned
- **key_developments** - The steps for the key developments section ended without calling a tool.. The key developments section has no content.
- **company_overview** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **financial_analysis** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **executive_summary** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

Run stopped early: the revised plan left nothing runnable: sections key_developments are uncovered; retry s3 with another tool

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 2 of 20; attempts: 2 of 40; tokens: 32850 of 120000; degraded: True.
- Errors: 1 recorded, 0 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 2 verified, 0 corrected, 0 downgraded, 0 unverifiable, 0 removed (of 2).
- Trace: results\_c1run3\traces\tr_41a29f622ad0.jsonl
