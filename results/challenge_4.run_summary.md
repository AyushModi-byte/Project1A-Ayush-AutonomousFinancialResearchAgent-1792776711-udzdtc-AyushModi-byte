# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Compare the cloud computing divisions of Amazon (AWS), Microsoft (Azure), and Google (GCP). Analyze revenue growth, market share, margins, and competitive advantages.
- Session: `ses_395fec93feec`; trace: `tr_e9113128eb43`
- Urgency: standard; format: full_report; interactive: False
- Classified as **comparison** (llm); entities: AMAZON COM INC, AWS, MICROSOFT CORP, Azure, Alphabet Inc., Google Cloud

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: llm_repaired; version 1; replans: 0.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | company_profile, sec_filing_search, web_search | done | 2 | iteration cap reached after 3 iterations; 3 observation(s) |
| s2 | sec_filing_search, web_search, financial_data_api | done | 2 | Successfully extracted segment reporting availability for AMZN, MSFT, and GOOGL… |
| s3 | peer_comparison, vector_db_search, financial_data_api | done | 3 | iteration cap reached after 3 iterations; 2 observation(s) |
| s4 | web_search, news_sentiment, vector_db_search | done | 2 | Gathered recent cloud market share estimates and competitive advantages across … |
| s5 | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| company_profile | s1 | ok | True | None |
| company_profile | s1 | ok | False | None |
| sec_filing_search | s2 | ok | True | None |
| sec_filing_search | s2 | ok | True | None |
| peer_comparison | s3 | error | False | None |
| peer_comparison | s3 | partial | False | None |
| peer_comparison | s3 | partial | False | None |
| web_search | s4 | ok | False | None |
| web_search | s4 | ok | False | None |

## Coverage of required sections

| section | state |
|---|---|
| company_overview | complete |
| competitive_position | complete |
| financial_analysis | complete |
| quantitative_analysis | complete |

## Degradations and gaps

- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

The run was not cut short.

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 7 of 45; attempts: 7 of 90; tokens: 67588 of 120000; degraded: False.
- Errors: 1 recorded, 1 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 50 verified, 0 corrected, 5 downgraded, 0 unverifiable, 0 removed (of 55).
- Trace: results\_c4run4\traces\tr_e9113128eb43.jsonl
