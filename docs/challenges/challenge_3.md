# Challenge 3 - Tesla risk assessment (P44)

Query: "Produce a comprehensive risk assessment for Tesla Inc. covering financial risks, operational risks, regulatory risks, and competitive risks."
Run: `results/_c3run6` (live, 2026-10-21; runs 1-5 led to the fixes below; a final run 7 was stopped by the harness for low memory, so run 6 is the official run). Artefacts: `results/challenge_3.md`, `.state.json`, `.metrics.json`, `.metrics.md`, `.run_summary.md`, `results/traces/challenge_3.trace.jsonl`.

## What was built (ADR-131)
- `agent/draft_risk.py` (config `risk_register:` in `config/drafter.yaml`) for the `risk_assessment` template: a risk register of the 10-K risk factors (category, factor in its own words with citation, engine indicators for its category, dated news, qualitative severity), a heat map by category and severity, quantified indicators table, emerging risks from dated news that no filing heading shares words with, and the mapping method with its limits.
- `synthesis/derived.py` + `config/synthesis.yaml` `derived.ratios`: current ratio, debt to equity, liabilities to assets, cash to current liabilities, free cash flow margin, capital expenditure to revenue, requested from the calculation engine (generic ratio) with each operand an evidence record. Run 6 holds 35 calculations.
- `synthesis/normalize/extract_sec.py` stamps 10-K section chunks with their section key as `scope`, so risk-factor chunks are identified exactly (audit-report and accounting text no longer look like risks).
- CO-4 and its judge input (`evaluation/run_view.py`) match against the risk section's statements and its table rows; BM-4 likewise.
- Planner v8: a risk request gets steps for the 10-K `risk_factors` section (read with `max_chars 60000`), one statement call each, news, and the transcript.
- Tool fix: `financial_data_api` treated `metrics: []` as a filter selecting nothing (run 3 returned zero datapoints); it now means all metrics.

## Behaviour (run 6)
12 risk factors from the FY2025 10-K were mapped (8 operational, 2 competitive, 2 regulatory), 2 rated Elevated, 6 Moderate, 4 Disclosed-only; 27 indicators (FY2023-FY2025), e.g. FY2025 current ratio 216.4%, debt to equity 10.2%, operating margin 4.6%, capex to revenue 9.0%. Emerging risks are dated news (e.g. 2026-10-12 robotaxi regulatory scrutiny). The transcript was not retrieved from the transcript source and the report says so.

## Measured
Met: FA-1, FA-4, FA-5, CO-1, CO-2 (5), CO-3 (5 years), CO-4 (1.0), AD-3 (35), AD-4 (2), CS-2, AB-1 (0.92), AB-2 (1.0). Not met: FA-2 (0.89: six news sentiment records are cited as quotes), FA-3 (0.85), AD-2 (2), CS-4 (0.83), AB-4 (0), AB-5 (1494 s). AD-1, CS-1, CS-3 and BM-5 are unavailable: the judge models were rate-limited or the input was cut (disclosed in the metrics file). AB-3 = 3. Gold (Ayush Modi's Tesla summary): BM-1 0.8, BM-2 1.0, BM-3 0.75, BM-4 0.5.

## Acceptance: MET (gaps disclosed)
- Risk-factor mapping table generated, with its method and limits stated; the register rows are verified citations of the filing.
- Each emerging risk cites its news source and date.
- Quantified risks are reproducible from CalcRecords (each indicator names its record).
- Severity is qualitative, rule stated, tagged INTERPRETATION; no probability is invented.

Open: TD-223.
