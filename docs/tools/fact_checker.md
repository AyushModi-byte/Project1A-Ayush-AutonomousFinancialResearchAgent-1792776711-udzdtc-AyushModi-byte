# Tool T11 — `fact_checker`

Verify **one claim** against independent sources. Implemented in P16 as a tool shell over the verification primitives; the full draft-level pipeline (claim extraction from a report, citation / temporal / entity / contradiction passes, the correction loop) is P31 and will call these pieces.

| Field | Value |
|---|---|
| **Purpose** | Decide whether a claim is supported by at least two independent origins, contradicted, or cannot be verified — and say why. |
| **Use when** | Before a number or an assertion is allowed into a report; when two sources disagree; when a claim arrives from a third party. |
| **Do not use for** | Forecasts, opinions or recommendations (the system gives none), or as a search tool. |
| **Modules** | `tools/fact_checker.py` (tool), `fc_parse.py`, `fc_resolve.py`, `fc_compare.py`, `fc_entail.py`, `fc_models.py`, `fc_config.py`. |
| **Config** | `config/fact_check.yaml` (tolerances, caps), `config/source_origins.yaml` (independence groups). |
| **Timeout / cache** | 60 s; never cached (`ttl.yaml: fact_check: null`) — a verdict is only as fresh as its evidence. |
| **Quota** | None of its own. It reaches the network only through T04 (`financial_data_api`) and T02 (`web_search`), each metering its own provider. |
| **Fallbacks (manifest)** | `sec_filing_search`, `financial_data_api`, `web_search`. |

## Input (`FactCheckArgs`)

| Field | Notes |
|---|---|
| `claim` | One sentence. For a number: company, metric, fiscal period and figure — *"Microsoft's FY2025 revenue was $281.7 billion."* |
| `sources` | Optional. Restricts the check to these sources: an origin id (`sec_edgar`, `fmp`), a T04 provider (`sec_xbrl`, `fmp`, `yahoo`, `alphavantage`) or a host (`reuters.com`). Names that resolve to nothing are reported in `unresolved_sources`, never dropped silently. Naming one source can only produce a single-source verdict. |
| `ticker` | Optional. Overrides any ticker the model infers, so a claim cannot drift to another company. |

## Output (`FactCheckData`)

The source's fields — `verdict`, `evidence[]`, `confidence`, `discrepancy_pct`, `independent_source_count`, `notes` — plus `assertion` (what was understood), `flag_for_review` and `unresolved_sources`.

| `verdict` | Meaning | Tool `status` |
|---|---|---|
| `verified` | ≥ 2 **independent origins** support the claim and none contradicts it. | `ok` |
| `contradicted` | At least one origin contradicts it and none supports it. Each item names the cause when it is mechanical (below). | `ok` |
| `sources_disagree` | Some origins support it, some contradict it. **Not** verified. `flag_for_review` is set if the origins differ from one another by more than 5 % (source A4.3). | `ok` |
| `unverifiable_single_source` | Exactly one origin supports it. Never verified, whatever its tier (ERROR_LOG R5). Confidence capped. | `ok` |
| `unverifiable_no_evidence` | No origin returned anything comparable (outage, no figure for that period, different currency, nothing relevant). Notes say which. | `partial` |
| `unparseable_claim` | The claim cannot be turned into a checkable assertion; the note says why (no period, a figure the sentence does not contain, an unsupported metric). | `partial` |

**`discrepancy_pct`** is `|claim − evidence| / |evidence| × 100` against the **highest-tier decisive origin** (the largest gap when sources disagree); `null` when nothing was comparable. **`independent_source_count`** counts origins that *support* the claim.

Each `evidence[]` item names its `origin_id`, `tier`, `relation`, the value and period it carried, the gap, and — for qualitative claims — the verbatim `quote`. Relations: `supports`, `contradicts`, and the named mechanical causes `scale_mismatch` (claim is ×/÷ 1000 of the evidence — a unit slip, not a disagreement), `period_mismatch` (the claim equals the *same origin's* figure for a different period, which the detail names), `sign_mismatch`, plus `not_comparable` (different currency; no FX conversion is attempted) and `neutral`.

## How it decides (deterministic first, PRD §43)

1. **Parse.** A model (`extract` route) proposes `{kind, ticker, metric, fiscal_year, quarter, value, scale, unit, currency}`. Deterministic validators then require: the figure **appears in the sentence at that scale** (a model cannot invent or rescale a number); the metric is one ARA-1 serves (`METRIC_CATALOG`, the T04 canonical names); its unit fits the figure; **a fiscal period is stated** (never defaulted); a loss/negative flag is backed by the words "loss/deficit/negative"; the caller's ticker wins. Failure → `unparseable_claim`.
2. **Gather.** Numeric: the evidence store (optional), then T04 with `sec_xbrl` + `fmp` by default (`yahoo`, `alphavantage` by name; one call, annual or quarterly, `years` back to the claimed year plus one earlier year so a period slip is detectable). Qualitative: the evidence store and T02. A provider that fails is disclosed in `notes`.
3. **Compare** (`fc_compare.compare_value`). Equality is within the **1 %** statement tolerance, *widened to the claim's own rounding* (`$1.2 billion` is precise to ±$0.05 billion) but never beyond `max_rounding_tolerance_pct` (5 %), so "about $2 billion" cannot match $2.4 billion. A miss is then explained: scale → sign → other period → plain contradiction.
4. **Judge** (`fc_compare.judge`). Votes are per **origin**, not per record: two records from one origin are one vote, and one contradicting record outweighs a supporting one from the same origin.
5. **Qualitative claims only** use a model (`judge` route) to say supports / contradicts / neutral for each of at most 6 passages. The model must **quote** the deciding words and the quote must appear **verbatim** in the passage (whitespace-tolerant); otherwise the judgement is discarded as neutral. Confidence is capped (`qualitative_cap` 0.8).

## Independence (`config/source_origins.yaml`)

An origin is one originating pipeline. Channels that relay it (Yahoo's API and finance.yahoo.com; FMP's API and site) share one origin and **count once**. An unlisted host is its own origin named `domain:<host>`; subdomains of a listed host belong to it. `news.yahoo.com` is deliberately **not** Yahoo Finance's data (it syndicates others).

> **What "independent" means here, and what it does not.** FMP, Yahoo and Alpha Vantage all start from SEC filings. They are separate origins because each runs its own extraction and standardisation, so agreement with SEC checks that *no one mangled the filing*; it does not re-audit the company. The verdict says "independent origins", never "independently audited" (TD-089).

## Confidence (of the verdict, not of the claim)

Base = mean source-tier weight (`source_tiers.yaml`: 1.00 / 0.85 / 0.70 / 0.50 / 0.25) of the origins that decided it. Verified: + 0.05 per origin beyond two, capped at 0.97. **One deciding origin** (support *or* contradiction): capped at 0.75 if that origin is primary (SEC/issuer), 0.5 otherwise. `sources_disagree`: at most 0.25. `unverifiable_no_evidence` / `unparseable_claim`: 0. These are policy defaults, not measurements (TD-088).

## Errors

An uncheckable claim is a **verdict**, not an exception. `LLMError` propagates only if every model route failed while reading the claim; a model failure on one passage is a note on that passage. Invalid arguments are rejected by the registry.

## Wiring

```python
FactCheckerTool(
    LlmClaimParser(router),          # task class "extract"
    financial_data_api_tool,         # T04 (or anything with `async run(args) -> ToolResult`)
    search=web_search_tool,          # T02, qualitative claims
    entailer=LlmEntailer(router),    # task class "judge"
    store=evidence_store,            # optional EvidenceStoreAPI (read-only)
)
```

`EvidenceStoreAPI` (`numeric(ticker, metric)`, `passages(ticker, query)`) is the read side of the run's evidence store; the store itself and the composition root arrive with P19/P23 (TD-086). Until then the tool runs on T04/T02 alone.

## Not supported (disclosed)

Derived figures (growth, margins computed from two lines) are not recomputed through T12 (TD-087); a qualitative claim is judged on search snippets, not full pages (TD-090); fiscal labels follow each provider's convention, so a calendar-year phrase about a non-calendar filer can be misread (TD-091); the entailment judge has not been benchmarked (TD-092).
