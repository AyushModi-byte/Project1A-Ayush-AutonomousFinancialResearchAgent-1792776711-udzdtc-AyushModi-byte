# Synthesis (P28 onward)

Synthesis turns normalised [`Evidence`](normalization.md) into findings: it detects where sources
disagree, decides what is a real disagreement and what is only a difference in what was measured,
resolves it, triangulates, aligns sentiment with facts and threads narratives (PRD §33). This page
documents all of it: **detection (P28)**, **resolution, confidence and triangulation (P29)** and
**composition (P30)**: derived calculations, sentiment-fact alignment, insights and narrative
threads, collected in a `SynthesisBundle`. The `synthesizer` graph node is no longer a placeholder.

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

## Resolution

`synthesis/conflict_resolver.py` (`ConflictResolver`) turns one `Conflict` into one `Resolution`
(PRD §38, Blueprint §8). The rules (`synthesis/resolution_rules.py`) run in order and each either
*concludes* or sets members aside and passes the rest on. Every step that runs writes a line in the
rationale, including steps that found nothing: the rationale shows what was checked, not only what
decided.

| # | Rule | Concludes with | Cause named |
|---|---|---|---|
| 1 | **Units**: a power-of-ten difference is a scale slip. The mis-scaled records are set aside **only if the evidence says which side is wrong** (a better tier, or more independent origins behind the other value) | `reconciled_units` | `unit_or_scale` |
| 2 | **Temporal**: records of one period with different as-of dates are kept, each under its date. Skipped when a restatement is signalled (filing dates are the more specific explanation) | `period_separated` | `temporal` |
| 3 | **Restatement**: the newest filing wins; earlier filings that disagree are superseded; an undated record that disagrees with the latest is rejected ("does not say which filing it reflects"). Disclosed as "restated from X to Y" | `restatement_latest` | `restatement` |
| 4 | **Definition**: a record whose scope or basis was not stated is a doubt about comparability. The figures are kept apart and labelled, not ranked | `scope_separated` | `definition` |
| 5 | **Tier**: the best tier wins. Equal tiers: a primary origin beats a derived one, then the newer as-of date (the record's own `as_of`, else its source's) | `highest_tier` | `true_disagreement` |
| 6 | **Range**: still tied, report the lowest and highest of the tied figures. **Never an average** | `range_reported` | `true_disagreement` |

A stance conflict has no value to choose; it resolves as `unresolved` with both positions disclosed
and a configured low confidence, because ranking one source's opinion by tier would turn a
disagreement into an outcome nobody established.

**No averaging, structurally.** The resolver never produces a number. Every figure in a resolution
is the figure of an evidence record it names; a range is the lowest and highest member values. A
property test generates evidence sets and asserts that every money figure in every disclosure is an
input record's figure, that a range names no midpoint, and that every conflict member is chosen,
rejected or superseded exactly once. A derived figure can only arrive as its own `CalcRecord`.

**Why the order differs slightly from a literal reading.** The six steps are followed, with two
refinements, recorded in ADR-100: a restatement or scale slip is *positive* evidence and is tried
before an *unstated* definition, which is only a doubt; and an as-of difference is not treated as a
separate timing when a restatement explains it. The tier rule is never reached for a reconcilable
cause (the `Resolution` model forbids it), so an unstated definition stops the tier rule from
papering over a doubt about what was measured.

**Disclosure** is templated, not generated (`synthesis/resolution_text.py`): one template per method
with named fields, filled from the records, and a missing field raises rather than rendering a hole.
Values are shown in plain words from their canonical form (`$61 billion`, `18.5%`, `$0.17 per share`),
each with its source label and tier. Example (Palantir, recorded data): "PLTR AccruedLiabilitiesCurrent
for FY2025 was restated from $355.624 million (SEC EDGAR filings and XBRL, tier 1, filed 2026-02-17)
to $409.552 million (..., filed 2026-08-04). The latest filing is reported and the earlier figure is
marked superseded."

**Residual uncertainty** is stored for every case that leaves one: unconfirmed definitions, a range
("the true value is unknown within the range"), a tier decision whose cause was not found, and a
rejected tier-3-or-lower figure whose scope or attribution was not ruled out (Blueprint example (c):
the news claim of 18.5% against 5.3% from the 10-K is rejected and marked a misattribution
candidate; **recomputing the ratio through the calculation engine is not done here**, TD-166).

## Confidence

`synthesis/confidence.py` (`ConfidenceModel`): `confidence = tier x extraction x corroboration -
penalties`, clamped to `[0, 0.97]`.

* **tier** - the weight in `config/source_tiers.yaml` (corrected order, ERROR_LOG E2);
* **extraction** - the extractor's confidence in having read the figure correctly;
* **corroboration** - `1 + 0.05 x (independent origins - 1)`, counted in **origins**, not records;
* **penalties** - fallback (the tool's penalty, carried on `Provenance.confidence_penalty`, floor
  0.10), stale (fetched more than 30 days before the run, 0.10), single source (0.15), which also
  **caps** a figure held by one origin at 0.75 for a primary origin and 0.50 for a relay.

The coefficients are policy defaults in `config/resolution.yaml` (TD-165). Those shared with the fact
checker are held equal by a test. What is guaranteed, and tested as properties: a better tier,
higher extraction confidence or more independent corroboration never lowers the score; a penalty
never raises it.

**Calculations.** A calculation is no more certain than its weakest input (`combine` = the
minimum): an average would let a strong input hide a weak one. An input with no score gives 0.0 and
a degradation note. The result, per evidence id and calculation id, is published as
`state["confidence"]`.

## Triangulation

`synthesis/triangulation.py` (`Triangulator`) counts **independent origins** per comparable group
(PRD §39). Independence is the originating dataset (`config/source_origins.yaml`, now loaded through
`ara/origins.py`, shared with the fact checker): FMP's API and FMP's website are one origin, FMP and
Yahoo are two, and `news.yahoo.com` (a syndicator) is not Yahoo Finance. A host in no group is its
own origin.

| Outcome | Condition | Extras |
|---|---|---|
| `HIGH` | at least two origins agree within the detection tolerance (rounding included) | `agreeing_count` = origins in the largest agreeing cluster |
| `RANGE` | two or more origins and no two agree | `low`, `high` (member values, never an average) |
| `SINGLE_SOURCE` | fewer than two origins | `confidence_cap` (0.75 primary origin, 0.50 relay) |

A group is triangulated when it holds two or more records, or one record of a **critical metric**
(`config/resolution.yaml`); a lone figure of any other metric is just a figure. "Agree" is the
detection rule (`Comparator`), so detection, resolution and triangulation cannot disagree about it.
Agreement is judged against a cluster *seed* (the best-ranked origin), not chained: 100, 100.9 and
101.8 are not one cluster.

## Disagreement tracking

The `synthesizer` node writes `resolutions`, `triangulations` and `confidence` to the state and
emits, per conflict, a `conflict` span (members, causes, difference, flag) and a `resolution` span
(method, cause, chosen / rejected / superseded, rationale, residual uncertainty, disclosure,
confidence) to the trace. Nothing is decided without a record of why.

## Resolution: evaluation

`tests/fixtures/conflicts/worked_examples.yaml` holds 17 worked examples: Blueprint §8 (a)-(d)
and one per rule and outcome. The numbers are illustrative and live only in tests. The acceptance
test runs the production classes over each and requires the expected method, cause, chosen /
rejected / superseded sets, disclosure wording, rationale, residual uncertainty and triangulation
outcome; a coverage test requires every resolution method (except the stance-only `unresolved`) and
every triangulation outcome to appear. These are *specified* behaviours checked against the
specification; as with detection, they show that the code does what its author read the
specification to say (TD-161 applies).

On the real recorded evidence (`tests/component/test_resolution_real.py`; 178 groups triangulated):

* Palantir `AccruedLiabilitiesCurrent` at 31 December 2025: **restatement_latest**; the
  2026-08-04 filing (409.552 million) is reported, the 2026-02-17 filing (355.624 million) is
  superseded.
* Five FMP-versus-Yahoo differences (Microsoft D&A FY2025 and FY2024, Microsoft EBITDA FY2025,
  NVIDIA FY2023 operating income and operating expenses): **range_reported**, because two origins of
  one tier cannot be ranked. NVIDIA's FY2023 operating income is reported as "range from $4.224
  billion to $5.577 billion"; the midpoint appears nowhere. Confidence 0.30.
* Triangulation: 160 `HIGH` (Microsoft revenue FY2022-FY2026: 2-3 independent origins agree),
  5 `RANGE` (exactly the five above), 13 `SINGLE_SOURCE`.

## Composition (P30)

`synthesis/composer.py` (`SynthesisComposer`) runs after detection and settlement and returns a
`SynthesisBundle` (`synthesis/bundle.py`): conflicts, comparability findings, resolutions,
triangulations, the calculations it requested, alignments, threads, insights, confidence by id, the
counts the metrics read, and notes saying what was not done. Order: settled values, derived
calculations, alignment, insight rules, threads, a traceability check, counts.

### Derived analysis (`derived.py`)

Growth and margins are **requested from the calculation engine (T12)**, never computed in synthesis:
`CalculationProvider` is a protocol (`synthesis` may not import `tools`) and `agent/synth_calc.py`
adapts the real tool. Each result is a `CalcRecord` with its formula, named inputs
(`input_evidence`) and steps; the engine's refusal (a zero prior, mismatched periods) is recorded and
the pair skipped.

Only a **settled value** is computed from (`settle_values`): the figure P29 resolved to by a tier win,
a restatement or a scale correction, or, where the sources agree, the best-tier record. A group left
as a range, a separated scope or an unresolved disagreement is skipped and named in the notes.
Between buckets, the consolidated GAAP one is preferred. Year-over-year pairs match a period with
the one ending 365 +/- 10 days earlier of the same length and convention; the latest three per
metric are requested. A calculation already in the state (same type, kind and inputs) is reused, so
`original_calculations` (AD-3) counts only genuinely new ones.

### Sentiment-fact alignment (`sentiment_fact.py`, PRD §40)

Per company, the **direction of coverage** is compared with the **direction of the figures**:

* sentiment: the mean score of the scored news items (a mean over *opinions*, never over financial
  figures); a mean within `sentiment_band` (0.25, equal to the stance neutral band of conflict
  detection, test-enforced) of zero is neutral, fewer than `min_items` (2) items is inconclusive. With
  a stance classifier, management commentary is also scored: verified quotes only, net share of
  positive over negative;
* facts: the sign of the latest year-over-year growth of the first available trend metric (Revenue,
  then NetIncome, OperatingIncome, EPSDiluted); within `fact_band` (2%) is flat.

Opposite non-neutral directions are `divergent` and become a `SENTIMENT_FACT_DIVERGENCE` insight;
the same direction is `aligned` (recorded, no insight); a neutral or inconclusive side makes no claim.
Coverage with no factual trend to meet is noted, never compared with another company's figures.

### Insight rules (`insights.py`) - each an INTERPRETATION with premises (PRD §40, AD-1)

| Rule | Fires when | Kind |
|---|---|---|
| `sentiment_fact_divergence` | coverage and figures point opposite ways | `sentiment_fact_divergence` |
| `growth_vs_risk_text` | a company's growth is positive and a filing, news item or web page names a risk topic (customer loss, supply, regulation, competition, legal); one per company and topic, at most three per company | `cross_source_synthesis` |
| `guidance_vs_risk` | management commentary with forward-looking language and a filing risk disclosure name the same topic for one company | `cross_source_synthesis` |
| `trend_inflection` | a growth rate changed sign or moved by at least 10 points between consecutive years (calculations only) | `trend_inflection` |

Every insight carries `label = INTERPRETATION`, a `rule`, and **premises** (`InsightPremise`: a
statement and the evidence and calculation ids that show it; a premise that points at nothing is
refused by the model, and an interpretation with no premises is refused). Text is quoted verbatim
(whitespace-normalised) from the record; each sentence is followed by the handles it rests on.
Confidence is the weakest premise, as for calculations. The statements say what the sources report
side by side and that the records do not say whether one explains the other: no forecast, no
recommendation. The topic and guidance word lists are defaults in `config/synthesis.yaml` (TD-168);
a list is a recall limit, so no insight is never evidence that there is nothing to see.

### Narrative threads (`narrative.py`, PRD §41)

* **trend threads** - one per (company, metric): growth records in chronological order, each beat
  citing the calculation and evidence, with the independent origins that hold the figure;
* **tone threads** - sentiment against the figures; **risk threads** - verbatim quotes beside the
  company's latest growth.

**Every sentence cites.** A *unit* is text followed by its citation handles (`[E12]`, `[C3]`); a
thesis that has text after its last handle, or a handle that does not resolve, is dropped by the
composer and counted in the notes (`trace_problems`). A thread resting on one source type is flagged
`single_source` and says so in its text; counter-evidence (records a resolution set aside, sentiment
pointing the other way) is recorded on the thread and mentioned in it. A language model may add **one**
summarising sentence per thread, as a proposer only: it is kept only if every id it cites is one the
thread holds, every figure in it appears in the thread's own text, and it contains none of the
configured recommendation or prediction wording (`verify_sentence`); otherwise it is dropped and the
run says so. Without a model the threads are the deterministic sentences alone.

### In the graph

The `synthesizer` node is no longer a placeholder (TD-133 closed). It publishes `conflicts`,
`comparability`, `resolutions`, `triangulations`, `confidence`, `calculations`, `narrative_threads`,
`insights` and `bundle`, and emits `thread` and `insight` spans (rule, premises, evidence and
calculation ids) beside the `conflict` and `resolution` spans.

### Composition: evaluation

`tests/component/test_synthesis_real.py` composes over the real recorded evidence (457 records:
Microsoft and NVIDIA statements from FMP, Yahoo and SEC XBRL, NVIDIA 10-K risk factors, an Apple
earnings release and peer matrix, a week of Tesla news with scores, Microsoft web and profile text)
with the real calculation engine: **49 calculations** (29 growth, 20 margin; all 29 growth results
re-derived by arithmetic in the test), **12 threads**, **14 insights**, **10 cross-source instances**
(AD-2: 7 threads spanning two source types and 3 insights), **1 alignment insight**, no uncited text,
every handle resolving.

**Two things to read carefully.** (1) *No company in the recorded set has both sentiment and
fundamentals*: Tesla has seven scored articles (mean -0.17, neutral under the 0.25 band) and no
statements. The one alignment insight is therefore produced with three **synthetic** negative news
items about Microsoft (test-only, ids `SYN1`-`SYN3`) against Microsoft's real growth: it shows the
rule working on real figures, not a finding about Microsoft's coverage. (2) Eleven of the 14
insights are `trend_inflection`, which is arithmetic on two calculations; the cross-source ones are
the three above. The inflection insight's text names the two growth rates and no
difference between them (P37: a stated "change of N points" was arithmetic in code that no calculation
record held, and the verifier removed it). Counts show the machinery runs; they do not show the insights are valuable
(that is the judge-scored AD-1, P38-P41). TD-168..171.

## Not done (see TECHNICAL_DEBT.md)

Recomputing a rejected ratio through the calculation engine (TD-166); the confidence coefficients
(TD-165) and the synthesis bands, topics and phrases (TD-168) are defaults, not calibrated; the
alignment compares one trend metric and does not score management tone without a model (TD-169); the
`peer_outlier`, `risk_emergence` and `guidance_delta` insight kinds are not generated (TD-170); 8-K
Item 4.02 non-reliance notices as a restatement signal (TD-162); stance conflicts finer than one
topic per company and on number-bearing text (TD-163); the thresholds under `stance` (TD-160).
