# Challenge 6 - "What's happening with the banks?" (P47)

Query: "What's happening with the banks?"
Run: `results/_c6run9` (live, 2026-10-22; runs 1-8 led to the fixes below and are kept as `_c6run1..8`). Artefacts: `results/challenge_6.md`, `results/challenge_6_disambiguation.md`, `.state.json`, `.metrics.json`, `.metrics.md`, `.run_summary.md`, `results/traces/challenge_6.trace.jsonl` (gitignored).

## What was built (ADR-134)
- **Disambiguation (already built, P22/P42):** the request is ambiguous (which banks, which period, which themes). Non-interactively the disambiguator assumes six US large-cap banks, the last two completed quarters plus 30 days of news, earnings/credit/regulatory/rates, United States, a general analyst, and records five assumptions with their alternatives. Interactively the same request still assumes (one reading dominates); a request such as "What's happening in the markets?" asks, and `results/challenge_6_disambiguation.md` shows the clarifying question and its options beside the real run's decision record (`scripts/export_disambiguation.py`).
- **The assumed reading now reaches the run:** state held one sector entity "Banks", so the plan researched a company called "Banks". The chosen reading's companies now replace it.
- **Ticker order kept through the cache:** JPMorgan resolved to its note ticker `AMJB` because the cache wrote the SEC table with sorted keys. It is stored as an ordered list.
- **Per-company plan rule and token-fitted scope cap:** a financial step may name at most two companies; a company with no step is a named warning; `fit_budget` estimates tokens per step and prunes lowest priority first, naming each pruned step. Steps the gap checker adds (`sig_` prefix) are exempt (run 8 stopped on `sig_restatement`, which names every ticker for one confirmation call).
- **Tolerant metric names:** `financial_data_api` fetches the names a statement has and notes the rest, instead of rejecting a call for `eps` or `operatingMargin`.
- Added after run 9 (so not in the official report): the calculation table now names the metric of each row (it read "growth yoy" with no metric), and Scope & Assumptions ends with "Alternatives you can ask for next" built from the decision record.

## Behaviour (run 9)
Complete, not cut short, not degraded: 14 of 40 logical calls, 101,050 of 120,000 tokens, 30 claims (27 verified, 3 downgraded, 0 removed). The model plan was repaired twice. Calculation records exist for five banks (JPMorgan, Bank of America, Citigroup, Wells Fargo, Morgan Stanley); Goldman Sachs has none, although its step ran; the executive summary states JPMorgan's FY2025 revenue ($182.45 billion, +2.8%) and net income ($57.00 billion). Key Developments is a disclosed gap: web search and news sentiment answered but held nothing usable, and the report says absence is not evidence of absence. No current event is stated that no source supports. Risk Assessment quotes 10-K risk factors (JPMorgan only).

## Measured
Met: FA-1, FA-2, FA-3 (5), FA-4, FA-5 (0), CO-1, CO-3 (4 years), CO-4 (4), CS-2 (0 contradictions), CS-3 (5), CS-4, AB-1 (0.87), AB-2 (1.0), AD-3 (40), AB-5 (239 s). Not met: CO-2 (2 source types), AD-1 (0 insights per page), AD-2 (0), CS-1 (2), AB-3 (3), AB-4 (no memory use). Not available: AD-4 (no forward-looking section in the template).

## Acceptance: MET WITH GAPS DISCLOSED
- Both artefacts exist; the assumptions are in Scope & Assumptions at the head of the report; limitations are in Data Limitations; alternatives are listed per assumption ("Not assumed") and, from the next run on, as a next-steps list.
- No fabricated current events.
- Not met: a full themed analysis. Only JPMorgan has an annual table; the other banks' quarterly figures appear as calculation records and Morgan Stanley EPS sentences, and credit quality, margin on rates and capital are not analysed. News gave nothing usable.  Goldman Sachs has no figures in the report.
- The report header lists "Banks" among the companies researched (the sector placeholder), a cosmetic defect.

Open: TD-226 (rewritten as a limitation).
