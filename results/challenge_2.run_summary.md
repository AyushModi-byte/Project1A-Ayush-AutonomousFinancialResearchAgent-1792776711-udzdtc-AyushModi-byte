# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Analyze Apple Inc.'s most recent quarterly earnings. Compare actual results to consensus estimates and identify key takeaways from the earnings call.
- Session: `ses_594667700121`; trace: `tr_29befbd9d277`
- Urgency: standard; format: full_report; interactive: False
- Classified as **earnings** (llm); entities: Apple Inc.

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: llm; version 1; replans: 0.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | financial_data_api, sec_filing_search, vector_db_search | done | 2 | Retrieved quarterly financial statements for Apple Inc. (AAPL) covering recent … |
| s2 | web_search, news_sentiment, vector_db_search | done | 1 | Successfully acquired consensus analyst estimates and actual reported numbers f… |
| s3 | earnings_transcript, sec_filing_search, web_search | done | 3 | iteration cap reached after 3 iterations; 3 observation(s) |
| recheck | web_search, news_sentiment | done | 2 | Recent web search and news sentiment analysis for AAPL (evidenced by E88 throug… |
| s4 | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| financial_data_api | s1 | error | False | None |
| financial_data_api | s1 | partial | False | None |
| web_search | s2 | ok | False | None |
| earnings_transcript | s3 | fallback | False | sec_filings |
| sec_filing_search | s3 | ok | True | None |
| sec_filing_search | s3 | ok | False | None |
| web_search | recheck | ok | False | None |
| news_sentiment | recheck | ok | False | None |
| web_search | temporal_recheck | ok | False | None |
| web_search | temporal_recheck | ok | False | None |

## Coverage of required sections

| section | state |
|---|---|
| financial_analysis | complete |
| key_developments | complete |
| quantitative_analysis | complete |

## Degradations and gaps

- **executive_summary** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

The run was not cut short.

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 12 of 20; attempts: 15 of 40; tokens: 50584 of 120000; degraded: False.
- Errors: 2 recorded, 2 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 14 verified, 0 corrected, 4 downgraded, 0 unverifiable, 0 removed (of 18).
- Trace: results\_c2run3\traces\tr_29befbd9d277.jsonl
