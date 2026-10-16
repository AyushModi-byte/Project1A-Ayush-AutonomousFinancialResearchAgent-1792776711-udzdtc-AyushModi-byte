# Evaluation framework (P38)

`evaluation/` defines how a run is measured and scored, as data, and ships the runner. The metric
**engines** are not here yet: the automated ones arrive in P39 and the judge in P40. Until then every metric is
reported as *pending* with the prompt that delivers it (ADR-124, TD-202).

## 1. The 22 metrics (`evaluation/metric_specs.yaml`)

One entry per source metric (A5.2): FA-1..5, CO-1..4, AD-1..4, CS-1..4, AB-1..5. Each has an id, name, category,
**kind** (auto, judge or auto+judge, PRD §62), the source's **definition**, a **formula**, the recorded
**inputs**, the **calculation** step by step, **unit**, **expected range**, the source's **target**
(comparator, value, text), an **attainment** rule, the **edge cases** that give `None`, **limitations**, where it
is **implemented** (P39 or P40), the **test strategy**, the **source** page, and an optional **correction**.
`evaluation/specs.py` refuses a file that misses a metric, repeats one, omits a field, reverses a range,
puts a judge metric anywhere but P40, or carries an attainment rule the scorer cannot apply.

**Targets** are the source's own. ">98%" (FA-1) and "<5 minutes" (AB-5) are strict; the others are "at least".
CS-1, CS-3 and AB-3 are rubric scores with no threshold, so `met_target` is `None` for them.

**Corrections.** Where a source formula contradicts its own definition the definition is implemented and the
audit entry is named in the specification (PRD §63). AB-4 is `memory_hits / total_external_api_calls` (ERROR_LOG.md
E1), never the product the source's note states; the loader refuses a specification that says otherwise, and a
test compares it with `config/error_audit_corrections.yaml`.

**Edge cases.** A zero denominator or nothing to measure is `None` with a reason (`MetricResult.reason_if_none`),
never a silent 0 or 1: AB-1 with no tool call, AB-2 with no error, AB-4 with no external call, FA-1 with no numeric
claim. FA-5 with no claim is a real 0 and is reported with the claim count.

## 2. Scoring (`evaluation/scoring.yaml`, `scoring.py`)

* **The matrix** (source B3.1): points per challenge and dimension, with the source's totals (rows 50, 70, 75,
  100, 100, 85, 110, 110; columns 205, 165, 190, 140; grand total 700) re-added by the loader. The source says
  "five dimensions"; the matrix has four plus a Total column (ERROR_LOG.md R2), and the four are used.
* **Attainment.** A value becomes 0-1 credit by the metric's rule: `at_least` (value / target, capped),
  `at_most_zero` (1 - value / limit), `at_most` (1 if within, else target / value), `rubric` ((v - min) / (max - min)).
  These are our policy (TD-201).
* **Dimension points** = the challenge's points x the weighted mean attainment of the metrics feeding it. Which
  metrics feed which dimension, and which board member reads which dimension, is configurable and ours (TD-201):
  accuracy <- FA-1..5, CS-2; completeness <- CO-1..4, CS-4; insight <- AD-1..4, CS-1, CS-3; architecture <- AB-1..5.
* **Research quality** (source B1.2): the board's weights, 40 accuracy hawk (accuracy), 35 insight hunter (insight
  and completeness), 25 systems thinker (architecture), applied to the pooled attainments.
* **No silent zero.** A metric with no value is left out of the mean and named in `missing`; the dimension, the
  total and the quality score are marked provisional; a dimension with no value has no score at all.

## 3. Badges (`badges.py`; source B3.2)

| Badge | Rule here |
|---|---|
| Zero Hallucination | FA-5 is 0 in all 8 challenges |
| Memory Master | Challenge 7 meets the AB-4 and AD-2 targets |
| Resilience | Challenge 8 quality exceeds 80 % of Challenge 1 quality (strictly; provisional quality is not used) |
| Insight Generator | any challenge earns full marks in the insight dimension (complete, not provisional) |
| Full Stack | all 12 tools returned data in at least one challenge |

Each outcome is `awarded`, `not_awarded` or `not_evaluable` with the reason. Missing data is never an award and never
a silent no; a certain failure (a hallucination in one challenge) decides the badge even when other challenges
are missing. How the qualitative sentences were made measurable is in each rule's `basis` (TD-201).

## 4. The runner (`evaluation/run_eval.py`)

```bash
python -m evaluation.run_eval results/runs/challenge_1_offline_replay --challenge 1
```

It reads `report.md`, `state.json` and `trace.jsonl` of a finished run (P37), asks each metric's injected
engine for a `MetricResult`, and writes `metrics.json` and `metrics.md` (to `--out`, default the run directory).
The runner checks every result: it must be for the metric asked, a value outside the expected range is refused
(`None` with the reason), the target and `met_target` come from the specification, and an engine that raises is
`not_available` with its error. With no engine a metric is `pending` and carries the prompt that delivers it.
Without `--challenge` no matrix score is made. The markdown opens with the run's mode: a replay says it measures
recorded data.

## 5. What exists and what does not

Exists: the specification of all 22, the matrix, the board, the badges, the runner and its outputs, and tests
(`tests/unit/test_eval_*.py`, `tests/e2e/test_evaluation_runner.py`). Not yet: the automated engines (P39), the
judge (P40), the benchmark comparison, dashboard and attribution (P41), and the `evaluator` graph node (TD-137,
TD-203). On the Challenge 1 replay every metric is pending, the score has no points, and the report says so.
