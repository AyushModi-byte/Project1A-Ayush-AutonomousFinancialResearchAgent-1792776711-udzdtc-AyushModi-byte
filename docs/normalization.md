# Evidence normalisation (P27)

`synthesis/normalize/` turns what the tools returned into [`Evidence`](data_models.md) records whose
entity, period, unit and metric mean the same thing whichever source they came from, so the conflict
detector (P28) compares like with like. It is the `evidence_normalizer` node of the graph
([graph.md](graph.md)), and it is the executor's `EvidenceSink` (P24): each tool call is normalised
the moment it completes, because the executor needs the evidence ids to judge coverage.

```
ToolResult.data (JSON)
   │  one extractor per tool          extract_fin · extract_sec · extract_transcript · extract_web
   ▼                                  extract_profile · extract_peer          (spans.py: figures in prose)
Draft  = Evidence minus its id, plus a content key
   │  EvidenceNormalizer              dedupe on the key · link restatements · optional model pass
   ▼
Evidence  (E1, E2, … the run's citation handles)
   │  EvidenceCollector (the sink)    per-step lists · reports · incremental, UNVERIFIED memory write
   ▼
state["evidence"]                     published by the graph node; rejections reach the run summary
```

`synthesis` is a sibling of `tools` in the import contract (Blueprint §13), so extractors read the
plain JSON in `ToolResult.data` through small lenient views (`extra="ignore"`), not the tools'
classes. A payload of the wrong shape is **one `malformed` rejection, never an exception into the run**.

## The five things that are normalised

### 1. Time - `synthesis/temporal.py`

The fiscal-calendar core (`parse_fiscal_year_end`, `fiscal_quarter`, `locate`) stays in `ara/fiscal.py`,
where T03 needed it first; `synthesis/temporal.py` re-exports it and adds the engine on top.

| function | does |
|---|---|
| `calendar_from_submissions(ticker, "0630")` | a company's calendar from the SEC's `fiscalYearEnd`. A missing or malformed value is a `DataQualityError`, **never December** |
| `label_period(calendar, end, shape=…)` | the canonical `Period` (`FY2026`, `FY2026Q3`, `FY2026H1`) for the annual / half / quarter that ends on `end` |
| `convention_for(calendar, end)` | the `FiscalConvention` of a period, from its dates |
| `calendar_quarter_overlaps(calendar, year, q)` | which fiscal quarters a *calendar* quarter overlaps, and by how many days |
| `compare_periods(a, b)` | same period / different period / **refused**, with the reason |
| `TemporalStamp` | the *period of record* (a figure for a quarter) kept apart from the *as-of* date (a price, a headcount) and the filing date |

**Real calendars** (every period end below is a `reportDate` in a recorded SEC submissions index):

| company | `fiscalYearEnd` | 30 Jun 2026 is… | convention |
|---|---|---|---|
| Microsoft | `0630` | FY2026 **Q4** (ends 30 Jun) | `fiscal_jul_jun` |
| Apple | `0926` | FY2026 **Q3** (ended 27 Jun) | `fiscal_52_53_week` |
| NVIDIA | `0131` | FY2027 Q1 ended 26 Apr; FY2026 ended 25 Jan 2026 | `fiscal_52_53_week` |
| Take-Two (April-March) | `0331` | FY2027 **Q1** | `fiscal_apr_mar` |
| Palantir | `1231` | FY2026 Q2 | `calendar_jan_dec` |

Conventions are decided from the **dates**: a period end that is not a month end (Apple's 27 Sep,
NVIDIA's 25 Jan) is a 52/53-week year; otherwise the year-end month names the convention. A date
that sits in the first six days of a month belongs to the month before (a 52/53-week year can end 3
January). Provider-snapped dates (`exact=False`) cannot reveal a 52/53-week year and say so.

**Comparability.** Two periods are comparable only with the same label under compatible conventions.
A calendar "Q1 2026" and NVIDIA's "FY2026Q1" cover different months, and `compare_periods` refuses.
One exception, found in real data: the transcript tool calls Apple's FY2026Q3 `fiscal_oct_sep`
with month-end dates (30 Jun) while `financial_data_api` calls it `fiscal_52_53_week` with the real
date (27 Jun). They are one quarter, so a 52/53-week rendering is compatible with a month-based one
when the period ends are within the 7-day slack. `time_aligned` says separately whether two
periods end within a week of each other whatever they are called (Microsoft's Q4 and Apple's Q3).

`tools.fin_normalize.derive_label` is a private copy of the labelling rule (TD-047: `tools` cannot
import `synthesis`); a test holds the two equal over every real period end.

### 2. Units - `synthesis/normalize/unit.py`

* **Scale is stated, headed, referenced - or unresolved.** A scale word ("$391.0 billion") or a
  statement header ("(in millions)") fixes it; otherwise a trusted reference value from another source
  can pick the one of x1, x1e3, x1e6, x1e9 that lands within tolerance; otherwise the answer is
  `unresolved` and the figure is **not emitted**. "391,035" is $391 thousand, $391 million or
  $391 billion: all three are plausible, so none is guessed.
* **One canonical form.** Base units for money, shares and counts; every fraction (percent, basis
  points, ratio) is a **ratio** (18.5% is `0.185`, 150 bps is `0.015`), which is how T04 already
  reports margins. `canonical_quantity` is idempotent (property-tested), keeps `as_reported`, and
  never touches a float.
* **No silent FX.** A euro figure stays a euro figure and the record says "no currency conversion was
  applied". `convert_currency` needs an explicit `FxRate` with `as_of` and `source` and returns a note.
  Nothing supplies rates yet (TD-156).

### 3. Metrics - `config/metrics_registry.yaml`, `synthesis/normalize/metric.py`

One canonical name per concept (50 metrics: T04's 37 plus ratios, growth, market capitalisation,
headcount) with the names sources use. `resolve` answers **matched / ambiguous / unknown, never a
nearest guess**: "EPS" could be basic or diluted, so it is `ambiguous`. A qualifier changes the
*basis*, not the metric ("adjusted EBITDA", "non-GAAP operating income" are non-GAAP;
a metric that is never GAAP, like EBITDA, stays non-GAAP). `resolve_field` is for payloads that
name a source field (FMP's `eps` is basic EPS there). Prose search is conservative: only phrases,
acronyms and a short allow-list of single words are looked for in text, because a lone "assets" or
"cash" is too often something else. **A test checks that every FMP / XBRL / Yahoo / Alpha Vantage
field `tools/fin_metrics.py` maps resolves here to the same canonical metric and unit.**

### 4. Entities - `synthesis/normalize/entity.py`, `config/entity_dictionary.yaml`

`entity_id` is a **ticker** (the contamination filter and the memory write guard work on tickers).
The SEC company-tickers table, passed in (never fetched here), decides who a ticker, CIK or
registered name is; the dictionary adds only nicknames and product names ("Google", "Azure").
A company with two tickers has one canonical id (`GOOG` and `GOOGL` meet). A name two registrants
share resolves to **nothing**. In free text only distinctive mentions tag a record (dictionary terms,
`NASDAQ: MSFT`, `$MSFT`, multi-word registered names) and a text naming two companies has no single
entity. **Executives are not in the repository:** they are learned *this run* from `company_profile`'s
own output, each from the filing it was read from.

### 5. Source tiers - `config/source_tiers.yaml`, `synthesis/normalize/tiers.py`

Validated at load: tiers 1-5 once each, weights in [0, 1] and **never increasing with the tier
number** (ERROR_LOG E2 cannot be reintroduced by a weight edit), every document type real. A document
type that is itself authoritative is **fixed** (a 10-K is tier 1 whatever the tool declared; the
overruling is noted); where the tool knows better (a provider's tier, a publisher's) its **declared**
tier is used; undeclared falls back to a conservative default and says so. Weights are configurable.

## What each tool becomes

| tool | becomes | tier | notes |
|---|---|---|---|
| `financial_data_api` | one **numeric** record per provider datapoint | provider's (XBRL 1, FMP/Yahoo 2) | each provider keeps its own record; derived ratios carry confidence 0.95 and say "computed by the tool" |
| `sec_filing_search` | XBRL series → **numeric** with the restatement chain; section chunks → **textual** with `char_span` | 1 | a value the filings changed is a `restated` record that `supersedes` the earlier one (PRD §37); a value repeated unchanged is one record |
| `earnings_transcript` | chunks and guidance → **textual**; figures in prose → **numeric** (below) | 3 | rights notice respected; a substitute release is `earnings_release`, not a transcript |
| `news_sentiment` | **sentiment**, the signed score in `quantity` (`SentimentScore`, ratio) | publisher's | model named in the text |
| `web_search` | **textual**, the provider's title and snippet verbatim | publisher's | no figure is read from a snippet (no period) |
| `company_profile` | one **textual** record per sourced fact, with `quantity` for employees and market cap | per origin | two sources that disagree stay two records (the real Apple CEO conflict) |
| `peer_comparison` | **numeric** per matrix cell, period restored from the fiscal calendar and checked against the cell's own label | cell's | segment mode sets `scope` to the segment |
| `calculation_engine`, `vector_db_*`, `fact_checker`, `report_generator` | nothing, **by design** | – | each reason is in `NOT_EVIDENCE`; a test requires every registered tool to be in exactly one table |

A *point in time* (headcount, market cap) is textual with an `as_of` date because numeric evidence
requires a period and inventing one would be wrong (TD-149).

## Figures found in prose - `synthesis/normalize/spans.py`

The rule: **every candidate satisfies `document[start:end] == snippet` and contains the figure's own
text** (tested against an independent re-parse of the filing, and by property test). The rules
read a figure only when a sentence ties it to one metric, one company-wide scope and one period:

* **pairing** - a metric takes *one* figure: `revenue was $4.8 billion` (the first figure after it,
  within 60 characters, linked only by words like *was / of / for the quarter*) or `$4.8 billion in
  revenue`. In "tax expense was $4.8 billion and $2.6 billion for the second quarter, and $7.9 billion
  for the first half" only $4.8 billion is paired;
* **scope** - a metric qualified by a capitalised name ("Data Center revenue", "H20 revenue",
  "Azure revenue") is a *part* of the business and is not emitted as the company's; the company's own
  name ("NVIDIA's revenue") does not scope it;
* **current period** - a figure after *from / versus / compared to* is a comparison value; a
  forward-looking or hypothetical sentence (*expect, outlook, would*) is guidance, not a result;
* **period** - a figure becomes numeric only when its sentence names the quarter (the call's quarter) or
  the year (only for a fourth-quarter call). Otherwise it stays in the chunk's text and is counted
  as `no_period`;
* **repeats** - a *different* value for the same metric and period later in the same document is
  dropped (`unscoped_repeat`): a bullet under a segment heading reads "Second-quarter revenue was
  $601 million".

These rules came from running a first version over NVIDIA's real fiscal Q2 2026 release: it emitted
a dozen figures, including **Data Center revenue ($41.1 billion) as the company's revenue**, a
`$180 million` release as diluted EPS, and every amount in a four-item list as this quarter's. After the
rules, that release yields one figure: `Revenue = $46.7 billion, FY2026Q2` from "Revenue of $46.7
billion, up 6% from Q1", which is correct. The cost is recall (TD-151); a wrong number beside the
right one is worse.

**Model proposals.** With a model (`agent/span_llm.py`, task class `extract`, prompt
`figure_extraction/v1`), up to 4 figure-bearing passages per call are read for figures the rules
missed. The model proposes `(quote, metric, amount)`; `verify_proposal` accepts it only if the quote
is verbatim in the passage, the amount occurs in the quote, the metric is registered and the unit
fits. Whatever the model said, the candidate is built from the source's words. A model failure is a
note and the rule figures stand. `extraction_confidence`: structured 1.0, derived 0.95, verbatim
text 1.0, rule figure 0.6, model figure 0.7 (policy defaults, TD-146).

## Identity, idempotence and the memory hook

* A draft's **key** is what the record *is* (entity, metric, period label and convention, scope,
  origin, value, unit, currency, filing, accession) and never when it was fetched. The same call
  normalised twice, or replayed within one process, produces the same records (a resume in a
  new process starts with an empty collector and does not yet adopt the checkpointed records, TD-158); two providers' figures
  for one period are two records (the conflict stage needs both).
* `EvidenceNormalizer.renormalize(evidence)` is the canonical form and is idempotent (property test).
* **Rejections are counted, never silent.** `REJECTION_CODES` documents every code; a test scans the
  source so an undocumented one cannot appear. A step whose successful calls produced no evidence at
  all is disclosed as a `sources` degradation note; the rest appear in the run summary.
* **Memory hook.** As each call is normalised, the *new* records go to
  `LongTermMemory.write_incremental` (P19): **unverified**, entity-tagged, confidence capped by the
  tier ceiling. A failed memory write is recorded and survived.
* The executor credits a step with the **sink's** evidence ids (the normalised, tiered records a
  report can cite), not the context manager's raw chunk ids (TD-152).

## Verified against real data

* MSFT: 222 records from FMP, SEC XBRL and Yahoo over five fiscal years, no rejections; every record's
  label equals the independent month-arithmetic reference; the FY2026 revenue is one number
  (331,839,000,000) from three origins with tiers 1, 2, 2.
* NVIDIA: FY2022-FY2026 end 30 Jan 2022 … 25 Jan 2026 and are labelled for the year they end in.
* Palantir XBRL: accrued liabilities at 31 Dec 2025 were reported differently by a later filing:
  two records, the newer `restated` and linked to the older.
* Apple: the proxy (Jan 2026) names Tim Cook CEO (tier 1) and FMP (Oct 2026) names John Ternus
  (tier 2): two records, not one resolved value.
* A full offline replay of the Challenge 1 query produced 106 evidence records through the graph.

## Limits (each is in `docs/TECHNICAL_DEBT.md`)

Policy numbers and word lists are defaults, not measurements (TD-146). The entity dictionary is a short
list and the SEC table covers US registrants only (TD-147, TD-157). T04 flags a restated
period without its earlier value, so only T01 builds the chain (TD-148). Point-in-time facts and
sentiment scores borrow existing fields (TD-149). The registry covers 50 metrics; other XBRL concepts
keep their source name (TD-150). Prose figures: tables are not parsed, plural metric names are
missed, segment figures stay text (TD-151). Raw context chunks are still written to memory at close
(TD-152). The model pass has not run live (TD-154). No FX source (TD-156).

## Tests

`tests/unit/test_temporal_engine.py`, `test_normalize_units.py`, `test_normalize_registry.py`,
`test_normalize_spans.py`, `test_normalizer.py` and `tests/component/test_normalization_real.py`
(real tool output via `tests/component/norm_real.py`). Fixture: `tests/fixtures/normalization/
ttwo_submissions.json`, recorded by `scripts/record_normalization_fixtures.py` (Take-Two's real SEC
submissions, the April-March filer the other recordings lack).
