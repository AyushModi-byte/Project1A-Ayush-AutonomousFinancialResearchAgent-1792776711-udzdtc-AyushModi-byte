# Synthesis (P28 onward)

Synthesis turns normalised [`Evidence`](normalization.md) into findings: it detects where sources
disagree, decides what is a real disagreement and what is only a difference in what was measured,
resolves it, triangulates, aligns sentiment with facts and threads narratives (PRD §33). This page
documents the stages that exist. **P28 built detection; resolution (P29), triangulation and
sentiment alignment (P30) and narrative threading (P30) have not been built**, and the
`synthesizer` graph node says so in every run (TD-133).

## Detection

`synthesis/engine.py` (`ConflictEngine`) takes the run's evidence and returns a
`DetectionResult`: the `Conflict` records, the comparability findings, and counts of what was and
was not examined. It decides *whether* sources conflict and *what might explain it*. It never says
which value is right and never averages (PRD §33, §38).

### The order of the checks (Blueprint §8 step 1 comes first)

1. **Group** numeric evidence by (entity, metric, period label), PRD §35. A group with one record
   is a missing period or a single source: counted (`single_record_groups`), never a conflict.
   A record with no entity or metric cannot be grouped; it is counted in `notes`, not compared.
2. **Comparability** (`conflict_groups.py`). Within a group, records are split into buckets that
   measure the same thing. A pair that differs in any of the following is a
   `ComparabilityFinding`, with the reason in words, and both values are kept, labelled:

   | Differs in | Finding | Example |
   |---|---|---|
   | period convention or length | `period` | a calendar Q1 and an October-September fiscal Q1 |
   | unit | `unit` | a ratio and a dollar amount |
   | currency | `currency` | USD beside EUR (nothing converts without a dated rate) |
   | scope | `scope` | consolidated revenue and Data Center revenue (`None` = consolidated) |
   | accounting basis | `basis` | GAAP and non-GAAP EPS |

   A scope or basis finding is only reported when the values actually differ. A record with the
   basis *unstated* joins the only explicit basis present (and a disagreement then lists
   *definition* as a candidate cause); with both bases present it stays apart.
3. **Tolerance** (`conflict_values.py`, `engine.py`). Every pair in a bucket is compared, not only
   neighbours. The difference is `|value - reference| / |reference|` in exact `Decimal`, over the
   canonical quantity form. The **reference** is the better-tier record (the audited 10-K value
   when there is one: "per audited value", PRD §35); between equal tiers it is the larger
   magnitude, so the answer does not depend on arrival order. A difference above `tolerance`
   (default **1%**) is a conflict; above `flag_threshold` (default **5%**, source A4.3, ledger A-27)
   it is also *flagged*. They are two numbers because they answer two questions (is it a
   disagreement? does it need review?). T04's provider reconciliation uses the same two values and a
   test holds them equal.
4. **Rounding.** The tolerance widens to the rounding the printed figures allow. `$60.9 billion`
   is anywhere in 60.85-60.95 billion, so 61.0 billion does not contradict it; `0.17` beside `0.174`
   is one value to two precisions. Precision comes from the printed form (`as_reported`) or, when
   that is unknown, from the stored decimals; a value stored without decimals says nothing about
   rounding and gets none. The allowance is deliberately generous at low precision: `$1.2 billion`
   and `$1.3 billion` are consistent with one true value, and are not called a conflict.
5. **Causes** (`conflict_causes.py`), in the order of `ConflictCause`, each with the signal behind
   it written in `Conflict.notes`:

   | Candidate | Signal |
   |---|---|
   | `unit_or_scale` | two values a power of ten (100x or more) apart: a margin of 69 beside 0.69 |
   | `definition` | a record whose scope or basis was not stated, beside ones that were |
   | `temporal` | records of one period whose data carry different as-of dates |
   | `restatement` | records filed on different dates (or accessions) with a changed value, or one that supersedes another (PRD §37; XBRL facts carry one value per `filed`) |
   | `true_disagreement` | listed last, and only if no decisive signal (restatement, scale slip) was found |

   These are *candidates*. Choosing among them, and applying the tier rule when none explains the
   gap, is resolution (P29). A restatement that changes a value by less than the tolerance is
   agreement for detection; the `supersedes` link P27 already put on the record carries the
   disclosure.
6. **Stance** (`conflict_stance.py`, qualitative conflicts, PRD §35). Sentiment records have a
   direction from the sign of their score outside a neutral band (`stance.neutral_band`, 0.25).
   Text records (transcripts, releases, news, web pages) go to a `StanceClassifier`, a language
   model used as a proposer (`agent/stance_llm.py`, prompt `stance_classification/v1`). **A stance is
   kept only if its quote occurs verbatim in that record's text**, the evidence id was one the model
   was sent, and the label is defined; otherwise it is refused and counted in `notes`. One positive
   and one negative record within `stance.window_days` (14, inclusive) are a stance `Conflict`
   (`kind=stance`, a `topic` instead of a period). Months apart is a change of mind, not a
   disagreement. With no classifier wired the text path is skipped and `notes` says so.

### What a `Conflict` carries

`conflict_id` (derived from the members, so detecting twice gives the same ids), `kind`, `entity_id`,
`metric`, `period` (quantitative) or `topic` (stance), `members` (every evidence id in the bucket,
including those that agree, because resolution needs all of them), `cause_candidates`,
`max_relative_difference`, `tolerance_applied` (the widened tolerance if rounding applied),
`flagged`, `notes`, `detected_by`. `kind`, `topic`, `flagged` and `notes` are additive fields;
`period` became optional (required by validation for a quantitative conflict).

### In the graph

The `synthesizer` node (`graph/nodes_synth.py`) runs the engine over `state["evidence"]` and
publishes `conflicts` and `comparability`. Anything detection could not check (no classifier, topic
limit, a refused model answer) becomes a `CROSS_SOURCE_FINDINGS` degradation note, and the
placeholder note for resolution, triangulation and threading is still emitted (TD-133).

## Detection: evaluation

`tests/fixtures/conflicts/labelled.yaml` holds 55 labelled cases (synthetic evidence under
`tests/`, CLAUDE.md §0.2): agreement and rounding, conflicts of each cause, comparability
differences, boundary cases (exactly 1.0%, exactly the neutral band, 14 and 15 days) and stance
cases, the last 11 written after the first 44 passed, to probe boundaries. Each label cites the PRD
section or Blueprint example it comes from. `scripts/eval_conflicts.py` writes
`results/conflict_detection_eval_<date>.json`; the test asserts the thresholds below.

| Measure | Threshold (set before the first run) | Result |
|---|---|---|
| Precision of the conflict / no-conflict decision | >= 0.95 | 1.00 (22 TP, 0 FP) |
| Recall | >= 0.90 | 1.00 (0 FN) |
| Cause candidate present (12 cases) | >= 0.85 | 1.00 |
| Comparability finding present (7 cases) | >= 0.90 | 1.00 |
| Flag correct (10 cases) | >= 0.90 | 1.00 |

**How to read a perfect score.** The cases were written by the engine's author, beside the engine,
from the specification. Every case passed on its first run, which says the code does what its
author's reading of the specification says; it does not say that reading is right, and it cannot
find a failure mode the author did not think of (TD-161). The one real defect found while building
(the printed-precision pattern ignored a `%` suffix) was found by a unit test, not by the labelled
set.

### On real recorded evidence

`tests/component/test_conflicts_real.py` runs the engine over what the production extractors made of
recorded provider responses (Microsoft and NVIDIA statements from FMP, Yahoo and SEC XBRL, Microsoft
ratios, Palantir XBRL facts, a peer matrix): 166 groups examined, 160 agree, **6 conflicts**.

* Palantir `AccruedLiabilitiesCurrent` at 31 December 2025: 355.6M filed 2026-02-17, 409.6M filed
  2026-08-04 (+13.2%, flagged). Cause candidate `restatement`, from the two filing dates and the
  `supersedes` link. This is the recorded restatement case.
* Five cross-provider differences, all FMP against Yahoo: Microsoft depreciation and amortisation
  FY2025 (34.153B vs 29.433B, 13.8%) and FY2024 (6.0%), Microsoft EBITDA FY2025 (2.9%), NVIDIA FY2023
  operating income (4.224B vs 5.577B, 24%) and operating expenses (12%). Cause: `true_disagreement`,
  because nothing in either record says the definitions differ (TD-039 had predicted exactly these).
* Two near-misses that are *not* conflicts: NVIDIA FY2023 diluted and basic EPS (0.17 vs 0.174 and
  0.18 vs 0.176), where one provider rounds to cents. Before the stored-precision rule these were
  reported as 2.3% conflicts.
* Microsoft revenue, three providers, five years: no conflict.

## Not done (see TECHNICAL_DEBT.md)

Resolution, triangulation, sentiment-fact alignment and narrative threads (P29-P30, TD-133); 8-K
Item 4.02 non-reliance notices as a restatement signal, which needs the filing's text (TD-162);
stance conflicts on a topic finer than "overall" or a metric, and on number-bearing text (TD-163);
the thresholds under `stance` are defaults, not measurements (TD-160).
