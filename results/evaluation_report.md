# Evaluation report

1 challenge evaluation(s), generated from their `metrics.json` files; every finding below is read from that data.

## Challenge 1 (version final)

Mode: **live**; session `ses_ab037c1a2307`; 20 claims, 29 evidence records, 6 tool calls.
Matrix points 37.9671 of 50; research quality 0.796; **provisional** (a metric is missing).

### Strengths - 11 targets met

- **FA-1** Numerical Accuracy Rate: 1 ratio (target >98%)
- **FA-2** Citation Accuracy: 1 ratio (target 100%)
- **FA-4** Entity Accuracy: 1 ratio (target 100%)
- **FA-5** Hallucination Rate: 0 count (target 0)
- **CO-1** Section Coverage: 1 ratio (target 100%)
- **CO-4** Risk Factor Coverage vs 10-K: 1 ratio (target >=80%)
- **CS-2** Internal Consistency: 0 count (target 0 contradictions)
- **CS-4** Professional Formatting: 1 ratio (target template + length (source gives no numeric threshold))
- **AB-1** Tool Efficiency: 0.8333 ratio (target >=70%)
- **AB-2** Error Recovery Rate: 1 ratio (target >=90%)
- **AB-4** Memory Utilization: 0.5 ratio (target >=0.3)

### Weaknesses - 6 targets not met

- **CO-2** Data Source Diversity: 3 count (target >=4 source types)
- **CO-3** Temporal Coverage: 1 years (target >=3 years)
- **AD-1** Insight Density: 0 per_page (target >=3 per page)
- **AD-2** Cross-Source Synthesis: 0 count (target >=5 per report)
- **AD-3** Quantitative Reasoning: 0 count (target >=10 original calculations)
- **AB-5** Latency: 418.4 seconds (target <5 minutes for a single-company analysis)

### Measured without a threshold

- **CS-1** Logical Flow: 2 rubric_1_5 (target rubric 1-5 (source gives no threshold))
- **CS-3** Executive Summary Quality: 2 rubric_1_5 (target rubric (source gives no threshold))
- **AB-3** Planning Quality: 5 rubric_1_5 (target qualitative (source gives no threshold))

### Not computed - 2

- **FA-3** Temporal Accuracy: no statement or table states a period, so there is nothing to check
- **AD-4** Forward-Looking Analysis: the template has no forward-looking section and the report has none

### Judge

9 judged results from gemini/gemini-3.5-flash-lite, groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b.

### Benchmark

Gold summary for MSFT: **NOT_AUTHORED**.
- **BM-1** Gold fact coverage: the gold summary for MSFT is NOT AUTHORED: a person writes it from the company's filings (evaluation/benchmarks/README.md)
- **BM-2** Numeric agreement with gold: the gold summary for MSFT is NOT AUTHORED: a person writes it from the company's filings (evaluation/benchmarks/README.md)
- **BM-3** Required-theme overlap: the gold summary for MSFT is NOT AUTHORED: a person writes it from the company's filings (evaluation/benchmarks/README.md)
- **BM-4** Gold risk-factor coverage: the gold summary for MSFT is NOT AUTHORED: a person writes it from the company's filings (evaluation/benchmarks/README.md)
- **BM-5** Pairwise preference vs gold: the gold summary for MSFT is NOT AUTHORED: a person writes it from the company's filings (evaluation/benchmarks/README.md)

### Attribution

Most cited evidence comes from `sec_filing_search` (7 of 14 cited records); 20 verified claims in all.
