# Tool T05 — `news_sentiment`

Recent news on a company or topic, scored **locally** (FinBERT, with VADER as the floor), with
per-article summaries and sample statistics. Implemented in P11. Spec fields follow Blueprint §6;
requirements PRD §19 (T05), §40 (sentiment–fact alignment, which consumes this output in P27),
§34 (source tiers), ERR-002 (fallback members).

| Field | Value |
|---|---|
| **Purpose** | What recent coverage *says* about a subject, as evidence about coverage — never a recommendation or a price prediction. |
| **Use when** | A report needs the tone of recent news, or a sentiment figure to set against the facts (Challenge 5, "struggling" news vs strong growth). |
| **Do not use for** | Facts. A score says how articles read; a figure comes from T01/T04. |
| **Modules** | `tools/news_sentiment.py` (tool), `sentiment_models.py`, `sentiment_scorers.py` (FinBERT, VADER, the fallback policy), `sentiment_text.py` (language, de-duplication, lead paragraph), `sentiment_summary.py` (grounded model summaries), `sentiment_aggregate.py` (statistics), `sentiment_assemble.py` |
| **Config** | `config/sentiment_lexicon.yaml` (finance additions to VADER), `config/fallbacks.yaml` (`news_sentiment` chain), `settings.sentiment_backend` (`finbert` default, or `vader`) |
| **Timeout** | 60 s. FinBERT's first load is slower; if it cannot load the tool falls back rather than wait. |
| **Cache** | `news_sentiment`, 6 h, keyed on the validated arguments. |
| **Quota** | Executor-level provider is **unset** (ADR-045): retrieval is a `web_search` call whose Tavily adapter spends one credit; scoring is local and free. Page reads use the local `webfetch` allowance. |
| **Fallback** | Manifest: `web_search`, `vector_db_search`. In-tool: FinBERT → VADER (below). |

## Input (`NewsSentimentArgs`)

| Field | Default | Notes |
|---|---|---|
| `query` | required | 2–400 characters, whitespace collapsed. |
| `num_articles` | 10 | 1–20 scored articles. The search asks for `ceil(1.5 × n)` (max 20) to leave room for duplicates and non-English removals. |
| `lookback_days` | 7 | 1–90. Sent to the search as a date window **and** enforced on what comes back. |
| `summarize` | true | Add a model summary to the first five articles. Needs a configured model; the extractive lead is always given. |

## Pipeline

1. **Retrieve** — `web_search`, `topic=news`, window = `[now − lookback_days, now]`. Providers, tiers and de-duplication by URL are T02's. If the window leaves nothing (e.g. only DuckDuckGo answered, whose results carry no dates), the search is repeated **once without the window**; the result then says `lookback_enforced: false` and undated articles are kept out of the trend.
2. **Filter** — confidently non-English articles and dated articles outside the window are dropped and counted in `dropped`.
3. **De-duplicate syndicated copies** — one wire story on five sites is one article. Match on the normalised headline (trailing `- Publisher` removed; equal, or token-set Jaccard ≥ 0.8; headlines under 4 tokens are never matched on title alone) or on 5-word-shingle overlap of snippets (≥ 0.8, snippets of 20+ words). The survivor is the best source tier, then the earliest in search order; it carries `syndicated_copies`. Without this, one opinion would be counted five times in the mean.
4. **Read pages** — each surviving article's page is fetched (T02's `PageFetcher`: robots.txt obeyed, size and time caps). A page that cannot be read is **not dropped**: it is scored on its search excerpt, or its headline alone, and `scored_text` says which (`title+page` / `title+snippet` / `title`).
5. **Score** — one model for the whole call (below), on `"{title}. {first 1200 characters of body}"`.
6. **Summarise** — extractive lead for every article; a grounded model summary for the first five.
7. **Aggregate** — mean, median, dispersion, label counts, source mix, trend.

## Scoring

Both models return a signed score in **[−1, 1]**:

| Model | Score | Label | Notes |
|---|---|---|---|
| `finbert` — `ProsusAI/finbert`, local | `P(positive) − P(negative)` | the model's most probable class | Lazy: nothing imports `torch` or downloads ~440 MB until the first call; the load runs in a worker thread. Inputs are truncated to 512 tokens. |
| `vader+fin-lexicon` | VADER's *compound* | `> +0.05` positive, `< −0.05` negative, else neutral | Pure Python, instant. Stock VADER mis-scores finance verbs, so `config/sentiment_lexicon.yaml` adds ~50 words (see below). |

Because FinBERT's label is the most probable class and its score a difference of two
probabilities, an article can be `neutral` with a score of +0.33 (P(neutral) 0.5, P(positive) 0.4).
That is the model's own output, not a bug; the *aggregate* label is derived from the mean with the
±0.05 band, which is also what P27 should use (`neutral_band` is published in the result).

**One model per call.** The two scales are not the same quantity, so if FinBERT cannot load or run
(missing package, no weights and no network, out of memory), **every** article is rescored with
VADER — never a mix. The result then has `model_fallback: true`, a disclosure naming the reason,
`status: partial` and `confidence_penalty: 0.10` (`config/fallbacks.yaml`, a policy default — TD-049).

**The finance lexicon.** Observed on `vaderSentiment` 3.3.2 (2026-10-05): "Apple beats earnings
estimates and raises full-year guidance" → 0.00; "Tesla misses delivery targets as profit
plunges" → **+0.25**; "Analyst downgrades stock to sell" → 0.00; "Firm announces layoffs" → 0.00.
The ~50 entries (beat/miss, up/downgrade, layoffs, probe, recall, plunge …) are hand-chosen from
those failures and common earnings vocabulary, not validated against labelled data (TD-055).
A token lexicon cannot read phrases: "earnings fall short of estimates" stays neutral, and a test
pins that as a known limit.

## Aggregation (`SentimentAggregate`)

| Field | Definition |
|---|---|
| `n`, `mean`, `median` | Over scored, de-duplicated articles; **unweighted** (tier is reported in `source_mix`, not used as a weight — a weight would be an unvalidated policy inside the headline number). |
| `dispersion` | **Sample** standard deviation (n − 1); `null` for one article, where a spread is undefined and 0 would claim unanimity. |
| `label` | Of the mean, inclusive ±0.05 neutral band (rounded to 9 places first, so `(-0.8-0.2+0.2+0.6)/4` is on the band, not past it). |
| `positive` / `negative` / `neutral` | Per-article label counts. |
| `source_mix` | Count by tier and by publisher, number of publishers, share of the largest publisher. A sentiment from one outlet is not a market view. |
| `trend` | Window split at its midpoint: `delta` = second-half mean − first-half mean, `slope_per_day` = least-squares slope. Dated articles only; **each half needs ≥ 2**, else `direction: insufficient` with a note. `|delta| < 0.10` is `flat` (a policy default, not a measured noise floor). |

## Summaries

* **Extractive** (`lead`, `lead_span`, `text_source`): the first real paragraph of the text read,
  verbatim, ≤ 500 characters, with its offsets. Bylines, datelines, photo credits, calls to action,
  paragraphs under 12 words, and a line that merely repeats the headline are skipped (found live:
  pages often open with their H1).
* **Model** (`llm_summary`): up to two sentences, each proposed **with the article words it rests
  on**. A sentence is kept only if (a) its quote occurs **verbatim** in the text that was sent
  (whitespace aside), at 20–600 characters, and (b) every number the sentence states appears in
  that quote. Anything else is dropped and counted in `llm_rejected` — never repaired, never shown.
  The article is treated as untrusted data in the prompt. The wire schema is flat (no length or item
  limits: Gemini answers HTTP 400 to them on nested objects, P10). A provider failure is disclosed
  and stops further summary calls for that run.

## Output (`NewsSentimentData`)

`articles` (each: `title`, `url`, `canonical_url`, `publisher`, `tier`, `tier_basis`,
`published_at`, `label`, `score`, `model`, `scored_text`, `syndicated_copies`, `summary`),
`aggregate`, `model`, `model_fallback`, **`low_sample`** and `min_articles` (5),
`retrieval_providers`, `lookback_enforced`, `dropped` (`non_english`, `out_of_window`,
`duplicate`), `disclosures`, `rights_note`, `retrieved_at`.

`ToolResult.provenance` has one `NEWS_ARTICLE` entry per scored article (URL, tier, publication
date as `as_of`, `retrieved_at`).

## Status and errors

| Outcome | Result |
|---|---|
| Normal | `ok`. |
| Fewer than 5 articles survive | `partial`, `low_sample: true`, disclosure "weak evidence". Statistics are still computed and reported with their `n`. |
| FinBERT unavailable | `partial`, `model_fallback: true`, penalty 0.10, disclosure. |
| Answer came from DuckDuckGo/GDELT, not Tavily | `partial`. |
| Window could not be enforced | `partial`, `lookback_enforced: false`, disclosure. |
| No article survives filtering | **`DataQualityError`** naming what was dropped — an empty success would have no provenance, and the cache would replay it as `ok`. |
| Retrieval failed outright | `web_search`'s own typed error (`QuotaExhaustedError`, `ToolAuthError`, `ConfigError` …), so the executor classifies it. |
| No model can score | `ToolUnavailableError` (both FinBERT and VADER failed). |

## Rights

Articles are third-party copyright. The result keeps the title, URL, a lead excerpt ≤ 500
characters and ≤ 2 quoted passages ≤ 600 characters per article, each with its source; the full
text is read to score it and is not returned (`rights_note`). This is ARA-1's convention, not a
legal conclusion. The executor's 6 h cache and `PageFetcher`'s 24 h page cache hold what is
returned and fetched respectively (TD-058).

## Verified behaviour (2026-10-05)

* Real FinBERT (`ProsusAI/finbert`, transformers 5.18): "Apple beats earnings estimates and raises
  guidance" → positive 0.82/0.10/0.09 (P(pos)/P(neu)/P(neg)); "Tesla misses delivery targets as
  profit plunges" → negative 0.97; "The company will hold its annual meeting on Tuesday" → neutral 0.94.
* Live "Microsoft earnings", 14 days, 8 requested, FinBERT + page fetch + a real LLM: 1 non-English
  article removed, 6 scored (mean +0.55, dispersion 0.40, 5 of 6 tier 5), 3 of 6 pages readable (the
  rest scored on the search excerpt), 11 model sentences proposed and 11 verified against their
  quotes (none rejected; one article got none), 1 Tavily credit. One page opened with its headline,
  which became the first lead until the title-repeat rule was added.

## Known limits

* Most publishers in a live news search are unlisted and therefore tier 5 (TD-045, T02's table);
  `source_mix` shows it rather than hiding it.
* No relevance check: an article that merely mentions the query is scored (TD-057).
* Blueprint fallback step 1 (GDELT tone) is not implemented: GDELT is throttled from the
  development host and returns no text (TD-041, TD-056). Step 2 (headline-only VADER) is done per
  article; step 3 (memory) arrives with P15.
* Language detection is a stop-word heuristic: it removes only confident cases and keeps short
  headlines (`unknown`). A short foreign headline can therefore be scored.
