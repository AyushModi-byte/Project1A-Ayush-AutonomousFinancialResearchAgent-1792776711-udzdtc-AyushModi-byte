# Tool T12 — `calculation_engine`

Deterministic finance arithmetic with a full audit trail. **No number in an ARA-1 report is computed
by a language model**: the model names a calculation and supplies evidence-backed operands; this
tool returns the result, the formula, every operand with its evidence id, the intermediate steps and
any warnings. Implemented in P14. Requirements: PRD §42 (REQ TOOL-012); Blueprint §6 T12.

| Field | Value |
|---|---|
| **Purpose** | Growth, margins, returns, leverage, coverage, valuation multiples, DCF scenarios, statistics and ranking — exactly, and traceably. |
| **Use when** | Any derived figure in a report: a growth rate, a margin, a multiple, a rank, a scenario value. |
| **Do not use for** | Fetching data (T01–T05, T08) or judging what a number means. It never says what a company is "worth". |
| **Modules** | `tools/calculation_engine.py` (tool, `calculate()`, `DecimalCalculator`), `calc_models.py` (arguments/result), `calc_support.py` (Decimal context, `Calc`, `bind()` validation), `calc_formulas.py`, `calc_dcf.py`, `calc_stats.py` (the arithmetic), `calc_registry.py` (formula table + docs loader), `formulas.yaml` (definitions, references, verification). |
| **Timeout / cache** | 10 s; **never cached** (`cache_class: calculation` → `config/ttl.yaml: null`). Recomputing is cheaper than a stale answer keyed on a near-miss argument hash. |
| **Quota** | None: local, `cost_requests: 0`, no provider. |
| **Unlock** | After Challenge 6 in progression mode — but Challenge 4 expects it (ERROR_LOG E7), so the default run mode (ADR-012) keeps it available. |
| **Fallbacks** | None needed (pure). A `CalcError` is surfaced, never retried, never replaced by a guess. |

## Input (`CalculationArgs`)

```json
{
  "calculation_type": "margin",
  "inputs": {
    "net_income": {"value": "72361", "unit": "currency", "currency": "USD", "scale": "millions", "evidence_id": "E7"},
    "revenue":    {"value": "245122", "unit": "currency", "currency": "USD", "scale": "millions", "evidence_id": "E9"}
  },
  "params": {"kind": "net"},
  "entity_id": "MSFT"
}
```

*(Illustrative figures for the shape only — nothing here is used in code.)*

* **`inputs`** — each operand is a `Quantity` plus **`evidence_id`** (required: an unsourced operand
  is rejected), an optional `period` and an optional `tier`.
* **`params`** — selectors (`kind`, `basis`, `statistic`, `target`, `order`) and **stated
  assumptions** (`years`, `wacc`, `terminal_growth`, `growth_rate`/`growth_rates`/`forecast_years`,
  `percentile`). Assumptions are recorded on the result verbatim and are never estimated.
* Statistics and rankings take *labelled entries* (`{"AAPL": …, "MSFT": …}`) as `inputs`.

## Output

`ToolResult.data = CalculationData { record: CalcRecord, sensitivity?, statement_tag }`.

* `record.result` — a `Quantity` (unit, scale, currency). Fractions (growth, margins, returns) are
  `ratio` **fractions** (0.125 = 12.5%); a percentage step is also recorded. Quotients and powers are
  kept to 12 decimal places; sums and differences are exact.
* `record.formula` — the human-readable formula text from `formulas.yaml`.
* `record.input_evidence` — operand name → evidence id; `record.input_evidence_ids` — the set.
* `record.steps` — every intermediate value in order, with its expression (e.g. unit normalisation,
  the average balance, NOPAT, EV, terminal-value share).
* `record.warnings`, `record.assumptions`, `record.version` (engine version), `record.period`.
* `statement_tag` — `CALCULATION`, or **`INTERPRETATION` for a DCF** (a scenario under stated
  assumptions, never a valuation or recommendation; CLAUDE.md §0.7).
* `provenance` — one `calculation` entry; its tier is the weakest `tier` supplied on any input
  (1 when none was supplied — it then says nothing about input quality; use `input_evidence_ids`
  to walk back to the evidence).

## Formulas

All definitions, guards, references and the verification record are in `tools/formulas.yaml`
(29 formulas); the loader fails the process if the file and the registry disagree.

| `calculation_type` (variant) | Formula | Key guards |
|---|---|---|
| `growth_yoy` / `growth_qoq` | `current / prior − 1` | prior ≤ 0 → error; periods ~1 year / ~1 quarter apart; a quarter is not compared with a year |
| `cagr` (`params.years`) | `(end / begin)^(1/years) − 1` | begin ≤ 0 → error; `years` = periods *between* values |
| `margin` (`gross`/`operating`/`net`) | `profit / revenue` | revenue ≤ 0 → error; gross > revenue → error; >100% warns |
| `ebitda` / `ebitda_margin` | `operating income + D&A`; `EBITDA / revenue` | D&A supplied positive; always warns non-GAAP |
| `roe` / `roa` | `net income / average(equity or assets)` | balances > 0; no opening balance → closing used and warned |
| `roic` | `NOPAT / average invested capital` | one of `nopat` or `operating_income`+`tax_rate`; tax ∈ [0,1) |
| `free_cash_flow` | `OCF − capex` | **negative capex rejected** (it would be added back) |
| `leverage` (`debt_to_equity`/`net_debt_to_ebitda`) | `debt / equity`; `(debt − cash) / EBITDA` | equity/EBITDA ≤ 0 → error; net cash warns |
| `coverage` | `EBIT / interest expense` | interest = 0 → "undefined, not infinite" |
| `pe_ratio` (`ttm`/`forward`) | `price / EPS` | EPS ≤ 0 → error; forward warns it is an estimate |
| `ev_ebitda` | `(cap + debt + preferred + NCI − cash) / EBITDA` | EBITDA ≤ 0 or EV ≤ 0 → error; omitted parts warn |
| `efficiency_ratio` | `noninterest expense / (NII + noninterest income)` | banks only; lower is better |
| `basis_point_delta` | `(to − from) × 10000` | ratio or percent, same unit |
| `dcf` | explicit-period PV + Gordon terminal value | `terminal_growth < wacc`; base FCF > 0; assumptions mandatory; optional WACC × g grid |
| `summary_statistics` (`mean`/`median`/`stdev`/`percentile`/`min`/`max`) | sample stdev (n−1); percentile by linear interpolation | n ≥ 2 for stdev; same unit for all entries |
| `peer_ranking` | competition rank (1, 2, 2, 4) | target must be an entry; ties warn |
| `ratio` | `numerator / denominator` | denominator ≤ 0 → error |

## Validation (before any arithmetic)

* **Names** — unknown or missing inputs are errors that list what the formula takes.
* **Units** — each operand's unit family is checked (`money`, `per_share`, `shares`, `fraction`);
  operands that must be comparable share unit **and currency** (USD vs EUR is an error). Scale is
  *normalised* (millions + billions → units, recorded as a step), percent → fraction (a step).
* **Periods** — when both operands carry a `Period`: YoY/QoQ spacing and length, same-period for
  flow ratios, balances at the flow's end (and opening balance at its start) for returns. An
  operand with no period computes with a visible warning.
* **Numbers** — non-finite or implausibly large (≥ 1e21) values are rejected; the arithmetic runs in
  a 34-digit `Decimal` context that **traps** invalid operations, division by zero and overflow, so
  a failure is a `CalcError`, never NaN/inf. A result is never `None`-for-"unknown": the tool raises.

## Peer comparison hook

`DecimalCalculator` implements `compute(operation, inputs) -> Decimal | None` (the contract in
`tools/peer_derived.py`) over the **same** growth and ratio formulas; it returns `None` where the
tool would raise `CalcError`. `PeerComparisonTool.create()` wires it by default, so T09's growth and
segment-margin cells are computed rather than skipped (TD-069). It receives plain numbers: unit and
period checks stay with T09's comparability logic (TD-075).

## Testing

| Suite | What it proves |
|---|---|
| `tests/unit/test_calc_formulas.py` | Hand-worked known values for every formula; every guard; unit, currency, scale and period validation; per-input evidence. |
| `tests/unit/test_calc_properties.py` | Hypothesis (derandomized) invariants per formula — constant series growth = 0, margins bounded by inputs and scale-free, FCF ≤ OCF, DCF falls with WACC / rises with growth, sensitivity grid monotone, ranks in range and permutation-invariant, Decimal-vs-float parity (≤ 1e-9), exactness where float is not. A meta-test fails if any registered formula lacks a property test. |
| `tests/unit/test_calculation_engine_tool.py` | Tool contract, strict schema, registry/unlock, executor path (a `CalcError` is an error result, one attempt), `formulas.yaml` ↔ registry drift detection, the T09 adapter. |
| `tests/component/test_peer_comparison_component.py` | T09 growth and segment margin now computed through the engine and re-derived independently. |

A 26-mutation check (sign flips, off-by-one exponents, removed guards, changed tolerances, scale
and percent handling, tier choice) was run: 25 caught; the one survivor is an equivalent mutant
(`x * 1`). Two mutations first reported as survivors or "not found" were artefacts of the script
(it altered a step's text, or its pattern missed) and were re-run by hand and caught.

## Limitations (see TECHNICAL_DEBT TD-074 to TD-078)

No derived-Q4, trailing-twelve-month sum or calendarisation operation yet; DCF is end-of-year
discounting with a Gordon terminal value only; invested capital for ROIC is the caller's definition;
period tolerances and the 75% terminal-value warning are policy defaults, not measurements.
