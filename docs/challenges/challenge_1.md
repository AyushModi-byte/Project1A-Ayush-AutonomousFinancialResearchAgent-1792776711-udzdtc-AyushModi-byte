# Challenge 1 - Microsoft company profile (P42)

Query: "Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments."
Official run: `results/_c1run12` (live, 2026-10-20, after the ADR-129 rework; run 9 and run 10 metrics kept as `results/challenge_1_run9.metrics.json` and `_run10`). Artefacts: `results/challenge_1.md`, `.state.json`, `.metrics.json`, `.metrics.md`, `.run_summary.md`, `results/traces/challenge_1.trace.jsonl`; baseline in `results/quality_baseline.json`. Earlier runs: `results/_c1run1..8` (see `docs/optimization_log.md`).

## Behaviour (run 9)
- Plan: model-written, repaired once (`llm_repaired`): s1 profile, s2 filings/financials, s3 developments, then the report. Memory was checked first; step results and the Company Overview used stored profile records (AB-4 0.5).
- Tools used: `sec_filing_search` (4 calls, 2 cached), `news_sentiment`, `web_search`. `financial_data_api` and `company_profile` were not called, so no multi-year statements.
- Fallbacks/errors: none needed; AB-2 1.0 (no error to recover from on this run).
- Verification passed; the report states what it holds and discloses gaps.

## Measured against the prompt's targets (automated + judge, gold absent)
Met: FA-1, FA-2, FA-4, FA-5, CO-1, CS-2, CS-4, AB-1, AB-2, AB-4. Not met: CO-2 (3 source types), CO-3 (1 year; run 8 had 3), AD-1/2/3 (0), AB-5 (418 s; the live run was slow, not a code change). Not evaluable: FA-3 (no stated period), AD-4 (template has no forward-looking section). Score is provisional (TD-217). Gold-based metrics (run 12, Ayush Modi's Microsoft summary): BM-1 1.0 (5/5 facts), BM-2 1.0 (5/5 agree within 0.5%), BM-3 0.75 (segment-mix theme missing), BM-4 0 (no 10-K risk text retrieved, lexical match found none of 8 headings), BM-5 5 on a 5,2,5,5 split across judge samples (one dissent; read as a lean towards the report, not a clean 5).

## Rework (runs 10-12, ADR-129)
Run 12: **key executives delivered** (Nadella, Althoff, Coleman, Hood, Numoto from the 10-K, each cited); 3 fiscal years of statements (CO-3 met); AD-3 10 (met); AB-2 1.0. Still not met: CO-2 (3 types), AD-1 (0.63/page), AD-2 (0), FA-3 (0.89), AB-1 (0.57), AB-4 (0: stored profiles had no officer scope, so memory was refused once), AB-5 (813 s). Not evaluable: CO-4, AD-4. The plan fell back to the template again (TD-218). TD-219.

## Acceptance (run 9; superseded for executives by run 12)
Page count in range and artefacts saved: yes. Zero unsupported claims: yes (FA-5 = 0, verification passed). Currency of information stated: yes (data-currency paragraph). Key executives: **not delivered** in run 9 (no executive roster retrieved); this is a failed requirement of the prompt, recorded in TD-217. C1 quality recorded in `results/quality_baseline.json` (0.796, provisional).

## Issues
ADR-128, TD-216, TD-217, TD-218. Run-to-run variance comes from the model-written plan.
