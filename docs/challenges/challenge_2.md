# Challenge 2 - Apple earnings analysis (P43)

Query: "Analyze Apple Inc.'s most recent quarterly earnings. Compare actual results to consensus estimates and identify key takeaways from the earnings call."
Run: `results/_c2run3` (live, 2026-10-20, rework; run 1 was NEEDS_REWORK). Artefacts: `results/challenge_2.md`, `.state.json`, `.metrics.json`, `.metrics.md`, `.run_summary.md`, `results/traces/challenge_2.trace.jsonl`.

## What the rework changed (ADR-130)
- Root cause of the wrong quarter: `tools/fin_xbrl.py` guessed the fiscal year end from the newest quarter's end, so Apple's June quarter was labelled FY2026Q4. It now reads `fiscal_year_end` from SEC submissions ("0926"); labels are FY2026Q3/Q2/Q1. When SEC gives none, the labels are disclosed as a guess.
- Planner v3 asks for quarterly statements for an earnings request.
- New `agent/draft_earnings.py` (config `earnings:` in `config/drafter.yaml`) for the `earnings_analysis` template: a latest-quarter table against the same quarter a year earlier, consensus quoted from dated or quarter-naming press, guidance, management words, and disclosures for each gap.

## Behaviour (run 3)
- Latest reported quarter: FY2026Q3 (ended 2026-06-27, released 2026-07-30). Revenue $109.42B (+16.4%), net income $29.79B (+27.1%), diluted EPS $2.02 (+28.7%); 12 engine calculations.
- Consensus: one tier 4 press sentence quoted with its date and source (Zacks: revenue beat the consensus by 0.62%). It is not parsed into a number, so the report computes no beat or miss of its own, and says so (UNCERTAINTY).
- Guidance: none in the release or filing text; the gap is stated.
- Transcript: paid endpoint failed, the SEC 8-K Ex-99.1 release stood in, and the report now says the takeaways are from the release, not the call.

## Measured
Met: FA-1, FA-2, FA-4, FA-5, CO-1, CS-2, CS-4, AD-3 (12), AB-1 (0.8), AB-2 (1.0, up from 0.5). Not met: FA-3 (0.5), CO-2 (3 types), CO-3 (2 years), AD-1 (0), AD-2 (0), AD-4 (0), AB-4 (0), AB-5 (554 s, down from 1354 s). CS-3 = 1 (no executive summary was written). CO-4 not evaluable. Gold (Ayush Modi's Apple summary, annual FY facts): BM-1 0 and BM-2 not available because the report now states quarterly figures and the gold holds fiscal-year ones, BM-3 0.5, BM-4 0, BM-5 4.5. That is a mismatch of period, not an error.

## Acceptance: MET (gaps disclosed)
- Correct fiscal quarter: yes, FY2026Q3.
- Beat/miss: a sourced consensus quote, or an explicit disclosed absence; no unsourced beat or miss is stated.
- Guidance: gap disclosed.
- No fabricated quotes: yes (FA-5 = 0; every quote is a sentence of a cited record).

Open: TD-220 closed; TD-221 (latency, AD-2, AD-4, AB-4) and TD-222 (below) remain.
