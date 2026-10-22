# Token usage analysis

Read from 9 saved run states (`results/challenge_*.state.json`): the eight challenge runs and the seeded Challenge 7 run. Tokens are what the router billed per node against a per-run allowance of 120,000. The input/output split is zero in these records (only the billed total was kept), so no split is reported. Only nodes that call a language model have an entry; the verifier, synthesizer and drafter run locally and spend none.

## Tokens per challenge and node

| run | executor | gap_checker | planner | query_analyzer | total | of allowance | tool calls | tokens/call |
|---|---|---|---|---|---|---|---|---|
| challenge_1 | 43,623 | 427 | 0 | 687 | 44,737 | 37% | 7 | 6,391 |
| challenge_2 | 46,655 | 435 | 2,773 | 721 | 50,584 | 42% | 10 | 5,058 |
| challenge_3 | 82,609 | 387 | 3,775 | 672 | 87,443 | 73% | 13 | 6,726 |
| challenge_4 | 56,253 | 465 | 10,073 | 797 | 67,588 | 56% | 9 | 7,510 |
| challenge_5 | 111,743 | 965 | 0 | 721 | 113,429 | 95% | 18 | 6,302 |
| challenge_6 | 92,494 | 539 | 7,345 | 672 | 101,050 | 84% | 15 | 6,737 |
| challenge_7 | 11,284 | 539 | 0 | 705 | 12,528 | 10% | 20 | 626 |
| challenge_7_seeded | 7,381 | 545 | 5,118 | 698 | 13,742 | 11% | 25 | 550 |
| challenge_8 | 59,430 | 737 | 3,689 | 712 | 64,568 | 54% | 8 | 8,071 |

## Share of all tokens by node

| node | tokens | share |
|---|---|---|
| executor | 511,472 | 92.0% |
| planner | 32,773 | 5.9% |
| query_analyzer | 6,385 | 1.1% |
| gap_checker | 5,039 | 0.9% |

## Findings (computed from the table above)

- The `executor` node spends 92.0% of all tokens; it is the one a token optimisation has to start with.
- The largest run is `challenge_5` at 113,429 tokens (95% of the allowance); the mean run is 61,741 (51%).
- 5 of 9 runs used more than half of the allowance.

## Time per node (seconds)

| run | corrector | disambiguator | drafter | evaluator | evidence_normalizer | executor | gap_checker | intake | memory_recall | memory_writer | plan_validator | planner | query_analyzer | reporter | step_selector | synthesizer | temporal_recheck | verifier |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| challenge_1 | 0.0 | 0.0 | 0.2 | 0.0 | 0.0 | 156.5 | 2.0 | 0.1 | 5.6 | 2.9 | 0.0 | 581.3 | 3.1 | 6.8 | 0.0 | 52.5 | 0.0 | 4.4 |
| challenge_2 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 431.2 | 6.6 | 0.0 | 4.0 | 2.0 | 0.0 | 23.9 | 4.8 | 0.1 | 0.0 | 75.5 | 1.1 | 6.4 |
| challenge_3 | 0.0 | 0.0 | 0.1 | 0.0 | 0.0 | 270.3 | 0.9 | 0.0 | 1.0 | 6.8 | 0.0 | 4.2 | 2.0 | 2.4 | 0.0 | 27.6 | 0.0 | 1185.5 |
| challenge_4 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 108.2 | 4.4 | 0.0 | 7.3 | 5.1 | 0.0 | 159.8 | 9.4 | 4.5 | 0.0 | 22.6 | 0.0 | 3.0 |
| challenge_5 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 486.5 | 14.7 | 0.0 | 2.5 | 8.3 | 0.0 | 100.5 | 5.5 | 0.1 | 0.0 | 199.3 | 84.3 | 75.4 |
| challenge_6 | 0.0 | 0.0 | 0.1 | 0.0 | 0.0 | 135.5 | 1.5 | 0.0 | 0.0 | 2.8 | 0.0 | 11.2 | 1.7 | 0.1 | 0.0 | 46.0 | 0.0 | 43.2 |
| challenge_7 | 0.0 | 0.0 | 0.1 | 0.0 | 0.0 | 52.8 | 1.2 | 0.0 | 6.5 | 2.7 | 0.0 | 146.7 | 8.2 | 0.1 | 0.0 | 43.1 | 0.0 | 216.8 |
| challenge_7_seeded | 0.0 | 0.0 | 0.9 | 0.1 | 0.0 | 37.7 | 12.8 | 0.0 | 19.3 | 30.2 | 0.0 | 146.3 | 11.8 | 2.5 | 0.0 | 76.1 | 0.0 | 1539.6 |
| challenge_8 | 0.0 | 0.0 | 0.9 | 0.0 | 0.0 | 1187.6 | 10.4 | 0.0 | 17.3 | 2.7 | 0.0 | 44.2 | 23.2 | 14.8 | 0.0 | 227.8 | 0.0 | 7.2 |

The `verifier` node takes 37% of all measured node time across these runs. Node time includes waiting on providers and rate limits; it is wall-clock, not compute.
