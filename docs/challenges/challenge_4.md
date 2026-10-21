# Challenge 4 - AWS vs Azure vs GCP (P45)

Query: "Compare the cloud computing divisions of Amazon (AWS), Microsoft (Azure), and Google (GCP). Analyze revenue growth, market share, margins, and competitive advantages."
Run: `results/_c4run4` (live, 2026-10-21; runs 1-3 led to the fixes below; run 3 was cut off by the harness, so run 4 is the official run). Artefacts: `results/challenge_4.md`, `.state.json`, `.metrics.json`, `.metrics.md`, `.run_summary.md`, `results/traces/challenge_4.trace.jsonl`.

## What was built (ADR-132)
- `agent/draft_segments.py` (config `segments:` in `config/drafter.yaml`) for the `comparison` template: a segment table per fiscal year with the company's own segment name, segment growth and margin from CalcRecords, a fiscal-alignment note, quoted third-party market share, and the disclosure of what each company does not report.
- `peer_comparison` segment mode now carries the prior fiscal year printed in the same segment note (`revenue_prior`, `operating_income_prior`); `synthesis/normalize/extract_peer.py` turns it into a second evidence record so growth is computed from two filed figures, never estimated.
- Metrics `SegmentRevenue` and `SegmentOperatingIncome` (`config/metrics_registry.yaml`) keep a segment from being settled or compared as the consolidated company; the engine computes segment growth and `segment_operating_margin` (`config/synthesis.yaml`).
- Planner v9: a segment comparison gets a `peer_comparison` step (mode segment, a `segment_group` from the context) and a market-share web search, and no `calculation_engine` step (runs 1 and 2 stopped at that step with no tool called).
- The report title names the companies, not the divisional names.

## Behaviour (run 4)
Complete run, not cut short: 7 logical tool calls, 55 claims (50 verified, 5 downgraded, 0 removed). Segment figures: AWS FY2024 $107.56B, FY2025 $128.73B (+19.7%, margin 35.4%); Google Cloud FY2024 $43.23B, FY2025 $58.71B (+35.8%, margin 23.7%); Microsoft Intelligent Cloud FY2025 $106.27B, FY2026 $137.79B (+29.7%, margin 41.3%). Azure is stated as NOT separately disclosed; Intelligent Cloud is the nearest segment and also holds on-premises server products, enterprise services and GitHub. Fiscal years differ (Microsoft June, Amazon and Alphabet December) and the report says the periods are not the same twelve months. Market share is quoted from web pages (tier 5; Synergy figures range 28-31% for AWS) with the sources and dates, never computed; the sources disagree and the report shows them side by side. The ordering sentence is labelled as ordering differently defined segments, not as a judgement of which business is better.

## Measured
Met: FA-1, FA-2, FA-3, FA-5, CO-1, CO-3 (3 years), AD-3 (12), CS-2, AB-2, AB-4 (0.67). Not met: FA-4 (0.64), CO-2 (3 source types), AD-1 (0.11 per page; the judge input was cut), AD-2 (0 cross-source findings), AD-4 (1), CS-4 (0.83), AB-1 (0.67), AB-5 (319 s). CO-4 is not available (no 10-K risk text, none required). CS-1 3, CS-3 1, AB-3 4. Gold metrics BM-1..BM-5 compare against the Microsoft consolidated gold summary, which is not the subject of this report: BM-1 0, BM-4 0 and BM-2 unavailable are expected and say nothing about segment accuracy.

## Acceptance: MET (gaps disclosed)
- Comparability caveats are explicit (segment definitions, Azure not disclosed, differing fiscal years).
- Fiscal alignment is stated with each segment's period end and day offset.
- No segment number is invented: every figure is a filed segment-note value, growth and margin are CalcRecords.
- Market share is cited from third-party pages with the disagreement shown.
- Length is about 4,500 words, shorter than the 10-12 page target (TD-224).

Open: TD-224.
