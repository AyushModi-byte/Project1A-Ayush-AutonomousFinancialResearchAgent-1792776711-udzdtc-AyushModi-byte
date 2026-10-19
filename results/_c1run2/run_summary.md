# ARA-1 run summary

> **Live run** - real providers within the free-tier budget.
> **This is the run record, not the report.** The report is `report.md` (verification: not_run); every statement in it is tagged and cited.

## Request

- Query: Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments.
- Session: `ses_110ef08b6364`; trace: `tr_76ca5dd8bc9e`
- Urgency: standard; format: full_report; interactive: False
- Classified as **full_report** (llm); entities: MICROSOFT CORP

## Assumptions

- **time_window**: the most recent completed fiscal period, with every figure stamped with its as-of date (alternatives: the last 12 months, year to date, a multi-year trend)
- **audience**: a general investment analyst (alternatives: portfolio manager, risk officer, client relationship manager)

## Plan

Method: default; version 2; replans: 1.

| step | tools | status | calls | summary (unverified) |
|---|---|---|---|---|
| s1 | vector_db_search | done | 1 | No prior research findings are stored in the vector database for the subject. |
| s2 | company_profile, sec_filing_search, web_search | done | 1 | Microsoft Corp (CIK 0000789019, ticker MSFT) is incorporated in Washington, hea… |
| s3 | financial_data_api, sec_filing_search, web_search | done | 2 | iteration cap reached after 3 iterations; 1 observation(s) |
| s4 | sec_filing_search, web_search | failed | 0 |  |
| s5 | earnings_transcript, sec_filing_search, web_search | pending | 0 |  |
| s6 | news_sentiment, web_search | pending | 0 |  |
| s7 | peer_comparison, financial_data_api | pending | 0 |  |
| s8 | calculation_engine | pending | 0 |  |
| s9 | financial_data_api | pending | 0 |  |
| report | report_generator | pending | 0 |  |

## Tool calls

| tool | step | status | cached | served by |
|---|---|---|---|---|
| vector_db_search | s1 | partial | False | None |
| sec_filing_search | s2 | ok | False | None |
| financial_data_api | s3 | partial | False | None |
| financial_data_api | s3 | error | False | None |

## Coverage of required sections

| section | state |
|---|---|
| company_overview | complete |
| competitive_position | disclosed_gap |
| cross_source_findings | disclosed_gap |
| executive_summary | disclosed_gap |
| financial_analysis | complete |
| key_developments | disclosed_gap |
| outlook_scenarios | disclosed_gap |
| quantitative_analysis | disclosed_gap |
| risk_assessment | disclosed_gap |

## Degradations and gaps

- **data_limitations** - the planner used its template plan: the model layer failed: All 4 model candidates for task 'reason' failed. First failure: gemini rejected the request (400): Request contains an invalid argument.. the plan is generic, not tailored to the wording of the request
- **data_limitations** - the revised plan failed validation: - [section_uncovered] required section 'cross_source_findings' of template 'full_report' has no producing step and is not declared as a gap. no further research was run, because executing an invalid plan could overspend the budget or call unavailable tools
- **key_developments** - The steps for the key developments section ended without calling a tool.. The key developments section has no content.
- **risk_assessment** - The steps for the risk assessment section ended without calling a tool.. The risk assessment section has no content.
- **competitive_position** - The steps for the competitive position section ended without calling a tool.. The competitive position section has no content.
- **cross_source_findings** - The steps for the cross source findings section ended without calling a tool.. The cross source findings section has no content.
- **quantitative_analysis** - The steps for the quantitative analysis section ended without calling a tool.. The quantitative analysis section has no content.
- **executive_summary** - Nothing was gathered for this run, so the executive summary section cannot be composed from it.. The executive summary section has no content: a summary of nothing would be invention.
- **outlook_scenarios** - The steps for the outlook scenarios section ended without calling a tool.. The outlook scenarios section has no content.
- **company_overview** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **financial_analysis** - the run holds no recorded evidence, calculation or synthesis record this section could cite. the section has no content; nothing was written for it
- **confidence_and_verification** - there is no draft report and no claims to verify (the drafter produced none). no statement was verified; verification status is 'not_run', not 'passed'
- **data_limitations** - not_yet_implemented: the evaluator stage is not built yet (P38-P41). no metric was computed or estimated. It will compute the evaluation metrics for the run.

Run stopped early: the revised plan failed validation: - [section_uncovered] required section 'cross_source_findings' of template 'full_report' has no producing step and is not declared as a gap

Tools declared but not available in this run: fact_checker.

## Budget

- Logical calls: 7 of 30; attempts: 7 of 60; tokens: 30567 of 120000; degraded: False.
- Errors: 2 recorded, 0 recovered (by retry, an alternative source or memory); the rest are disclosed.
- Verification status: not_run
- Trace: results\_c1run2\traces\tr_76ca5dd8bc9e.jsonl
