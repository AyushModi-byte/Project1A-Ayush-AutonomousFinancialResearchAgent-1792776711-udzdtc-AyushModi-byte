# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: passed); every statement in it is tagged and cited.

## Request

- Query: Produce a comprehensive risk assessment for Tesla Inc. covering financial risks, operational risks, regulatory risks, and competitive risks.
- Session: `ses_a703497570a8`; trace: `tr_ae3484ae5d4b`
- Urgency: standard; format: full_report; interactive: False
- Classified as **risk** (llm); entities: Tesla, Inc.

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: llm; version 2; replans: 1.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | financial_data_api, sec_filing_search | done | 2 | Retrieved multi-year annual income statements for TSLA (Tesla, Inc.) for multip… |
| s2 | financial_data_api, sec_filing_search | done | 2 | Retrieved multi-year annual balance sheet data for Tesla, Inc. (TSLA) spanning … |
| s3 | financial_data_api, sec_filing_search | done | 1 | Retrieved multi-year annual cash flow statements for TSLA via financial_data_ap… |
| s4 | financial_data_api, vector_db_search, sec_filing_search | done | 2 | Successfully extracted risk factors text for TSLA from the latest 10-K filing u… |
| s5 | web_search, news_sentiment | done | 2 | Retrieved recent news articles and sentiment analysis covering regulatory, oper… |
| s6 | web_search, earnings_transcript, sec_filing_search | done | 2 | Retrieved latest Tesla earnings transcript information and filings successfully… |
| sig_restatement | financial_data_api, sec_filing_search | done | 2 | For Tesla, Inc. (TSLA), review of the 2025 10-K (filed on 2026-01-29, accession… |
| s7 | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| financial_data_api | s1 | ok | False | None |
| financial_data_api | s1 | ok | False | None |
| financial_data_api | s2 | partial | False | None |
| sec_filing_search | s2 | ok | True | None |
| financial_data_api | s3 | ok | False | None |
| vector_db_search | s4 | ok | False | None |
| sec_filing_search | s4 | ok | False | None |
| news_sentiment | s5 | ok | False | None |
| web_search | s5 | ok | False | None |
| web_search | s6 | ok | False | None |
| earnings_transcript | s6 | fallback | False | sec_filings |
| sec_filing_search | sig_restatement | ok | True | None |
| financial_data_api | sig_restatement | ok | True | None |

## Coverage of required sections

| section | state |
|---|---|
| key_developments | complete |
| risk_assessment | complete |

## Degradations and gaps

- **confidence_and_verification** - 26 statement(s) failed verification and were removed. the report omits what could not be supported; the appendix says which
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

The run was not cut short.

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 10 of 30; attempts: 11 of 60; tokens: 87443 of 120000; degraded: False.
- Errors: 1 recorded, 1 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: passed
- Claims: 31 verified, 2 corrected, 5 downgraded, 20 unverifiable, 26 removed (of 84).
- Trace: results\_c3run6\traces\tr_ae3484ae5d4b.jsonl
