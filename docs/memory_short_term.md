# Short-term memory — the context manager

`memory/context_manager.py` (P18; PRD §23; Blueprint §7; MEM-001). Working memory for **one research session**: it holds what the agent needs to decide its next move and builds the context for each model call inside a token budget. Long-term recall is separate ([memory_semantic.md](memory_semantic.md)); this layer is discarded when the session ends, after write-back.

## What it holds

| Item | How it is treated |
|---|---|
| **Query** | Verbatim, always in the prompt. |
| **Assumptions** | One compact line each (id, dimension, chosen value, confidence). |
| **Plan** | One line per step with its status (`pending` / `in_progress` / `done` / …); `set_plan` replaces it and keeps the statuses of steps that survive. |
| **Pinned findings** | `pin(text, evidence_ids, calc_ids)`. **Never summarised, never dropped**, verbatim in every prompt until `unpin`. If they cannot fit, `ContextBudgetError` is raised and the pin is refused — nothing is silently truncated. |
| **Step summaries** | `record_step(step_id, text, …)` after each completed step. The most recent `keep_recent_steps` (2) stay verbatim. |
| **Rolling summary** | Older step summaries folded into one text, *verified* to keep every figure (below). |
| **Evidence store** | Normalised `Evidence` (`add_evidence`) and chunked tool output (`ingest_tool_output`). Only a **digest** reaches the prompt; `evidence(id)` returns the full record. |

## The prompt (`build_prompt()`)

Sections in a fixed order — Query, Assumptions, Plan, Pinned findings, Progress so far, Evidence digest — and a `ContextPrompt` that says how many tokens it used (`tokens`, `sections`), the estimator that counted them (`counter`), whether history was summarised, which evidence ids the digest shows, which were left out (`omitted_evidence_ids`) and which figures were left out (`omitted_facts`). Building is deterministic: the same state gives byte-identical text.

## Token budget (`config/context.yaml`)

`context_tokens` is the budget of **one model call** (12,000 by default — modest on purpose, because the binding free-tier limits are per minute: Groq 8,000 tokens a minute). The split is PRD §23's, configurable:

| Share | Meaning here |
|---|---|
| **10 % generation** | Reserved. The **input budget** is 90 %; no prompt exceeds it (tested, including under a property test). |
| **20 % prompt + tools** | The nominal share of the fixed block (query, assumptions, plan, pins) plus `tool_schema_tokens` (1,200 reserved for tool schemas). Exceeding 20 % is allowed and warned; exceeding the *input budget* is `ContextBudgetError`. |
| **40 % primary data / 30 % supporting evidence** | The digest gets whatever the history leaves of the input budget, split **40 : 30** between sources of tier ≤ 2 (`primary_max_tier`) and the rest; room one side does not use passes to the other. With a 20 % history this is exactly 40 / 30. |

**Token estimation.** There is no tokenizer that matches every provider ARA-1 routes to (Groq gpt-oss and qwen, Gemini), and `tiktoken` downloads its vocabulary on first use, which offline tests forbid. So the default is a **characters-per-token heuristic**, `ceil(chars / 3.5)`, set below the ~4 of English prose because financial text is dense in digits and identifiers. It is **disclosed on every prompt** (`counter`), and `CalibratedCounter.observe(chars, provider_tokens)` learns the true ratio from the token counts providers report, never dropping below 80 % of the heuristic. Anything with `name` and `count` (a real tokenizer, a provider endpoint) can replace it. The heuristic has not been measured against the providers (TD-098).

## Progressive summarisation (`maintain()`, run by `record_step`)

Trigger: the **history** (everything except the digest) exceeds `summarize_at` = **60 %** of the budget. Then:

1. Steps older than the last two are folded, with any existing rolling summary, into a new rolling summary.
2. If the history is still above `compact_to` (40 %, so the next trigger is not immediate), the remaining steps are folded too.
3. If the *minimal* summary still exceeds the trigger, the oldest facts leave the prompt, one at a time, until it fits. This is the only way a figure ever leaves, and it is **recorded**: `omitted_facts` on the prompt, `omitted_fact_keys` in the snapshot, and a warning. The evidence stays in the store.

The digest, not the history, absorbs growth in evidence: it is a budgeted *view*, so ingesting more evidence never triggers a summary.

### The retention rule (deterministic)

> A summary may be shorter, never less sourced.

Every figure in the material is a `FactRef`: the figure, its value in base units, and the evidence / calculation ids in its sentence. A summary is accepted only if every required fact reappears in it: a figure of the **same value** (`$1.2 billion` = `1,200 million`) **with all its ids in the same sentence** (`memory.context_summary.missing_facts`). So rounding (`$282 billion` for `$281.7 billion`), dropping `[E4]`, or moving the id to another sentence all fail.

Two summarisers: `ExtractiveSummarizer` (default) keeps the original sentences that carry figures or ids — it never rewrites, so it cannot lose a fact — and falls back to one line per fact when still too long. `LlmSummarizer(router)` (task class `extract`) is a *proposal*: a summary that fails the check is retried once with the lost facts named, then replaced by the extractive one; a model error does the same.

**Unsourced figures are refused at the door.** A sentence with a figure but no id (neither in the sentence nor on the item) raises `ContextError`: a number without a source cannot be kept honestly. When an item carries ids but a sentence does not, the ids are written into the sentence (`with_inline_ids`) so figure and source always travel together. A *figure* is a currency amount, a percentage, a scaled number, or a number with a thousands separator or decimal point (`ara/figures.py`); bare integers such as years and counts are not facts (TD-097).

## The evidence digest

One line per evidence record (`E12 T1 MSFT Revenue FY2025: 281,724 million USD (sec.gov)`) or per chunked document (`E5..E17 T2 web_search: <lead> (13 chunk(s))`). Selection is **source-diversity aware**: sources take turns, so one chatty source (forty news chunks) cannot crowd out a filing; within a source, evidence cited by a pinned finding or a recent step comes first, then better tier, then newer. Output is ordered by tier then recency. `select_diverse` skips (never truncates) a line that does not fit.

## Large tool output

`ingest_tool_output(tool, payload, provenance)` serialises the payload deterministically, splits it with the configured chunker (`ingest.chunk`), stores each chunk as a textual `Evidence` with a new id (verbatim, so extraction confidence is 1.0), and returns an `OutputDigest` (`evidence_ids`, `digest`, `tokens_original`, `tokens_digest`). Ingesting identical output again returns the first digest. Turning raw output into normalised numeric evidence is P27's job; this layer keeps the text retrievable and the prompt small.

## Session lifecycle

`ContextManager(query, …)` creates; `snapshot()` returns an immutable, JSON-serialisable `ContextSnapshot` (everything held, including evidence and omitted-fact keys); `ContextManager.restore(snapshot, …)` rebuilds an identical manager (same prompt); `discard()` empties it and any later call raises `ContextError`. `add_write_back(name, hook)` registers async hooks that receive the snapshot; `close()` runs them all (one failing hook does not stop the others), then discards. **If any hook fails the session is kept** and the `WriteBackReport` says which, so the write can be retried; `discard()` drops it anyway. P19 (semantic) and P20 (episodic) register their hooks; none exists yet (TD-099).

## Errors

`ContextBudgetError` — what cannot be dropped does not fit (a query too large for the budget, a pin that would overflow, a history that was never `maintain()`ed). `ContextError` — an unsourced figure, a conflicting evidence id, a discarded session.

## Not done (disclosed)

Nothing constructs a `ContextManager` in a run yet; the planner and executor will (TD-099). The token estimator is a heuristic (TD-098). A bare integer is not treated as a fact (TD-097). The relevance of evidence to the *current step* is not scored — the digest ranks by citation, tier and recency, not by similarity to the query. Model summaries are exercised with scripted replies and a fake router, not a live model.
