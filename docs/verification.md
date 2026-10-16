# Fact verification (P31)

Every statement in an ARA-1 report is checked against the evidence and calculations of its own run
before it is shipped (PRD §43, §45, §55; Blueprint §10). The pipeline lives in `verification/`, is
configured by `config/verification.yaml`, and replaces the `verifier` and `corrector` placeholders
of the graph (TD-135 closed). It **corrects** what the evidence repairs unambiguously and
**removes** everything else; it never softens a claim it cannot support (PRD §55).

Two rules govern all of it:

* **Deterministic first.** Numbers, periods, entities and citations are checked by code. A model is
  consulted last, only for a claim with no figures whose deterministic checks all passed, and it
  can lower or remove such a claim but can never lift one that failed a check (ADR-008, ADR-106).
* **No figure without a source.** After verification, every number in a surviving claim appears in
  the evidence or calculation records that claim cites, or the claim is gone.

## The eleven stages

| # | Stage | Module | What it does |
|---|---|---|---|
| 0 | Policy | `policy.py` | Removes investment recommendations and price predictions, whatever they cite. Runs first. |
| 1 | Claim extraction | `claims.py`, `figures.py` | Structured claims, plus a sweep: every figure in each claim's text, and every report statement the drafter never registered. |
| 2 | Classification | `classify.py` | numeric, entity, temporal, qualitative, interpretation. |
| 3 | Source mapping | `mapping.py` | Resolves evidence and calculation ids against this run. An id that is not in the run is an invented citation. Unmapped is suspect. |
| 4 | Numerical | `numeric.py`, `compare.py` | The primary figure against the cited figures (family, sign, scale, tolerance, rounding); every other figure against the cited pool; calculations rerun through the engine. |
| 5 | Citation | `citations.py` | URL or accession was retrieved in this run; the snippet states the claimed figure; optional cached HEAD check; bibliography entries match their records. |
| 6 | Temporal | `temporal.py` | No period the sources do not cover; a figure without its period is disclosed. |
| 7 | Entity | `entity.py` | The entity is real; cited records are about it; the sentence does not attribute the figure to another company. |
| 8 | Contradiction | `contradiction.py`, `principles.py` | Direction against the evidence; two claims disagreeing inside the report; research-principle rules (ARCH-004 [OPT]). |
| 9 | Confidence | `confidence.py` | Never above the weakest source; each downgrade lowers it; one origin is capped. |
| 10 | Correct or remove | `correct.py` | Repair from the evidence when unambiguous, else remove. |
| 11 | Final assembly | `pipeline.py` | Verdicts, surviving claims, the corrected document, the appendix. |

## What counts as a figure (the sweep)

`figures.extract_figures` reads currency amounts with a scale word (`$61.9 billion`, `US$2.5bn`,
`$1.2 trillion`), percentages, basis points, per-share amounts and any number precise or large
enough to be data. It does **not** treat as figures: years, fiscal labels (`FY2024Q3`), dates,
filing types (`10-K`), citation markers (`[E12]`), or a plain integer below 1,000 with no unit.
Comparison happens in one canonical unit per family (money, percent, per share, count), so
`$5.2 billion` meets a stored `5200` in millions and `12.5%` meets a stored ratio `0.125`.

A claim's **primary** figure (the one its structured `numeric` field names, or the only figure in
its text) is compared with the cited records and, when it is wrong, corrected. Every **other**
figure must appear among the cited records or calculations; a derived number (a growth rate) that
no calculation produced is `ungrounded_number` and the claim is removed.

## Findings, and what each does

`config/verification.yaml` maps every finding to a severity. `block` removes the claim at once;
`fix` corrects it from the evidence when the correction is unambiguous (otherwise removes it);
`downgrade` keeps it with lower confidence and a disclosure.

| Finding | Meaning | Severity |
|---|---|---|
| `policy_recommendation`, `policy_prediction` | tells the reader what to buy/sell, or predicts a price | block |
| `unmapped`, `interpretation_no_premise` | nothing in the run backs the claim | block |
| `evidence_missing`, `calc_missing` | an invented id | fix (drop the id; remove if nothing is left) |
| `citation_provenance` | a URL/accession no retrieved source carries; retrieved "in the future" | block |
| `number_mismatch` | the figure differs from the cited evidence | fix (one candidate) / remove (several) |
| `scale_slip` | a power of a thousand away (million for billion) | fix (the scale word) |
| `unit_mismatch`, `sign_mismatch` | a percentage for an amount; the sign lost | block |
| `ungrounded_number` | a figure no cited source states | block |
| `recompute_mismatch` | the engine does not reproduce a stored calculation | block |
| `recompute_unavailable` | the calculation cannot be rerun | downgrade |
| `period_mismatch` | the figure belongs to another period | fix (relabel, if the label is in the text) |
| `period_mixing`, `period_unstated` | a period no source covers; no period at all | block / downgrade |
| `entity_mismatch`, `entity_contamination`, `entity_unknown` | wrong company's record; figure attributed to another company; no such entity | fix (drop the foreign record) / block |
| `contradiction_evidence`, `contradiction_report` | says "fell" where the evidence shows it rose; two claims disagree | block |
| `principle` | a research-principle rule is not met ("strong growth" with no peer median) | block |
| `single_source` | one independent origin | downgrade, confidence capped |
| `entail_contradicts` | a verified quote contradicts the claim | block |
| `entail_unsupported`, `not_checked` | no passage states it / nobody could check the wording | downgrade |

### Single-source figures

A factual figure needs `min_independent_origins` (2, ERROR_LOG R5) **origins**, not records: SEC and
FMP are two, FMP's API and FMP's web pages are one, a news site that repeats a filing is one more
only if it is a different origin in `config/source_origins.yaml`. Corroboration is looked for in the
whole run, not only among the records the claim cites, because a claim cites the figure synthesis
settled on while the providers that agreed with it are still in the store. A figure on one origin
is **downgraded** (capped at 0.75 for a primary source, 0.5 otherwise), not removed.

### Calculations

A calculation is rerun through the real `calculation_engine` from the **current** evidence
(`graph/wiring_verify.py::ToolRecomputer`), and a claim is compared with the rerun result. The
record does not keep every parameter the engine was run with, so only calculations whose variant
can be read back from the record's own formula text are rerun (growth, margins, returns, leverage,
coverage, efficiency, basis-point delta, ratio); the rest are reported `recompute_unavailable` and
the claim is downgraded, not trusted (TD-174). The rerun uses its own id factory, so it never
consumes the run's `C<n>` ids.

## The correction loop

```
verifier --failed, corrections < 2--> corrector --> verifier --> ... --> reporter
```

A **pass** is stateless: it re-reads the registered claims and the draft and applies the repairs
accumulated so far. If some claims have an unambiguous repair and the bound has not been reached,
the pass returns them (`pending_fixes`) and the state says `failed`; the corrector folds them into
`claim_fixes` and counts the round; the next pass re-checks the repaired claims *from scratch*, so
a repair that introduced a new problem is caught. At the bound (`max_corrections` = 2 in
`config/graph.yaml`) every claim that still has an unresolved failure is **removed**, never
shipped, and the state says `passed` (the claims that survive passed). A repair is a small
explicit edit (a number, a period label, a dropped id), never a rewrite.

With no draft and no claims the node returns `not_run` and says why (a run that gathered nothing has no
draft); an unverified report never reads as a verified one, and the reporter withholds a draft whose
verification did not complete (ADR-123). Since P37 the drafter (`agent/drafter.py`) supplies the draft and its
registered claims, so in a real run the verifier checks real drafts: on the Challenge 1 replay it removed the
P30 trend-inflection insight whose stated difference no calculation held (ADR-121).

## Entailment (qualitative claims)

Only a claim with no figures, whose deterministic checks all passed, is put to a model
(`fc_entail`'s quote-checked `LlmEntailer` behind the `Entailer` port). The model must quote the
words it relied on, and the quote must appear verbatim in the passage; otherwise its answer is
discarded. A contradiction with a verified quote removes the claim; a passage that does not state
it downgrades it. A direction the evidence **confirms** ("revenue grew", with two periods of
revenue in the store) is verified deterministically and the model is not asked. With no model, or
an unavailable one, the claim is `unverifiable`, confidence capped at 0.5.

## Outputs

* `verification_results`: one `VerifResult` per claim (verdict, per-check outcome, confidence, note,
  corrected text).
* `verified_claims`: the surviving claims with final text and confidence.
* `draft_report`: replaced by the corrected document (version + 1). Removed statements and tables
  disappear, corrected sentences change in place, a section left empty becomes `DISCLOSED_GAP`,
  bibliography entries matching no retrieved record are dropped. A clean draft comes back unchanged.
* `verification_appendix`: counts by verdict, failures by check, every outcome with its original and
  final text, report-level issues, and the disclosures (no engine, no model).
* A degradation note when anything was removed, and a `verification` trace span per claim.
* The memory writer upgrades evidence to `verified=True` only for claims verified or corrected.

## Seeded-error acceptance (tests)

`tests/unit/verify_seeded_cases.py` plants 32 errors in sound claims, across the eight classes the
prompt names; each case states exactly what must happen (removed; corrected to this text;
downgraded below this confidence). Six controls must come through untouched. The same mutations are
planted on 30 real claims written from the recorded MSFT and NVDA statements
(`tests/component/test_verification_real.py`, real calculation engine). Both report a per-class
catch rate; every class is 100 % (numbers in `PROJECT_PROGRESS.md`).

## Limits, stated

* All numbers in `config/verification.yaml` are policy defaults (TD-172).
* The sweep is deterministic: a figure written as words ("sixty-one billion") is not found
  (TD-173). A model-assisted sweep would have to quote verbatim spans and has not been built.
* Chart series are not verified (TD-173); tables are.
* A correction relabels a period only if the label is written in the sentence as `FY2023` or
  `fiscal 2023`; otherwise the claim is removed.
* Entity mention detection is by id and known names (whole word); it can miss a nickname.
* Without an entailment model (offline replay) a qualitative claim is `unverifiable`: it keeps its
  citations but its wording was not machine-checked, and the report lists it.
