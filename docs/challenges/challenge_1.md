# Challenge 1 - Microsoft company profile (P42)

Query: "Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments."
Official run: `results/_c1run9` (live, 2026-10-19, final code). Artefacts: `results/challenge_1.md`, `.state.json`, `.metrics.json`, `.metrics.md`, `.run_summary.md`, `results/traces/challenge_1.trace.jsonl`; baseline in `results/quality_baseline.json`. Earlier runs: `results/_c1run1..8` (see `docs/optimization_log.md`).

## Behaviour (run 9)
- Plan: model-written, repaired once (`llm_repaired`): s1 profile, s2 filings/financials, s3 developments, then the report. Memory was checked first; step results and the Company Overview used stored profile records (AB-4 0.5).
- Tools used: `sec_filing_search` (4 calls, 2 cached), `news_sentiment`, `web_search`. `financial_data_api` and `company_profile` were not called, so no multi-year statements.
- Fallbacks/errors: none needed; AB-2 1.0 (no error to recover from on this run).
- Verification passed; the report states what it holds and discloses gaps.

## Measured against the prompt's targets (automated + judge, gold absent)
Met: FA-1, FA-2, FA-4, FA-5, CO-1, CS-2, CS-4, AB-1, AB-2, AB-4. Not met: CO-2 (3 source types), CO-3 (1 year; run 8 had 3), AD-1/2/3 (0), AB-5 (418 s; the live run was slow, not a code change). Not evaluable: FA-3 (no stated period), AD-4 (template has no forward-looking section). Score is provisional (TD-217). Gold-based metrics are NOT_AVAILABLE (TD-207).

## Acceptance
Page count in range and artefacts saved: yes. Zero unsupported claims: yes (FA-5 = 0, verification passed). Currency of information stated: yes (data-currency paragraph). Key executives: **not delivered** in run 9 (no executive roster retrieved); this is a failed requirement of the prompt, recorded in TD-217. C1 quality recorded in `results/quality_baseline.json` (0.796, provisional).

## Issues
ADR-128, TD-216, TD-217, TD-218. Run-to-run variance comes from the model-written plan.
