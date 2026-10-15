# Fallback chains (P34)

When a whole tool call fails, ARA-1 tries the next source, says so, and charges confidence for it
(PRD §52; Blueprint §6 "Fallback chain" and §9). The chain of every tool is data in
`config/fallbacks.yaml` (`tool_chains`); `agent/fallback_chains.py` walks it.

## What a chain step is

| kind | executed by | example |
|---|---|---|
| `variant` | `ChainWalker`: the **same tool** called again with other arguments, so the answer is the tool's own output model | `financial_data_api` with `providers: [sec_xbrl]` after FMP failed |
| `memory` | the step executor's memory gate, which runs *before* the call (`agent/exec_io.py`) | a stored transcript |
| `internal` | the tool itself, which reports it (a `fallback` status with its own penalty) | FinBERT to VADER in `news_sentiment` |
| `unimplemented` | nobody: it is in the Blueprint chain, not built, and names its debt entry | EDGAR full-text search (TD-034) |

Why only same-tool variants run: a substitute from *another* tool would arrive in that tool's shape,
and the evidence normalizer reads a call by its tool name (ADR-117). Translating it needs an adapter
per pair; none exists, and a wrong-shaped payload under the primary's name is exactly the unlabelled
substitution CLAUDE.md §0.2 forbids. Those links are declared `unimplemented` (TD-185).

## The shipped chains

| tool | executable steps | declared, not executed |
|---|---|---|
| `sec_filing_search` | `xbrl_facts` (needs `concepts`; drops the document), memory | EDGAR full text (TD-034), web on sec.gov (TD-185) |
| `web_search` | `other_providers` (those the call did not name), memory | Brave/SerpAPI (TD-044) |
| `financial_data_api` | `sec_xbrl`, `yahoo`, `alphavantage`, memory | |
| `earnings_transcript` | `web`, `sec_filings` (material: *not a transcript*), memory | |
| `news_sentiment` | memory; `vader` internal | GDELT tone (TD-056) |
| `company_profile` | memory; `sec_only` internal | Yahoo `info`, web (TD-061) |
| `peer_comparison`, `vector_db_search`, `vector_db_store`, `report_generator`, `fact_checker` | internal steps (and memory for peers) | |
| `calculation_engine` | none: pure and local, and a second implementation of a formula is a defect, not resilience | |

## When the chain runs, and when it does not

The walker wraps the runner (outermost, over the fault injector, so an injected fault is a real
failure to it). A call that succeeds passes through. A failed call is classified by the error policy
from its last attempt, and **does not walk** when the recovery for that kind is a run stop, a replan,
or a reasoning/synthesis action (`walk.skip_actions`). A missing entity is tried once elsewhere
(`walk.max_steps_by_kind`), at most four steps are tried (`walk.max_steps`).

A step is **skipped, not attempted**, when it would repeat what was already tried: `minus_tried`
removes the list values the call or an earlier step used (a `web_search` that already named all
three providers has nothing left), `requires` names arguments the call must have, and a variant
identical to the original is skipped. Each skip is an event with its reason.

Each variant is a logical call: it goes through the same pipeline as any call (cache, breaker,
budget, limiter, retry), so it is charged to the run budget and its provider's quota. If the *run*
budget is exhausted the walk stops and the original failure stands; an exhausted *provider* quota is
one more failed step and the walk moves to a different provider.

## What a served fallback says

The result keeps the primary's tool name, with:

* `status = fallback`, `served_by = "<tool>:<step>"`;
* `confidence_penalty = max(step penalty, failing kind's penalty, the substitute's own)` - the larger
  of the two tables, never the sum, because one substitution is one loss of confidence (TD-178
  reconciled, ADR-117);
* `disclosure`: what failed (kind and message), what served, what it cost, and that a cached
  substitute came from cache;
* `material`: true when the substitute is materially worse, so the section it feeds is flagged and
  gets a `DegradationNote` through the existing weak-section path (`graph/gap_confidence.py`); a
  cheap substitute only lowers confidence;
* the full attempt trail - the failed attempts of the primary and of every link, then the success -
  numbered from 1 (the most recent 20 if there are more; the spans hold the rest).

The step executor shows the model `served_by` and a `NOTE:` with the disclosure.

## The one re-fetch

A response that fails validation (`malformed`) is asked for once more before the chain is walked
(Blueprint §9; `refetches: 1` in `config/error_policy.yaml`). A usable second response is returned
with a disclosure and no penalty - it is the tool's own data - and the first failure is recorded as
recovered. If the second also fails, both are on the trail and the chain walk goes on. This applies
to every tool, with or without variant steps.

## Exhaustion

If no step serves, the original failure is returned with `fallback chain exhausted: <steps tried>`
appended to its error and the steps' attempts on its trail. Nothing is invented. The step executor
then degrades the step as for any failed call.

## Metric AB-2

A call that failed and then produced data inside itself used to leave no error record. Now
`ErrorHandler.recovered_in_call` records the failed attempts of a *successful* call, one per tool and
kind, marked recovered by `retry:<tool>` or `fallback:<served_by>`. An error is recovered if and only
if a retry or a fallback yielded data.

## Records

`ChainWalker.events` holds one `FallbackEvent` per link considered (`served`, `failed`, `skipped`,
`stopped`); each is also logged (`fallback_step`) and traced as a `fallback` span.

## Limits, stated

* Every penalty and `material` flag is a policy default, not a measurement (TD-188, TD-049).
* Cross-tool links are not executed (TD-185); memory is not re-run after a failure (TD-186).
* A variant shares the primary's tool name, so a circuit open for the tool refuses it too (TD-187).
