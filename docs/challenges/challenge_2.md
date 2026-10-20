# Challenge 2 - Apple earnings analysis (P43)

Query: "Analyze Apple Inc.'s most recent quarterly earnings. Compare actual results to consensus estimates and identify key takeaways from the earnings call."
Run: `results/_c2run1` (live, 2026-10-20). Artefacts: `results/challenge_2.md`, `.state.json`, `.metrics.json`, `.metrics.md`, `.run_summary.md`, `results/traces/challenge_2.trace.jsonl`.

## Behaviour
- Plan (model-written, valid): s1 `financial_data_api` multi-year statements; s2 web search for consensus and the latest quarter; s3 `earnings_transcript` (failed on the paid endpoint, fell back to the SEC 8-K Ex-99.1 release); s4 recheck; s5 report.
- Latest reported quarter is Q3 FY26 (June quarter, 8-K of 2026-07-30). Q4 FY26 is not yet reported.

## Measured
Met: FA-1..FA-5, CO-1, CO-3 (4 years), AD-3 (12), CS-2, CS-4, AB-1 (0.77). Not met: CO-2 (3 types), AD-1 (0.63), AD-2 (1), AD-4 (1), AB-2 (0.5, a 60 s `news_sentiment` timeout not recovered), AB-4 (0), AB-5 (1354 s). CO-4 not evaluable. Gold (Ayush Modi's Apple summary): BM-1 0.6 (operating income and diluted EPS missing), BM-2 1.0 on the 3 stated, BM-3 0.75 (regulatory-antitrust missing), BM-4 0, BM-5 5 on a 5,5,5,1 split.

## Acceptance: NOT MET
- Correct fiscal quarter: no. The report's figures are FY2025 annual.
- Beat/miss with sourced consensus or disclosed absence: no table, no deltas; the consensus found is forward-looking and tier 5.
- Guidance or disclosed gap: neither.
- No fabricated quotes: yes (FA-5 = 0).

The earnings call itself is paywalled; the release is used instead, and the report does not say so. Status NEEDS_REWORK: TD-220, TD-221.
