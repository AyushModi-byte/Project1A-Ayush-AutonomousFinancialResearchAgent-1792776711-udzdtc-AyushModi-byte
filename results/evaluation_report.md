# Evaluation report

2 challenge evaluation(s), generated from their `metrics.json` files; every finding below is read from that data.

## Challenge 1 (version final)

Mode: **live**; session `ses_6a1b3664e674`; 19 claims, 126 evidence records, 7 tool calls.
Matrix points 41.2989 of 50; research quality 0.784; **provisional** (a metric is missing).

### Strengths - 10 targets met

- **FA-1** Numerical Accuracy Rate: 1 ratio (target >98%)
- **FA-2** Citation Accuracy: 1 ratio (target 100%)
- **FA-4** Entity Accuracy: 1 ratio (target 100%)
- **FA-5** Hallucination Rate: 0 count (target 0)
- **CO-1** Section Coverage: 1 ratio (target 100%)
- **CO-3** Temporal Coverage: 3 years (target >=3 years)
- **AD-3** Quantitative Reasoning: 10 count (target >=10 original calculations)
- **CS-2** Internal Consistency: 0 count (target 0 contradictions)
- **CS-4** Professional Formatting: 1 ratio (target template + length (source gives no numeric threshold))
- **AB-2** Error Recovery Rate: 1 ratio (target >=90%)

### Weaknesses - 7 targets not met

- **FA-3** Temporal Accuracy: 0.8889 ratio (target 100%)
- **CO-2** Data Source Diversity: 3 count (target >=4 source types)
- **AD-1** Insight Density: 0.6321 per_page (target >=3 per page)
- **AD-2** Cross-Source Synthesis: 0 count (target >=5 per report)
- **AB-1** Tool Efficiency: 0.5714 ratio (target >=70%)
- **AB-4** Memory Utilization: 0 ratio (target >=0.3)
- **AB-5** Latency: 812.8 seconds (target <5 minutes for a single-company analysis)

### Measured without a threshold

- **CS-1** Logical Flow: 4 rubric_1_5 (target rubric 1-5 (source gives no threshold))
- **CS-3** Executive Summary Quality: 2 rubric_1_5 (target rubric (source gives no threshold))
- **AB-3** Planning Quality: 5 rubric_1_5 (target qualitative (source gives no threshold))

### Not computed - 2

- **CO-4** Risk Factor Coverage vs 10-K: no 10-K risk-factor text was retrieved, so there is nothing to compare with
- **AD-4** Forward-Looking Analysis: the template has no forward-looking section and the report has none

### Judge

9 judged results from gemini/gemini-3.5-flash-lite, groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b.

### Benchmark

Gold summary for MSFT: **AUTHORED**.
- **BM-1** Gold fact coverage: 1 ratio
- **BM-2** Numeric agreement with gold: 1 ratio
- **BM-3** Required-theme overlap: 0.75 ratio
- **BM-4** Gold risk-factor coverage: 0 ratio
- **BM-5** Pairwise preference vs gold: 5 rubric_1_5

### Attribution

Most cited evidence comes from `company_profile` (21 of 41 cited records); 19 verified claims in all.

## Challenge 2 (version final)

Mode: **live**; session `ses_594667700121`; 18 claims, 66 evidence records, 10 tool calls.
Matrix points 50.3335 of 70; research quality 0.703; **provisional** (a metric is missing).

### Strengths - 10 targets met

- **FA-1** Numerical Accuracy Rate: 1 ratio (target >98%)
- **FA-2** Citation Accuracy: 1 ratio (target 100%)
- **FA-4** Entity Accuracy: 1 ratio (target 100%)
- **FA-5** Hallucination Rate: 0 count (target 0)
- **CO-1** Section Coverage: 1 ratio (target 100%)
- **AD-3** Quantitative Reasoning: 12 count (target >=10 original calculations)
- **CS-2** Internal Consistency: 0 count (target 0 contradictions)
- **CS-4** Professional Formatting: 1 ratio (target template + length (source gives no numeric threshold))
- **AB-1** Tool Efficiency: 0.8 ratio (target >=70%)
- **AB-2** Error Recovery Rate: 1 ratio (target >=90%)

### Weaknesses - 8 targets not met

- **FA-3** Temporal Accuracy: 0.5 ratio (target 100%)
- **CO-2** Data Source Diversity: 3 count (target >=4 source types)
- **CO-3** Temporal Coverage: 2 years (target >=3 years)
- **AD-1** Insight Density: 0 per_page (target >=3 per page)
- **AD-2** Cross-Source Synthesis: 0 count (target >=5 per report)
- **AD-4** Forward-Looking Analysis: 0 count (target >=2 forward-looking sections)
- **AB-4** Memory Utilization: 0 ratio (target >=0.3)
- **AB-5** Latency: 553.8 seconds (target <5 minutes for a single-company analysis)

### Measured without a threshold

- **CS-1** Logical Flow: 3 rubric_1_5 (target rubric 1-5 (source gives no threshold))
- **CS-3** Executive Summary Quality: 1 rubric_1_5 (target rubric (source gives no threshold))
- **AB-3** Planning Quality: 4 rubric_1_5 (target qualitative (source gives no threshold))

### Not computed - 1

- **CO-4** Risk Factor Coverage vs 10-K: no 10-K risk-factor text was retrieved, so there is nothing to compare with

### Judge

9 judged results from gemini/gemini-3.5-flash-lite, groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b.

### Benchmark

Gold summary for AAPL: **AUTHORED**.
- **BM-1** Gold fact coverage: 0 ratio
- **BM-2** Numeric agreement with gold: the report states none of the gold facts: nothing to compare
- **BM-3** Required-theme overlap: 0.5 ratio
- **BM-4** Gold risk-factor coverage: 0 ratio
- **BM-5** Pairwise preference vs gold: 4.5 rubric_1_5

### Attribution

Most cited evidence comes from `web_search` (10 of 18 cited records); 18 verified claims in all.

## Across challenges

- AB-4: target not met in 2 of 2 challenges
- AB-5: target not met in 2 of 2 challenges
- AD-1: target not met in 2 of 2 challenges
- AD-2: target not met in 2 of 2 challenges
- CO-2: target not met in 2 of 2 challenges
- FA-3: target not met in 2 of 2 challenges
- AB-1: target not met in 1 of 2 challenges
- AD-4: target not met in 1 of 2 challenges
- CO-3: target not met in 1 of 2 challenges
