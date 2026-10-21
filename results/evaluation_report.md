# Evaluation report

5 challenge evaluation(s), generated from their `metrics.json` files; every finding below is read from that data.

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

## Challenge 3 (version final)

Mode: **live**; session `ses_a703497570a8`; 58 claims, 210 evidence records, 13 tool calls.
Matrix points 64.6457 of 75; research quality 0.834; **provisional** (a metric is missing).

### Strengths - 12 targets met

- **FA-1** Numerical Accuracy Rate: 1 ratio (target >98%)
- **FA-4** Entity Accuracy: 1 ratio (target 100%)
- **FA-5** Hallucination Rate: 0 count (target 0)
- **CO-1** Section Coverage: 1 ratio (target 100%)
- **CO-2** Data Source Diversity: 5 count (target >=4 source types)
- **CO-3** Temporal Coverage: 5 years (target >=3 years)
- **CO-4** Risk Factor Coverage vs 10-K: 1 ratio (target >=80%)
- **AD-3** Quantitative Reasoning: 35 count (target >=10 original calculations)
- **AD-4** Forward-Looking Analysis: 2 count (target >=2 forward-looking sections)
- **CS-2** Internal Consistency: 0 count (target 0 contradictions)
- **AB-1** Tool Efficiency: 0.9231 ratio (target >=70%)
- **AB-2** Error Recovery Rate: 1 ratio (target >=90%)

### Weaknesses - 6 targets not met

- **FA-2** Citation Accuracy: 0.8925 ratio (target 100%)
- **FA-3** Temporal Accuracy: 0.8462 ratio (target 100%)
- **AD-2** Cross-Source Synthesis: 2 count (target >=5 per report)
- **CS-4** Professional Formatting: 0.8333 ratio (target template + length (source gives no numeric threshold))
- **AB-4** Memory Utilization: 0 ratio (target >=0.3)
- **AB-5** Latency: 1494 seconds (target <5 minutes for a single-company analysis)

### Measured without a threshold

- **AB-3** Planning Quality: 3 rubric_1_5 (target qualitative (source gives no threshold))

### Not computed - 3

- **AD-1** Insight Density: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model failed: openai/gpt-oss-20b: groq transport error: ConnectError.; qwen/qwen3.8-27b: groq transport error: ConnectError.; gemini-3.5-fla…
- **CS-1** Logical Flow: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model failed: openai/gpt-oss-20b: groq transport error: ConnectError.; qwen/qwen3.8-27b: groq transport error: ConnectError.; gemini-3.5-fla…
- **CS-3** Executive Summary Quality: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model failed: openai/gpt-oss-20b: groq transport error: ConnectError.; qwen/qwen3.8-27b: groq transport error: ConnectError.; gemini-3.5-fla…

### Judge

9 judged results from groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b.

### Benchmark

Gold summary for TSLA: **AUTHORED**.
- **BM-1** Gold fact coverage: 0.8 ratio
- **BM-2** Numeric agreement with gold: 1 ratio
- **BM-3** Required-theme overlap: 0.75 ratio
- **BM-4** Gold risk-factor coverage: 0.5 ratio
- **BM-5** Pairwise preference vs gold: 0 of 4 pairwise samples were valid (at least 2, in both orders, are needed): sample 0: every judge model failed: openai/gpt-oss-20b: groq rate limit or quota e…

### Attribution

Most cited evidence comes from `financial_data_api` (59 of 93 cited records); 58 verified claims in all.

## Challenge 4 (version final)

Mode: **live**; session `ses_395fec93feec`; 55 claims, 62 evidence records, 9 tool calls.
Matrix points 77.6493 of 100; research quality 0.805; **provisional** (a metric is missing).

### Strengths - 10 targets met

- **FA-1** Numerical Accuracy Rate: 1 ratio (target >98%)
- **FA-2** Citation Accuracy: 1 ratio (target 100%)
- **FA-3** Temporal Accuracy: 1 ratio (target 100%)
- **FA-5** Hallucination Rate: 0 count (target 0)
- **CO-1** Section Coverage: 1 ratio (target 100%)
- **CO-3** Temporal Coverage: 3 years (target >=3 years)
- **AD-3** Quantitative Reasoning: 12 count (target >=10 original calculations)
- **CS-2** Internal Consistency: 0 count (target 0 contradictions)
- **AB-2** Error Recovery Rate: 1 ratio (target >=90%)
- **AB-4** Memory Utilization: 0.6667 ratio (target >=0.3)

### Weaknesses - 8 targets not met

- **FA-4** Entity Accuracy: 0.6389 ratio (target 100%)
- **CO-2** Data Source Diversity: 3 count (target >=4 source types)
- **AD-1** Insight Density: 0.1113 per_page (target >=3 per page)
- **AD-2** Cross-Source Synthesis: 0 count (target >=5 per report)
- **AD-4** Forward-Looking Analysis: 1 count (target >=2 forward-looking sections)
- **CS-4** Professional Formatting: 0.8333 ratio (target template + length (source gives no numeric threshold))
- **AB-1** Tool Efficiency: 0.6667 ratio (target >=70%)
- **AB-5** Latency: 319 seconds (target <5 minutes for a single-company analysis)

### Measured without a threshold

- **CS-1** Logical Flow: 3 rubric_1_5 (target rubric 1-5 (source gives no threshold))
- **CS-3** Executive Summary Quality: 1 rubric_1_5 (target rubric (source gives no threshold))
- **AB-3** Planning Quality: 4 rubric_1_5 (target qualitative (source gives no threshold))

### Not computed - 1

- **CO-4** Risk Factor Coverage vs 10-K: no 10-K risk-factor text was retrieved, so there is nothing to compare with

### Judge

9 judged results from gemini/gemini-3.5-flash-lite, groq/openai/gpt-oss-20b, groq/qwen/qwen3.8-27b.

### Benchmark

Gold summary for MSFT: **AUTHORED**.
- **BM-1** Gold fact coverage: 0 ratio
- **BM-2** Numeric agreement with gold: the report states none of the gold facts: nothing to compare
- **BM-3** Required-theme overlap: 0.75 ratio
- **BM-4** Gold risk-factor coverage: 0 ratio
- **BM-5** Pairwise preference vs gold: 3 rubric_1_5

### Attribution

Most cited evidence comes from `company_profile` (33 of 54 cited records); 55 verified claims in all.

## Challenge 5 (version final)

Mode: **live**; session `ses_2fecb7bb9e96`; 52 claims, 85 evidence records, 18 tool calls.
Matrix points 82.4588 of 100; research quality 0.855; **provisional** (a metric is missing).

### Strengths - 13 targets met

- **FA-1** Numerical Accuracy Rate: 1 ratio (target >98%)
- **FA-3** Temporal Accuracy: 1 ratio (target 100%)
- **FA-4** Entity Accuracy: 1 ratio (target 100%)
- **FA-5** Hallucination Rate: 0 count (target 0)
- **CO-1** Section Coverage: 1 ratio (target 100%)
- **CO-2** Data Source Diversity: 4 count (target >=4 source types)
- **CO-3** Temporal Coverage: 3 years (target >=3 years)
- **AD-3** Quantitative Reasoning: 21 count (target >=10 original calculations)
- **AD-4** Forward-Looking Analysis: 2 count (target >=2 forward-looking sections)
- **CS-2** Internal Consistency: 0 count (target 0 contradictions)
- **CS-4** Professional Formatting: 1 ratio (target template + length (source gives no numeric threshold))
- **AB-1** Tool Efficiency: 0.8889 ratio (target >=70%)
- **AB-4** Memory Utilization: 0.7 ratio (target >=0.3)

### Weaknesses - 4 targets not met

- **FA-2** Citation Accuracy: 0.8442 ratio (target 100%)
- **AD-2** Cross-Source Synthesis: 0 count (target >=5 per report)
- **AB-2** Error Recovery Rate: 0 ratio (target >=90%)
- **AB-5** Latency: 969.3 seconds (target <5 minutes for a single-company analysis)

### Measured without a threshold

- **AB-3** Planning Quality: 5 rubric_1_5 (target qualitative (source gives no threshold))

### Not computed - 4

- **CO-4** Risk Factor Coverage vs 10-K: no 10-K risk-factor text was retrieved, so there is nothing to compare with
- **AD-1** Insight Density: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model failed: openai/gpt-oss-20b: groq rate limit or quota exceeded: Rate limit reached for model `openai/gpt-oss-20b` in organization `org_…
- **CS-1** Logical Flow: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model failed: openai/gpt-oss-20b: groq rate limit or quota exceeded: Rate limit reached for model `openai/gpt-oss-20b` in organization `org_…
- **CS-3** Executive Summary Quality: 0 of 3 judge samples were valid (at least 2 are needed): sample 0: every judge model failed: openai/gpt-oss-20b: groq rate limit or quota exceeded: Rate limit reached for model `openai/gpt-oss-20b` in organization `org_…

### Judge

9 judged results from groq/qwen/qwen3.8-27b.

### Benchmark

Gold summary for the company: **NO_GOLD**.
- **BM-1** Gold fact coverage: no gold summary exists for the run's companies (PLTR); summaries exist for AAPL, MSFT, TSLA
- **BM-2** Numeric agreement with gold: no gold summary exists for the run's companies (PLTR); summaries exist for AAPL, MSFT, TSLA
- **BM-3** Required-theme overlap: no gold summary exists for the run's companies (PLTR); summaries exist for AAPL, MSFT, TSLA
- **BM-4** Gold risk-factor coverage: no gold summary exists for the run's companies (PLTR); summaries exist for AAPL, MSFT, TSLA
- **BM-5** Pairwise preference vs gold: no gold summary exists for the run's companies (PLTR); summaries exist for AAPL, MSFT, TSLA

### Attribution

Most cited evidence comes from `peer_comparison` (32 of 77 cited records); 52 verified claims in all.

## Across challenges

- AB-5: target not met in 5 of 5 challenges
- AD-2: target not met in 5 of 5 challenges
- AB-4: target not met in 3 of 5 challenges
- AD-1: target not met in 3 of 5 challenges
- CO-2: target not met in 3 of 5 challenges
- FA-3: target not met in 3 of 5 challenges
- AB-1: target not met in 2 of 5 challenges
- AD-4: target not met in 2 of 5 challenges
- CS-4: target not met in 2 of 5 challenges
- FA-2: target not met in 2 of 5 challenges
- AB-2: target not met in 1 of 5 challenges
- CO-3: target not met in 1 of 5 challenges
- FA-4: target not met in 1 of 5 challenges
