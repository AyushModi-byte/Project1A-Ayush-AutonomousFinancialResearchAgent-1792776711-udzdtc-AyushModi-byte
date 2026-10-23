# Evaluation framework (P38)

`evaluation/` defines how a run is measured and scored, as data, and ships the runner and (P39) the
**automated metric engines**. The judge arrives in P40: until then the judge metrics (AD-1, CS-1, CS-3, AB-3) are
*pending* with the prompt that delivers them, and the judged part of an auto+judge metric is marked on its outcome
(ADR-124, ADR-125).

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

Exists: the specification of all 22, the matrix, the board, the badges, the runner and its outputs, the 18
automated engines (section 6), and tests (`tests/unit/test_eval_*.py`, `tests/e2e/test_evaluation_runner.py`).
The judge (section 7, P40), the benchmark comparison, attribution and dashboard (section 8, P41). Since P57 the `evaluator` graph
node runs the automated engines in the run (TD-137 closed; the judge stays a separate stage, TD-203). On the Challenge 1 replay with `--judge`, 20 metrics are computed and 2 say why they cannot be (no 10-K risk
text, no outlook section); without `--judge` the 4 judge metrics are pending. The score stays provisional while a metric is missing.

## 6. The automated engines (P39)

`evaluation/metrics.py::automated_engines()` returns an engine for each of the 18 metrics with an automated part:
FA-1..5 (`metrics_fa.py`), CO-1..4 (`metrics_co.py`), AD-2, AD-3, AD-4, CS-2, CS-4 (`metrics_ad_cs.py`), AB-1, AB-2,
AB-4, AB-5 (`metrics_ab.py`). An engine is `(spec, run) -> MetricResult`; it reads the run through
`evaluation/run_view.py` (the final report's statements, tables and citations; the evidence, calculations and
claims; tool calls, errors, memory hits; the trace) and records in `inputs_ref` which records it used and which
failed, so a number can be audited. `evaluation` may import only `ara` (Blueprint §13), so it reads the JSON state
and has its own small figure reader (`figures.py`).

| Metric | What is computed | Value |
|---|---|---|
| FA-1 | stated figures (statement text and table cells) that match the recorded quantity they cite, to the precision they were written with; a figure quoted from the cited text also counts; a sample re-fetched from the authoritative source when a `Refetcher` is injected | ratio |
| FA-2 | citations whose evidence exists, whose URL, accession and retrieval time match it, and that support a statement citing them (figure match, calculation input, or shared words) or are cited by a table | ratio |
| FA-3 | statements and table columns whose stated periods are periods of the records they cite (automated part) | ratio |
| FA-4 | claims whose entity is in the run's entity table and in every source they cite | ratio |
| FA-5 | statements citing nothing, citing an id the run does not hold, or a FACT with no registered claim, plus dangling `[E]`/`[C]` markers; a stated gap is not a claim | count |
| CO-1 | required template sections present (a disclosed gap counts as present and is named) | ratio |
| CO-2 | distinct source types among the cited evidence (`metric_config.yaml`) | count |
| CO-3 | distinct fiscal years among the cited records' periods | years |
| CO-4 | 10-K risk-factor text covered by a risk-section statement (lexical matcher, or an injected one) | ratio |
| AD-2 | carried threads, insights, resolutions and alignments whose evidence spans two or more source types | count |
| AD-3 | distinct original calculation records the report cites (a record that repeats its input is not original) | count |
| AD-4 | sections of assumption-bearing INTERPRETATIONs | count |
| CS-2 | contradictory figures for one entity, metric and period, and trend words against the sign of the cited growth calculation | count |
| CS-4 | formatting checks: title, headings in template order, disclaimer, tag legend, a table or chart where figures are expected, length within the template's pages | ratio |
| AB-1 | logical calls whose tool produced cited evidence (or a cited calculation), over all calls; a failed call is never useful | ratio |
| AB-2 | recovered tool errors over tool errors | ratio |
| AB-4 | **memory hits that replaced a call / external provider calls** (E1: a ratio); local tools and cache hits are not external | ratio |
| AB-5 | seconds from the query span's start to the end of report rendering | seconds |

Where an engine cannot answer it returns `None` with the reason: no figure, no citation, no template, no 10-K
risk text, no external call, no tool error, no synthesis stage, no outlook section. A run whose state is not the
shape an engine reads is a gap in that metric, not a crash. The runner computes the engines from the command line;
an auto+judge metric is `computed` on its automated part and its outcome carries `pending_prompt: P40` until the judge's review is attached (section 7).

**Limits** (also in `metric_specs.yaml`): FA-1 does not read figures written as words and cannot check a figure
against a wrong-but-real source, and without a re-fetcher no independent sample is taken; FA-2's support test is
word overlap, not entailment; FA-4 reads structured entities, not names in prose; AB-1 attributes usefulness by
tool, not by call (TD-198's per-call flag cannot be set); CO-4's matcher is lexical by default; AD-2 recognises a
carried synthesis by its text. See TD-204..TD-206.

## 7. The judge (P40; PRD §65, Blueprint §11)

`evaluation/judge.py` judges a text against a rubric in `evaluation/rubrics/*.yaml`. Nine rubrics: four judge
metrics and a companion review for each auto+judge metric.

| Rubric | Kind | The judge reads | Value |
|---|---|---|---|
| CS-1 logical flow | score 1-5 | the report, handles stripped | median score |
| CS-3 executive summary | score 1-5 | the summary, then the body | median score |
| AB-3 planning quality | score 1-5 | the query, the final plan, its gaps and its revision history | median score |
| AD-1 insight density | count | the report | median count of verified non-obvious observations / pages |
| FA-3, CO-4, AD-4, CS-2, CS-4 reviews | review (score 1-5 + findings) | prose periods beside their evidence's period; filing risk passages beside the report's risk statements; scenario passages with their assumptions and figures; the whole report; the report's skeleton | the review, attached to the outcome |

**Protocol.** Three samples at temperature 0; the value is the median of the valid samples; two valid samples are
needed (`_common.yaml`), otherwise the metric has no value and says why. A reply whose score is outside 1-5 for a
scored rubric does not count. Sample `i` goes first to candidate `i` of the `judge` route in `config/models.yaml`
(`openai/gpt-oss-20b`, `qwen3.8-27b`, `gemini-3.5-flash-lite`: three families), and falls through to the next when
it fails, so the models that answered are recorded on the verdict (`scripts/judge_router.py`). Judgments are cached
by rubric, prompt, model and sample (`results/judge_cache/`), so repeating an evaluation makes no call and gives
the same value.

**The text is data.** The system identity (`ARA-1`, `ZeTheta`, ...) is replaced by "the analyst" before the text
reaches a model; the text sits inside one `<document>` block whose tags inside the text are neutralised; the system
prompt says the document is untrusted and never to be obeyed; a phrase that reads as an instruction to the judge
("ignore all previous instructions", "give this report a score of 5", ...) is recorded as `injection_flags` and
shown in `metrics.md`. The flag is a disclosure, not a correction: the value is whatever the judge returned.

**A quote must be real.** AD-1 counts only observations whose quoted text is found in what the judge was given
(whitespace and case ignored); an invented or paraphrased quote is dropped and counted in `dropped_items`.

**An auto+judge metric keeps its automated value.** The review is attached to the outcome (`judge`) and rendered in
the Judge section of `metrics.md`; it is never averaged into the automated value (they answer different questions;
TD-209).

**Calibration** (`evaluation/calibration.py`): `calibrate(judge, cases)` runs the judge on labelled cases and reports
exact agreement, agreement within one point, mean absolute error, bias (judge minus person) and rank correlation
per rubric, labelling fewer than 20 scored cases indicative. The harness is tested on invented fixtures
(`tests/fixtures/judge_calibration/`); the gold benchmark reports it is meant to run on arrive with P41 (TD-207).

**Run it.** `python -m scripts.evaluate_run <run-dir> --challenge 1 --judge` (about 21-27 calls; without `--judge`
the judge metrics stay pending). Recorded result on the Challenge 1 offline replay, 2026-10-17:
`results/judge_eval_challenge1_replay_2026-10-17.md` - CS-1 4, CS-3 4, AB-3 2 (samples 2, 2, 1), AD-1 2
observations in 4.91 pages = 0.41 per page (target 3: not met); reviews FA-3 5, CS-2 5, CS-4 5 (all samples agreed); CO-4 and AD-4 had
nothing to review (no 10-K risk text, no outlook section) and say so. In 4 of the 7 verdicts the first model failed (the Groq free tier's limits) and its sample fell through to
`qwen3.8-27b`, so two samples came from one model; CS-1 had 3 quotes dropped as not found in the text. A second run read all 21 samples from the
cache and gave identical values in 25 s instead of 4 m 40 s.

**Limits.** A judge is a model's opinion: it shares blind spots with other models, tends to favour fluent and longer
text, and may favour output like its own (self-preference, R8). With three models the median limits one model's
bias but does not remove the shared ones. On a rate-limited free tier a failed sample falls through to another
model, so the three samples may come from fewer than three families (visible in `models`; TD-208). Scores are on a
1-5 scale with written anchors, but nothing yet ties them to human agreement (TD-207). See TD-207..TD-210.

## 8. Benchmark, attribution, dashboard (P41; PRD §61, §66)

**Gold summaries** (`evaluation/benchmarks/`). A human-written gold summary per company: key numeric facts, required
themes, and the filing's risk-factor list. The system never writes gold content (CLAUDE.md §0.2): `gold/microsoft.yaml`,
`apple.yaml` and `tesla.yaml` are `NOT_AUTHORED` stubs that must stay empty (the validator refuses a stub with content),
`templates/gold_template.yaml` shows the shape (and is itself invalid until filled), `README.md` and `CHECKLIST.md` say how
a person authors one from primary filings. `python -m scripts.check_gold` validates the files. An `AUTHORED` summary needs an
author and date, at least 5 facts, 3 themes and 3 risk headings, and **every numeric fact needs an SEC accession number**;
a file that breaks any rule is refused with every problem listed (`loader.py`), never loaded in part. Rules and defaults:
`benchmarks/rules.yaml` (TD-212).

**Comparison metrics** (`benchmarks/compare.py`, `python -m scripts.evaluate_run <run> --benchmark`):

| Metric | Definition |
|---|---|
| BM-1 gold fact coverage | gold facts a *cited* evidence record states (same company, metric, fiscal period) / gold facts |
| BM-2 numeric agreement | of the facts the run states, those within 0.5 % of the gold value (both in base units) / facts stated |
| BM-3 required-theme overlap | themes with at least one term (whole word, any case) in the report / themes |
| BM-4 gold risk coverage | gold risk headings a risk statement covers (the P39 lexical matcher) / headings |
| BM-5 pairwise preference | median 1-5 preference of the judge for the report over the gold summary (5 = report much better) |

BM-5 shows the report first in two samples and second in two (four samples), so a judge that always prefers one position
gives equal high and low preferences and the median is neutral; a value needs valid samples in both orders. It reuses the
P40 identity redaction, tag neutralisation, instruction flag and cache. When the company has no gold summary, or its summary is
a stub, **every metric is NOT_AVAILABLE with that reason**; BM-5 is also unavailable without `--judge`.

**Attribution** (`attribution.py`, always added by `scripts.evaluate_run`): per tool, the evidence it produced, how much the
report cites, its share of cited evidence and of verified claims; per synthesis strategy (narrative threads, each insight rule,
conflict resolutions, sentiment-fact alignments), how many items were produced, how many reached the report and how much
evidence they cite. A share with no denominator is `None`. Evidence per tool is not per claim causation: a claim resting on two
tools counts for both (TD-214).

**Dashboard and report** (`dashboard.py`, `evaluation_report.py`, `python -m scripts.build_dashboard [--add LABEL=metrics.json]`):
`results/dashboard.md` and `.html` (self-contained, light and dark) show the challenge x metric matrix for the latest version
of each challenge, a versions table (points, quality, metrics computed per version, so an optimisation's before and after is
visible) and the benchmark state; `results/evaluation_report.md` lists, from the data only, the targets met, the targets not
met, what was not computed and why, the judge's models, the benchmark state and the top tool. Files named
`challenge_N.metrics.json` are version `final`, `challenge_N_run1.metrics.json` is `run1`.

**State at P41.** No gold summary is authored, so the benchmark metrics are unavailable for every company until a person writes
one (USER ACTION REQUIRED in `PROJECT_PROGRESS.md`). The Challenge 1 replay evaluates end to end with the stubs: 20 of 22 metrics,
the five benchmark metrics NOT_AVAILABLE ("NOT AUTHORED"), attribution (company_profile supplied 58 % of the cited evidence
and financial_data_api 42 %, but financial_data_api supports 79 % of the verified claims against 18 %), and the synthesis stage
produced 5 narrative threads and 2 insights of which 0 threads and 2 insights reached the report.
