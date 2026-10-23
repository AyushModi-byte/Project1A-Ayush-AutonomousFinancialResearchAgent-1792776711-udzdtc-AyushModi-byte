# Evaluation report v2 (P51)

Before: `results/_c1run12`. After: `results/_p51_c1`. Both are live Challenge 1 runs; the metrics are the 22 of `evaluation/metric_specs.yaml` as the runner computed them, with no definition or threshold changed.

## Run shape and cost

| what | before | after |
|---|---|---|
| plan steps / tool calls / executor turns | 4 / 9 / 11 | 8 / 10 / 18 |
| planner tokens (0 = template plan, no model call) | 0 | 4,983 |
| executor tokens | 43,623 | 26,396 |
| executor tokens per turn | 3,966 | 1,466 |
| all billed tokens | 44,737 | 32,101 |
| claims drafted / surviving verification | 19 / 19 | 39 / 39 |
| verification passes | 1 | 1 |
| verifier node time (s) | 4.4 | 64.4 |

The runs differ in more than the code: the plan is model-written in one and a template in the other (rows 1 and 2), memory held more runs by the second, and the providers answered on different days. The per-turn row is the fairest single comparison; the totals are not like for like.

## Metrics

| metric | before | after | change |
|---|---|---|---|
| AB-1 | 0.571 | 0.7 | +0.129 |
| AB-2 | 1 | 1 |  |
| AB-3 | 5 | n/a | not evaluable on one side |
| AB-4 | 0 | 0 |  |
| AB-5 | 812.766 | 753.65 | -59.116 |
| AD-1 | 0.632 | n/a | not evaluable on one side |
| AD-2 | 0 | 0 |  |
| AD-3 | 10 | 14 | +4.000 |
| AD-4 | n/a | 1 | not evaluable on one side |
| CO-1 | 1 | 1 |  |
| CO-2 | 3 | 4 | +1.000 |
| CO-3 | 3 | 3 |  |
| CO-4 | n/a | 1 | not evaluable on one side |
| CS-1 | 4 | n/a | not evaluable on one side |
| CS-2 | 0 | 0 |  |
| CS-3 | 2 | n/a | not evaluable on one side |
| CS-4 | 1 | 0.833 | -0.167 |
| FA-1 | 1 | 1 |  |
| FA-2 | 1 | 1 |  |
| FA-3 | 0.889 | 1 | +0.111 |
| FA-4 | 1 | 1 |  |
| FA-5 | 0 | 0 |  |

A blank change means identical values. `n/a` means the metric could not be evaluated for that run (for example a section the plan did not produce).

