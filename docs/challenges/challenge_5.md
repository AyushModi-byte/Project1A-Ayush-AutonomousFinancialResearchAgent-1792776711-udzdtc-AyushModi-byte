# Challenge 5 - Palantir contradictory data investigation (P46)

Query: "Research Palantir Technologies. Note: Recent news reports suggest the company is struggling, but their financial statements show strong growth. Investigate and explain the apparent contradiction."
Run: `results/_c5run8` (live, 2026-10-21; runs 1-7 led to the fixes below and are kept as `_c5run1..7`). Artefacts: `results/challenge_5.md`, `.state.json`, `.metrics.json`, `.metrics.md`, `.run_summary.md`, `results/challenge_5_conflict_log.json`, `results/traces/challenge_5.trace.jsonl` (gitignored).

## What was built (ADR-133)
- `agent/draft_investigation.py` + `agent/draft_inquiry_log.py` (config `investigation:` in `config/drafter.yaml`) for the `investigation` template. The premise is not assumed; both halves are tested:
  - **Premise 1 (strong growth)**: latest year-over-year growth of Revenue, NetIncome, OperatingIncome, OperatingCashFlow, FreeCashFlow from calculation-engine records, with a verdict read from their signs.
  - **Premise 2 (struggling)**: a claims ledger of news sentences matching configured cues (stock price, valuation, sentiment, customers and growth, legal and competition). Operating claims are tested against the growth records; market claims are logged as not testable from filings, with a cause class and a resolution rule. A second test counts the tone of the scored coverage (positive / neutral / negative) and says whether it supports the premise.
  - A **conflict log**, the detector's own finding (no quantitative conflict), and what remains open (market views, unverified press, missing sentiment, missing earnings call) as UNCERTAINTY; an executive summary that states a verdict on each premise.
- The sentiment-versus-fact alignment the synthesis stage records is now written as a sentence (source, direction, item count, the growth it was set against, and whether the two agree) instead of a bare period label. A mean score is not stated in a sentence: the verifier removed such sentences in runs 4 and 7 because a derived mean is in no cited record. The mean is in the tone table.
- `scripts/export_conflict_log.py` rebuilds the log from `state.json` with the same function as the report, so `results/challenge_5_conflict_log.json` and the report cannot disagree.
- Fix: `FinBertScorer` reloaded the model on every retry, because a timeout cancelled the awaiting call and discarded the loaded pipeline. The load is now a shielded task shared by retries (`tests/unit/test_finbert_load.py`). This caused the repeated 60 s `news_sentiment` timeouts in Challenges 2 and 5 (run 1 had no sentiment at all).
- Planner v10 (a contradiction investigation gets the risk-assessment step set) and the template plan's `calc` step lists `financial_data_api` before `calculation_engine`, because the live model never called the engine there and runs 3, 5 and 6 ended with the quantitative section a gap.

## Behaviour (run 8)
Complete run, not cut short, not degraded: 15 logical tool calls, 54 claims (41 verified, 11 downgraded, 2 removed). The model-written plan failed validation and the template plan ran (disclosed, TD-218); its earnings-call step failed, so no call content was retrieved. Filings: 3 of 3 tested measures grew (revenue +56.2% in FY2025). News: 9 scored articles, 6 positive, 2 neutral, 1 negative, so premise 2 is only partly supported by tone. Sentiment against fact: "news sentiment is positive (over 9 items), while revenue rose 56.2%: the two point the same way". One struggle claim was found in the retrieved text (a market view, not testable from filings); run 4 found six from a wider search, all market views. Some synthesis summaries failed on LLM rate limits and the report says so.

## Measured
Met: FA-1 (1.0), FA-3, FA-4, FA-5, CO-1, CO-2 (4), CO-3 (3 years), AD-3 (21), AD-4 (2), CS-2 (0 contradictions), CS-4 (1.0), AB-1 (0.89), AB-4 (0.7); AB-3 = 5. Not met: FA-2 (0.84: aggregate statements cite many sentiment records), AD-2 (0), AB-2 (0: two errors, none recovered), AB-5 (969 s, live LLM latency). Not available: AD-1, CS-1, CS-3 (judge rate limits, no valid samples), CO-4 (no 10-K risk text, none required), BM-1..BM-5 (no Palantir gold summary). Run 4, judged on a different day, scored CS-1 4, CS-3 5, AB-3 4 and AD-1 0.77, but its alignment sentences were removed by the verifier.

## Acceptance: MET WITH GAPS DISCLOSED
- Each claim found has a classification, a resolution rule and a disclosure, in the report and in the JSON log (1 claim in run 8).
- A sentiment-versus-fact statement is present and verified.
- No unresolved conflict is undisclosed; market views and missing data are listed as open.
- Not met: AD-2 >= 5; FA-2; the judge metrics for this run. The official report does not state that the earnings-call step failed (the run summary does); the drafter now discloses it, added after run 8.

Open: TD-225.
