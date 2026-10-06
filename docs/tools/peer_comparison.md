# Tool T09 — `peer_comparison`

Peer identification and a ranked comparative metric matrix, with a statement of whether the
companies' fiscal periods are comparable — plus a **segment mode** for Challenge 4 (AWS / Azure /
Google Cloud). Implemented in P13. Spec fields follow Blueprint §6; requirements PRD §19 (T09), §35
and §36 (alignment, conflicts), C4 (segment comparison with a like-for-like methodology note).

| Field | Value |
|---|---|
| **Purpose** | Who a company's peers are, and where it ranks against them on reported metrics, with every cell traceable. |
| **Use when** | A comparison, sector or competitive-position question (Challenges 4 and 7). |
| **Do not use for** | A single company's figures (T04) or identity (T08). |
| **Modules** | `tools/peer_comparison.py` (tool), `peer_models.py`, `peer_choose.py` (selection driver), `peer_candidates.py` (SEC validation, model suggestions), `peer_score.py` (scoring), `peer_fmp.py`, `peer_fetch.py`, `peer_matrix.py` (cells, alignment), `peer_rank.py`, `peer_derived.py` (engine hook), `peer_segments.py` + `peer_segment_parse.py`, `peer_report.py`, `peer_config.py` |
| **Config** | `config/peer_selection.yaml` (weights, thresholds, rank direction, derived metrics), `config/peer_segments.yaml` (segment mapping and caveats), `config/fallbacks.yaml` (`peer_comparison` chain) |
| **Timeout** | 60 s. |
| **Cache** | `peer_comparison`, 24 h, keyed on the validated arguments. |
| **Quota** | Executor-level provider **unset** (ADR-033, ADR-050): the composed tools meter themselves. A company-mode run with named peers costs 11 FMP requests (4 profile + 1 batch + 2 statements × 3 companies); each unnamed run adds 1 for FMP's peer list. |
| **Unlock** | After Challenge 4 in progression mode (ERROR_LOG E7: source §B2.1 expects it *in* Challenge 4); available in the default run mode (ADR-012). |
| **Composes** | `company_profile` (T08, the subject), `financial_data_api` (T04, every figure), `sec_filing_search` (T01, segment notes), FMP's `stock-peers` and `market-capitalization-batch`. |

## Input (`PeerComparisonArgs`)

| Field | Default | Notes |
|---|---|---|
| `ticker` | required in company mode | Subject. |
| `num_peers` | 4 | 1–10. Ignored when `peers` is given (the caller named exactly those). |
| `metrics` | Revenue, NetIncome, GrossMargin, OperatingMargin, NetMargin | Canonical T04 names. Growth rates and other derived metrics are accepted and computed through the calculation engine (T12); a tool built without an engine reports them as *not computed*. |
| `peers` | none | Caller-named peers **override selection**. Still checked against SEC. |
| `period` | `annual` | or `quarterly`. |
| `fiscal_year` | latest | Compare each company's `FY<year>` label instead of its latest. |
| `mode` / `segment_group` | `company` | `segment` compares a group from `config/peer_segments.yaml`. |

## Peer selection

Order: **caller-named** → **FMP's peer list** (scored) → **model suggestions** (only if fewer than
`num_peers` qualified). Every candidate, from any source, is checked against SEC's registry and its
**SIC code is read from SEC's submissions file**; a ticker SEC does not list is rejected with that
reason.

* **Score** = 0.6 × SIC match + 0.4 × size proximity. SIC match: same 4 digits 1.0, same first 3 →
  0.75, same first 2 → 0.4, else 0. Size proximity: `max(0, 1 − |log10(candidate cap / subject cap)| / 2)`
  (equal 1.0; 10× apart 0.5; 100× apart 0).
* **A candidate in a different SIC major group is not selected** (Apple, NVIDIA and Fortinet for
  Microsoft) — except when the caller named it, in which case it is selected and the rationale says
  *"NOTE: its industry differs from the subject's"*.
* **No size evidence counts as zero proximity**, never "ignore the size term": found live, three
  unsized SIC matches (score 1.0) beat a sized one (0.84).
* **Market caps** come from FMP's batch endpoint (dated). FMP's free plan answers it for only a few
  large symbols and omits the rest, so the peer list's own `mktCap` (undated; dated by retrieval and
  labelled so) fills in where the batch is silent.
* **Model suggestions** are accepted only if the ticker is in SEC's registry *and* the company name
  agrees with SEC's for it (`Google` for `GOOGL` is rejected: SEC lists *Alphabet Inc.*); the
  proposed, accepted and rejected-with-reason lists are in the result (`selection.llm`). A selected
  model-suggested peer costs **0.10** confidence (`config/fallbacks.yaml`).
* **The record:** `selection.candidates` lists every candidate with its sources, SIC and match level,
  market cap (with origin and date), the ratio to the subject's, the score components, `status` and
  a one-line `reason`; `selection.rationale` explains each selected peer; `selection.notes` says
  which sources failed.

Nothing is invented: if no peer can be selected the call raises `DataQualityError` naming each
candidate's reason and each source that failed, and tells the caller to name peers.

Why SIC *scores* candidates but does not *enumerate* them: SEC publishes no usable company-by-SIC
listing (EDGAR's SIC browse returned corrupted entries when probed 2026-10-06), and building one
means ~10,000 submissions requests. Candidates therefore come from FMP, a model, or the caller (TD-070).

## The matrix

`rows` — one per metric — hold a **cell per company**:

| Field | Meaning |
|---|---|
| `value`, `unit`, `currency` | base units (a revenue of $331.8 billion is `331839000000`), exactly T04's. |
| `period_end`, `fiscal_label` | the period it describes. |
| `provider`, `source_field`, `tier`, `url`, `retrieved_at`, `accession` | provenance: which provider and field, its tier, where, when. |
| `derived`, `gaap` | whether ARA-1 or the engine derived it; GAAP basis where known. |
| `reason` | **why `value` is `None`** (T04 failed for the company and how; the provider returned no such metric; the company has no period for that fiscal year) — or a caveat on a value (a proxy segment). A cell with neither a value nor a reason cannot be constructed. |

Each T04 call asks FMP first and, if FMP cannot serve the company, SEC XBRL; the cell's `provider`
says which served it, and the disclosures name every company FMP did not serve.

**Ranking** (`ranks`, `stats`): standard competition ranking — a tie shares a rank and the next is
skipped (30, 20, 20, 10 → 1, 2, 2, 4); ties are exact value equality and each tied company lists the
others in `tied_with`. Descending (1 = highest value) except `DebtToEquity` and `InterestExpense`,
which are ascending; `rank_basis` says which. Only comparable cells are ranked: a missing value
or a currency amount in another currency than the subject's (no FX conversion is invented) has
`rank: null` and a reason. `stats` are the minimum, median and maximum of the ranked values.

## Fiscal alignment

Each company's period end is reported with its distance in days from the subject's;
`alignment.status` is `misaligned` when any gap exceeds 45 days. **No adjustment is applied** —
calendarising needs quarterly data and arithmetic that belong to the calculation engine (TD-072) —
and the note says so. Verified: Microsoft FY2026 (ended 2026-06-30), Alphabet FY2025 (2025-12-31,
181 days) and Apple FY2025 (2025-09-27, 276 days) are flagged. `fiscal_year` selects each company's
own `FY<year>` label; it does not align them.

## Derived metrics and the calculation engine (P14)

Growth rates and segment margins are arithmetic on reported figures, which PRD §42 gives to one
place: the calculation engine (T12, P14). `create()` wires `DecimalCalculator` by default, so they are
computed; a tool built **without** an engine lists a derived metric in `skipped_metrics` with
`depends_on: calculation_engine` and the call is `partial`. `tools/peer_derived.py` is the whole
contract: pass an object with `compute(operation, inputs) -> Decimal | None` (`growth`: `current`,
`prior`; `ratio`: `numerator`, `denominator`) and the metrics are computed through it, with the
formula in `source_field`, the weakest input tier, and a reason when an input is missing (TD-069).

## Segment mode (Challenge 4)

`mode="segment", segment_group="cloud_infrastructure"` compares **AWS**, **Microsoft's Intelligent
Cloud** and **Google Cloud**. For each member the latest 10-K's segment note is fetched through
`sec_filing_search` and the mapped segment's revenue and operating income are read from the note's
own table (two layouts: a segment header then metric rows — Microsoft, Amazon, Tesla; or a metric
heading then segment rows — Alphabet). Labels must match a whole cell, years come from the table's
header (never assumed oldest-first), and the unit from the nearest "in millions"; a layout the parser
does not understand yields an explicit `unavailable` for that member, never a guess (TD-068).

**Comparability is on every cell, not a footnote.** Azure is not separately disclosed, so
Microsoft's member is a `proxy`: its cells carry `comparability: "proxy"` and a `reason` saying
*"Azure is NOT separately disclosed. Intelligent Cloud is the nearest segment and also contains
on-premises server products, enterprise and partner services, GitHub and Nuance-derived health cloud
services"*; `segment.like_for_like` is false whenever any member is a proxy or unavailable, and
`segment.caveats` renders the group's and each member's caveats. Market share is a **disclosed
absence** (`segment.market_share`): it needs a cited third-party estimate and SEC filings have none.

Verified on the real filings (recorded 2026-10-06): AWS FY2025 net sales $128.725 B, operating
income $45.606 B; Intelligent Cloud FY2026 revenue $137.791 B, operating income $56.972 B; Google
Cloud FY2025 revenue $58.705 B, operating income $13.910 B. The prior year is kept for each member
for the engine's growth rates.

## Status and errors

| Outcome | Result |
|---|---|
| Everything fetched, peers as many as wanted, no skipped metric | `ok`. |
| Any `None` cell, a skipped metric, fewer peers than wanted, a proxy/unavailable segment member | `partial`. |
| A model-suggested peer was selected | penalty 0.10. |
| No peer can be selected, or no requested metric is fetchable | `DataQualityError` (what was tried). |
| Subject not in SEC's registry | `EntityNotFoundError` (from T08). |
| Unknown `segment_group`, or a metric segment mode lacks | `SchemaValidationError` listing what exists. |

## Known limits

Policy defaults, not measurements (TD-067); two segment layouts from three companies' filings
(TD-068); growth and segment margin run through the engine (ADR-055); ranking and statistics are still T09's own (TD-069); peer discovery depends on FMP's list, a model or the
caller (TD-070); FMP's free plan does not serve many mid- and small-cap companies, so their figures
come from SEC XBRL, which lacks some lines (TD-071); no calendarisation (TD-072); no market share
(TD-073).
