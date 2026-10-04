# Tool T04 — `financial_data_api`

Structured financial statements and ratios from four providers, normalised to one canonical form,
with a cross-provider discrepancy report. Implemented in P08. Spec fields follow Blueprint §6;
requirements SYN-006, ERR-002 (fallback members), PRD §35, §36, §52.

| Field | Value |
|---|---|
| **Purpose** | Statements (income, balance, cash flow) and ratios, annual or quarterly, unit-safe and period-safe. |
| **Use when** | A report needs a structured number or a trend; prefer a full-statement pull. |
| **Do not use for** | Narrative, risk factors, segment disclosures (T01 `sec_filing_search`), prices/news. |
| **Modules** | `tools/financial_api.py` (tool), `fin_fmp.py`, `fin_xbrl.py`, `fin_yahoo.py`, `fin_alphavantage.py` (adapters), `fin_providers.py` (profiles, metering, HTTP), `fin_metrics.py` (canonical table), `fin_normalize.py` (units, fiscal calendar), `fin_assemble.py` (align, derive), `fin_reconcile.py`, `fin_models.py` |
| **Timeout** | 30 s (providers run concurrently). |
| **Cache** | Chosen **per call** by the tool (`cache_class_for`): annual 30 d, quarterly 7 d. |
| **Fallback** | `providers` names the chain members in preference order; P34 walks it (ADR-037). Tool-level fallbacks in the manifest: `sec_filing_search`, `vector_db_search`. |

## Providers

| Provider | Tier | Official | Key | Allowance | Coverage observed 2026-10-05 |
|---|---|---|---|---|---|
| `fmp` (primary) | 2 | yes | `FMP_API_KEY` | 250 requests/day (counted locally) | 5 periods max (`limit` > 5 → HTTP 402) |
| `sec_xbrl` | **1** | yes | none (UA + `SEC_CONTACT_EMAIL`) | 10 req/s published, 5 used | full history; **no fiscal Q4 flows** |
| `yahoo` | 2 | **no** | none | none published; own cap 1 req/s | ~4 annual, ~5 quarterly periods |
| `alphavantage` | 2 | yes | `ALPHAVANTAGE_API_KEY` (not configured) | 25 requests/day; ships `enabled: false` | statements cost one request each |

`tier`, `official`, `priority` and `exact_dates` travel on every `ProviderReport`. Yahoo is **not**
the `yfinance` package (ADR-032): it is the unauthenticated endpoint that package wraps, called with
`httpx` and an honest `ARA-1` User-Agent. It is unofficial; its figures are never presented as a
supported feed.

## Input (`FinancialDataArgs`)

Required — the source's four fields: `ticker`, `statement_type` (`income|balance|cashflow|ratios`),
`period` (`annual|quarterly`), `years` (1–10). Optional extensions: `providers` (default `["fmp"]`;
no repeats), `metrics` (canonical names to keep), `reconcile` (default true).

`years` for quarterly means four periods per year. A request beyond what a provider returns is
reported as `limited_by`, never silently cut.

## Output (`FinancialData`)

* `providers[]` — per provider: tier, official, `ok | partial | error`, periods requested/returned,
  period ends, URL (never the key), `retrieved_at`, `limited_by`, and for a failure its
  `error_class` and message.
* `periods[]` — each a `Period` (start, end, `FY2025`/`FY2025Q3`, **fiscal convention**) plus
  `start_estimated` and `label_source`.
* `datapoints[]` — `metric` (canonical), `quantity` (`Quantity`: value in **base units**, unit,
  scale `units`, currency), `period_end`, `fiscal_label`, `provider`, `source_field` (the provider's
  own field or XBRL concept, or `derived: <formula>`), `gaap`, `derived`, `reported_scale`,
  `reported_period_end`, and for SEC points `accession`, `filed`, `restated`.
* `reconciliation[]` — per metric and period that ≥ 2 providers returned (below).
* `missing_periods[]`, `notes[]`, `normalizer_version`.

Statuses: `ok`; `partial` when any provider failed or came back short, a period is missing, or no
datapoint matched. All providers failing **raises** the first one's own typed error.

### Provenance

`ToolResult.provenance`: one entry per provider (tier, URL, `retrieved_at`, `as_of` = latest period
returned) and one per SEC accession a datapoint cites (accession, filing as-of). Each datapoint names
its provider and source field; SEC datapoints name their filing. The executor caches `data` only
(TD-031), so a cache hit has no `provenance` — the datapoint fields above are what a citation is
rebuilt from.

## Normalisation rules

Each was forced by a real payload, not assumed (docs/API_VIABILITY.md §5, §7, §14).

| Rule | Why (observed) |
|---|---|
| **Base units, exact `Decimal`.** `331839000000`, never "331.8 in billions". `reported_scale` keeps what the source *displayed*. | Yahoo shows `331.84B` for Microsoft and `-14.4M` for Palantir lines; Microsoft's 10-K prints `331,839` under "(In millions)", Palantir's `4,475,446` under "(in thousands)". |
| **Cash outflows are positive = spent** (`CapitalExpenditure`, `DividendsPaid`, `StockRepurchased`). | FMP and Yahoo report `capitalExpenditure: -115948000000`; SEC XBRL and Alpha Vantage report it positive. Unflipped, agreeing sources differ by 200%. |
| **Ratios are fractions** (`Unit.RATIO`: 0.69). | FMP publishes `dividendYield` (0.0071) *and* `dividendYieldPercentage` (0.71) in one payload; a cross-check notes drift. |
| **A currency figure with no stated currency is dropped and noted**, never defaulted to USD. | A euro filer labelled dollars is the unit confusion this tool exists to prevent. |
| **Periods join by end date within 7 days**; the canonical end comes from the most trusted provider. | Yahoo snaps 52/53-week ends to month end: Apple 2025-09-27 → `2025-09-30`, NVIDIA 2026-01-25 → `2026-01-31`. |
| **Fiscal convention from exact-date providers only.** | Yahoo's month-end dates would make every filer look like it ends on a month boundary. |
| **Label = provider's, else derived** (`FY` = year the fiscal year ends in). | The derivation was checked against every label FMP recorded for MSFT, AAPL and NVDA. Some retailers name years by their *start*; where a provider states a label it wins. |
| **Display strings are checked for rounding, not equality.** | Yahoo's `fmt` rounds to two decimals: raw EPS `0.176` is shown `0.18` (2.3% off); a flat 1% check called that a disagreement. |
| **Derived values are marked** (`derived`, formula in `source_field`). | Free cash flow = operating cash flow − capex, and margins/current ratio from two lines, where a provider omits them. Never overwrites a value the provider sent. |
| **XBRL: latest `filed` value wins; `restated` when filings disagree**; Q4 flows are not derived. | `fy`/`fp` describe the *filing*, not the period (T01); a derived Q4 would be a calculation shown as a reported figure. |

## Reconciliation (`tools/fin_reconcile.py`)

A **report, not a verdict** (PRD §35; differences are shown, never averaged or asserted equal).
Reference = most trusted provider present (lowest tier, then priority); every percentage is relative
to it. Thresholds are the audited ones: **1%** conflict, **5%** cross-source flag (ledger A-27).

| Status | Meaning |
|---|---|
| `match` | within 1% |
| `minor` | 1–5% |
| `flagged` | over 5%: review manually |
| `scale_mismatch` | a power of 1,000 apart (100 for ratio units): a units error, not a dispute |
| `sign_mismatch` | equal magnitude, opposite sign: a cash-flow convention |
| `not_comparable` | a provider-defined metric (EBITDA, total debt, FCF) differs: possibly a definition |

A metric one provider lacks produces no row (missing-period pairs are not conflicts).

### What the real data shows (recordings of 2026-10-05, annual income, 5 years)

| Company | Providers | Compared | Match | Differences |
|---|---|---|---|---|
| MSFT | FMP, SEC, Yahoo | 81 | 78 | D&A FY2025 13.8% and FY2024 6.0% (FMP 34.15B vs Yahoo 29.43B); EBITDA FY2025 2.9% (definition) |
| AAPL | FMP, Yahoo | 66 | 64 | EBITDA FY2023, FY2022 (definition) |
| NVDA | FMP, Yahoo | 68 | 64 | **FY2023 operating income 4.224B vs 5.577B (32%)**; operating expenses 12.2%; EPS 2–2.4% |
| PLTR | FMP, SEC, Yahoo | 81 | 75 | EBITDA 14–59% (definition); FY2023 EPS 1.4–2.3% (SEC reports 0.10, FMP 0.0977, Yahoo 0.100146) |

Core lines (revenue, gross profit, operating income, net income, tax) agree within 0.5% across all
three providers for MSFT in every year (exactly, for FY2026 revenue: 331,839,000,000). The NVDA, D&A and EBITDA gaps are *reported*, and their cause
(restated basis, definition) is **not** investigated here — that is synthesis' job (P28–P29).
`tests/component/test_fin_tool.py` pins exactly this set so the report neither loses a real
divergence nor invents one.

## Errors

| Situation | Exception | Class | Attempt outcome |
|---|---|---|---|
| Unknown / non-US / premium-only symbol (FMP **402**, Yahoo empty **200**, not in SEC registry) | `EntityNotFoundError` | quality | `data_quality` |
| FMP daily allowance spent (local count, 429, or a limit message) | `QuotaExhaustedError` | quota | `budget_exhausted` → chain skip |
| Invalid key (FMP 401), Alpha Vantage demo key on a non-IBM symbol, plan restriction | `ToolAuthError` | permanent | `auth_error` |
| Provider disabled in `config/budgets.yaml` / key missing | `ConfigError` | permanent | — (chain skip) |
| Yahoo or generic 429 | `ToolRateLimitError` | transient | `rate_limited` |
| 5xx / connection failure / timeout | `ToolUnavailableError` / `ToolTimeoutError` | transient | `server_error` / `timeout` |
| Payload not the expected shape (no usable row) | `SchemaValidationError` | permanent | `malformed` |
| Right concepts, no usable period (e.g. no quarterly periods) | `DataQualityError` | quality | `data_quality` |

**Schema drift → malformed + salvage.** A row without a usable date is skipped and counted
(`salvaged`); a non-numeric value costs one datapoint; a field absent from every row is named
("schema drift suspected: …"); only a payload with *no* usable row raises. **Missing periods →
partial result**, flagged. A failed secondary provider is reported and the others still answer;
a non-`AraError` exception is a defect and propagates.

## Metering and compliance

The tool declares **no executor-level provider** (`provider: null`, `cost_requests: 0`): one call can
touch FMP, SEC, Yahoo and Alpha Vantage and the executor can bill only one, so billing FMP there
would refuse an SEC-only call once FMP is spent (ADR-033). Each adapter's `ProviderGuard` checks the
shared governor *before* a request and counts it *after* — including a request that timed out. A
credential in a query string never reaches an error message or a recorded URL. SEC calls reuse T01's
client, so the User-Agent and pacing of SEC-003 apply unchanged.

## Tests

Unit: `tests/unit/test_fin_{normalize,metrics,reconcile,assemble,providers,fmp,yahoo_av,xbrl_adapter}.py`
and `test_financial_api_tool.py`. Real recordings: `tests/component/test_fin_tool.py` (acceptance,
parity, scale, sign, alignment, quota, failure isolation). Pipeline:
`tests/integration/test_fin_pipeline.py`. Live: `ARA_LIVE=1 pytest -m live tests/component/test_fin_live.py`.
Cassettes: `tests/fixtures/financial_data_api/` (recorded by `python -m scripts.record_fin_cassettes`;
real bodies unmodified; contact address replaced; the FMP key is scrubbed from every URL).

## Known limits

FMP's free plan caps history at 5 periods and US companies; longer trends come from `sec_xbrl`.
Yahoo gives ~4 annual periods and may change or throttle without notice (TD-035). Alpha Vantage is
disabled and unkeyed (TD-036). The fiscal-label rule is the year the fiscal year *ends* in; P27's
`synthesis/temporal.py` will own the full calendar (TD-037). Quarterly SEC flows omit Q4 (TD-038).
Definition differences (D&A, EBITDA, total debt) are reported, not resolved (TD-039).
