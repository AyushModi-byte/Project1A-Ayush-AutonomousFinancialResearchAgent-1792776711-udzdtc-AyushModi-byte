# The report pipeline: synthesis to a verified report (P37)

`synthesizer -> drafter -> verifier <-> corrector -> reporter -> evaluator -> memory_writer`

The pipeline turns what a run recorded into `report.md`. Nothing in it writes a sentence that is not a
quotation or a restatement of an evidence, calculation or synthesis record, and nothing reaches the report that
the verifier did not check (ADR-121, ADR-122, ADR-123).

## 1. The drafter (`agent/drafter.py`)

A deterministic function of the run's records (`DraftInputs`): the template, the report policy, the entities, the
evidence, the calculations, the `SynthesisBundle`, the confidence map and the degradation report. It returns a
`Draft`: the `ReportDoc`, the registered `Claim`s, and what it left unwritten.

| Module | Writes |
|---|---|
| `draft_facts.py` | Company Overview (description quoted and cut at a sentence, headquarters, fiscal year end, headcount and market capitalisation with their as-of dates, the executives as each source reported them), Financial Analysis (the multi-year headline table with the engine's growth rows, and a chart), Key Developments and Risk Assessment (dated quotations with source and tier), Competitive Position (the peer table, as reported) |
| `draft_synth.py` | the narrative threads and insights (the synthesizer's own cited sentences, one claim per cited unit), Cross-Source Findings (each resolution's disclosure, comparability limits, sentiment-fact alignments, the corroboration table), Quantitative Analysis (the calculation records), Outlook / Scenario Analysis |
| `draft_summary.py` | the Executive Summary: the description's first sentence, then each headline metric's latest figure and growth |
| `draft_book.py` | the ledger (below) |
| `draft_format.py` | figures, percentages, names and citations |

**The ledger.** `ClaimBook.state` creates the `Statement` that goes into the document and the `Claim` the verifier
registers from the same arguments, so they cannot drift. It refuses an id the run does not hold, enforces the
`Claim` grounding rules (a numeric claim cites evidence or a calculation), and takes confidence from the
synthesis stage's map (the weakest cited id), never a constant.

**Figures.** A figure is written from the recorded `Quantity` in the digits the verifier compares (two decimals in
billions or millions, one in a percentage), so a sentence and its record agree to the last written digit. The
test suite parses each written figure back and checks it against the record.

**What it will not write.**

* A section the degradation protocol disclosed as a gap gets no block; the renderer shows `Not completed` with
  the note. The rule text (`DegradationReport.drafter_rule`) is written to the `draft` span; the verifier removes
  any claim assigned to a gap section whatever the draft says (P36).
* A section the run holds nothing for stays empty; a required one gets a note.
* Evidence a resolution rejected or superseded is never the figure shown; when two sources disagree the
  resolution's choice wins, then the higher tier. Nothing is averaged.
* A record with neither a URL nor an accession number is never cited.
* No recommendation and no forward value. The outlook sets the latest reported growth rate beside the earlier one
  (persistence versus reversion), tagged INTERPRETATION, with three stated assumptions, and says that no forward
  estimate is made (TD-200).

**Depth.** A section holds at most `ceil(max pages x statements per page / content sections)` items, between a
floor and a ceiling (`config/drafter.yaml`, TD-195); the report generator's length control then drops the
lowest-priority blocks (4 and 5) and lists each under "Omitted for length". Thread prose is priority 4 because
the table shows the same growth rates.

## 2. Run records (`agent/draft_record.py`)

Scope & Assumptions and Research Methodology state facts about the run, not the company, so they are written by
code from recorded state and shown verbatim, untagged, like Data Limitations and Sources. They are passed to the
report generator as `run_records`.

* **Scope:** the question, the companies, the report shape, the data currency (when the evidence was retrieved,
  the latest as-of date), the run mode (a replay says it replayed recordings), and each assumption with what was
  not assumed.
* **Methodology:** the plan (method, version, revisions), a table of tools (calls, outcomes, evidence records
  produced, records the report cites), every fallback with its disclosure, failures and how many were recovered,
  memory (consulted first, records returned, used) or why it was not, the synthesis counts, the budget, and why a
  run stopped early.

`company_profile` carries `research_methodology` (required). The short formats (brief, table, alert) have none.

## 3. The reporter (`graph/nodes_report.py`)

1. Takes the verified document. If verification did not finish (`not_run`, `failed`), the draft is withheld and a
   note says so.
2. Restores each statement's final confidence from the verified claims.
3. Calls `report_generator` with the sections, the bibliography, the calculations, the degradation notes, the
   banners (incomplete-section lines and the executive-summary caveat), the run records and the verification
   results. The generator refuses an uncited statement, an unknown id and anything that reads as a
   recommendation; on a refusal the reporter renders the disclosed-gap report with a note naming the cause.
4. Writes `report.md`, records a `report_render` span (words, pages, statements by kind, sections not
   completed, blocks omitted, warnings) and publishes `final_report` and `cited_evidence`.

Data Limitations, Sources and Confidence & Verification Notes are written by the generator from the run's
records. The bibliography groups records that share a document and description; the verification section counts
the claims in the report and lists those the verifier removed from the draft.

## 4. Write-back (`graph/nodes_back.py::memory_writer`)

The episode is recorded in episodic memory; the context writes its evidence back; and `finalize_session`
upgrades to `verified=True` only the records behind a claim the verifier accepted (verified or corrected). The
`memory_finalize` span carries the episode id and the counts.

## 5. Formats

The template follows the request's format (`config/planning.yaml`): `full_report` uses the query type's template
(`company_profile`, `earnings_analysis`, ...), and `executive_brief`, `data_table` and `risk_alert` their own. The
drafter writes only the sections the template renders; `data_table` puts the headline table in Quantitative
Analysis. A short format plans only against its own template (TD-197).

## 6. Running it

```bash
python scripts/run_challenge.py --challenge 1 --offline-replay
python scripts/run_challenge.py --query "..." --offline-replay --format data_table
python scripts/run_challenge.py --challenge 8 --live --seed 7
```

`--challenge N` reads the query and default failure profile from `config/challenges.yaml` (the eight queries,
verbatim from the challenge prompts; a test compares them). `--seed` overrides the failure injector's seed, the
only randomness in a run. The output directory holds `report.md`, `trace.jsonl` (a copy of
`traces/<trace_id>.jsonl`, TD-199), `state.json`, `run_summary.md`, `run.log`, `checkpoints.sqlite` and `assets/`.

## 7. What the tests establish

`tests/e2e/test_report_pipeline.py` runs the Challenge 1 query on the cassettes (no network, no key) and reads
the artefacts back: every required section is content or a disclosed `Not completed`; every statement is a
registered, verified claim whose ids resolve to the run; every marker points at a listed source; each numeric
FACT's sentence parses back to its record; the verification table equals the appendix; the trace is valid and
covers drafting, verification and rendering; the data-table format and the two short formats; and an
all-tools-down run produces a report that states nothing. `tests/e2e/test_memory_writeback.py` checks the write-back
with memory on. `tests/component/test_report_live.py` is the `@live` run.

## 8. Limits

TD-194 (formulaic prose), TD-195 (policy numbers), TD-196 (profile facets by phrase), TD-197 (short formats),
TD-198 (`cited_in_report`), TD-199 (insight rules compute a threshold difference in code; two trace files),
TD-200 (no forward values). An offline replay is historical data and says so; qualitative statements stay
`unverifiable` without an entailment model, and the report lists them.
