# Tool T02 — `web_search`

Web search with canonical de-duplication, publication-date handling and a **source tier on every
result**, plus a bounded page-fetch helper. Implemented in P09. Spec fields follow Blueprint §6;
requirements PRD §19 (T02), §34 (source tiers), ERR-002 (fallback members), ERROR_LOG R8 (Tavily
bills credits).

| Field | Value |
|---|---|
| **Purpose** | News, company announcements and context that structured data does not hold. |
| **Use when** | A report needs recent or narrative web evidence. |
| **Do not use for** | Filings (T01 `sec_filing_search`), financial figures (T04 `financial_data_api`). |
| **Modules** | `tools/web_search.py` (tool, chain), `search_providers.py` (contract + Tavily), `search_ddg.py`, `search_gdelt.py`, `search_normalize.py` (dedupe, tier, date filter, broadening), `search_tiers.py` (publisher → tier), `search_urls.py` (canonical URL, dates, snippets), `search_models.py`, `web_fetch.py` (`fetch_page`), `provider_http.py` (shared metering) |
| **Timeout** | 45 s (up to three providers and one broadened retry). |
| **Cache** | `web_search`, 24 h, keyed on the validated arguments (so a different window is a different entry). Page fetches use `web_page`, 24 h. |
| **Fallback** | The `providers` argument is the in-tool chain (below). Tool-level fallbacks in the manifest: `news_sentiment`, `vector_db_search` (P34 walks them). |

## Input (`WebSearchArgs`)

| Field | Default | Notes |
|---|---|---|
| `query` | required | 2–400 characters, whitespace collapsed. |
| `num_results` | 10 | 1–20. |
| `date_range` | none | `{start?, end?}` UTC dates, inclusive; at least one bound. Sent to the provider **and** enforced on what comes back. |
| `topic` | `general` | `news` asks Tavily for recent journalism; its results carry dates. |
| `providers` | `[tavily, duckduckgo, gdelt]` | Preference order. The next is tried only if one fails or yields nothing usable. |

## Output (`WebSearchData`)

Every `SearchResult` carries: `rank`, `title`, `url` (as returned), `canonical_url` (the dedupe
key), `publisher` (canonical host), **`tier`** and **`tier_basis`**, `snippet` (tag-stripped,
≤ 500 characters, cut at a word), `published_at` (UTC, or `null` when the provider gave none),
**`retrieved_at`**, `provider`, `also_from` (other providers that returned the same page) and the
provider's own `score` (not comparable across providers).

Around the results: `query` / `effective_query` / `broadened`, `attempts` (one per provider tried:
`ok | empty | error | skipped`, with error class and message, and `credits_used`), `dropped` (counts
by reason) and `notes`. `ToolResult.provenance` has one entry per result
(`NEWS_ARTICLE` when dated, else `WEB_PAGE`, with the result's tier, URL and `retrieved_at`).

## The provider chain

| Provider | Key | Allowance | Dates | Notes |
|---|---|---|---|---|
| `tavily` | `TAVILY_API_KEY` | 1,000 **credits**/month, 100 req/min; `basic` search = 1 credit | `news` topic only (RFC 822) | Ranked, cleaned, semantic. Never `advanced` (2 credits) or raw content. |
| `duckduckgo` | none | none published; own cap 30/min | **none** | Keyless HTML endpoint parsed with the stdlib (ADR-039). Unofficial (TD-042). |
| `gdelt` | none | 1 request / 5 s | yes | **Disabled** (`enabled: false`): every request from this host returned HTTP 429. Implemented against the documented schema, not live-verified (TD-041). |

A provider is **skipped** when it cannot be asked (no key, disabled, allowance spent — no request is
made), **errored** when it was asked and failed (401, 429, 5xx, timeout, bad markup), and **empty**
when it answered with nothing usable. The chain moves on in every case, and every outcome is in
`attempts`. A call served by anything but the first provider is `partial`, never `ok`, and each
result names the provider that supplied it.

Brave and SerpAPI (named by the prompt "if keys") are not implemented: the project has no keys for
them and `Settings` has no fields for them (TD-044).

## Normalisation (`search_normalize.py`, `search_urls.py`)

Order of operations, so the `dropped` counts add up:

1. **Canonicalise** the URL. Lower-case host; drop `www.`/`m.`/`amp.`/`mobile.`, the fragment,
   user-info, default ports, trailing slashes, an `/amp` suffix and **tracking** parameters
   (`utm_*`, `fbclid`, `gclid`, …); sort what remains. Content-selecting parameters (`?id=7`,
   `?page=2`) and non-default ports are **kept**, and `%2F` is not turned into `/`: merging two
   different pages is a worse error than keeping a duplicate. No usable `http(s)` address →
   dropped (`no_usable_url`), because it cannot be cited.
2. **De-duplicate** on the canonical URL. The first provider keeps the hit; later ones become
   `also_from` (`duplicate`).
3. **Date.** Formats seen live: RFC 822 (Tavily news), ISO 8601, `YYYYMMDDTHHMMSSZ` (GDELT). An
   unparseable date is `null`, never a guess; one more than a day in the future is rejected. With a
   `date_range`, a result is kept only if its date is **known and inside the window** — undated
   results are dropped (`undated`) and the note says how many, since keeping them would let
   anything through on a technicality; others are `out_of_range`.
4. **Tier** the publisher, **trim** the snippet.

## Publisher tiers (`config/source_tiers.yaml` → `web_publishers`; ADR-038)

Longest domain-suffix match (`uk.reuters.com` → `reuters.com`; `notreuters.com` does not match).
Hosts starting `investor.`, `investors.` or `ir.` are an issuer's investor-relations site (tier 3,
basis `heuristic`). **An unlisted domain is tier 5 with basis `unclassified`** — a conservative
default that says it is a default, not a judgement. The file is validated at load: a domain under
two tiers, a capitalised or scheme-qualified entry, or a tier outside 1–5 is a `ConfigError`.

What the recordings of 2026-10-05 show (and why the table is not finished — TD-045):

| Recording | Results | Tier 4 (mapped) | Tier 5 (unclassified) |
|---|---|---|---|
| Tavily general, "Microsoft Azure growth fiscal 2026" | 10 | 5 (Yahoo Finance ×3, The Verge, Business Insider) | 5 (Investing.com, Zacks, …) |
| Tavily news, "Tesla recalls", one week | 9, all dated | 0 | 9 (trade blogs and Yahoo Autos) |
| DuckDuckGo, same query as the first | 10, none dated | 2 | 8, including `microsoft.com` ×4 — an *issuer-owned* site that is management commentary, not tier 5 |

## Empty results

If no provider yields a usable result, the query is broadened **once** by a small auditable table
(`SYNONYMS`: `earnings` → `quarterly results`, `recall` → `safety recall`, …; if none applies,
quotes, boolean operators and `site:` filters are stripped) and the chain runs again.
`effective_query` and a note disclose the rewrite. If that is also empty the call **raises
`DataQualityError`** stating what was tried — an empty *success* would have no provenance for the
executor to demand, would be cached and later replayed as `ok` (TD-031), and would not tell a chain
walker to move on. If *no* provider could answer at all, the first provider's own typed error is
raised so the executor classifies a spent quota as a budget skip and a bad key as an auth failure;
the query is not broadened in that case (a different query would not help).

## `fetch_page` (`tools/web_fetch.py`)

`PageFetcher.fetch(result: SearchResult) -> FetchedPage`. It accepts a **search result, not a
URL**: the agent cannot be pointed at an arbitrary address, and the page inherits the surfacing
result's publisher and tier.

- **robots.txt is respected on every hop.** Read once per origin per fetcher; a disallowed path is
  *not requested* (`robots_disallowed`, with the rule in the note). RFC 9309: a 4xx on robots.txt
  means no rules; a 5xx or unreachable host means assume disallowed. Redirects are followed by hand
  (≤ 3) so the check applies to the *destination*.
- **Bounded:** 1 MB body (read as a stream, abandoned at the cap), 20,000 characters of text,
  20 s wall clock; anything cut is `truncated` with a note.
- **Blocked is a result:** HTTP 401/403/429/503/999 or a challenge page is `blocked` (skipped with a
  note, never retried, never worked around — no header spoofing). Other statuses are `http_error`;
  non-HTML is `not_html`; timeouts and connection failures are `unreachable`.
- **Metered** against the `webfetch` budget (our own cap, 30/min, robots reads included); cached 24 h
  (successes only). Extraction is the stdlib `html.parser` (no `bs4`; ADR-039), dropping scripts,
  styles and page chrome (`nav`, `header`, `footer`, `aside`, `form`).

Observed 2026-10-05: reddit.com and reuters.com **disallow** the client in robots.txt; MarketWatch,
Barron's and WSJ disallow it too. Every site probed that answered HTTP 401 with a bot wall was also
disallowed, so a polite fetcher never reaches a wall and none could be recorded (TD-043).

## Errors

| Situation | Behaviour |
|---|---|
| Tavily 401/403 | `ToolAuthError` (permanent); chain continues; `attempts` shows `error`. |
| Tavily/DDG/GDELT 429 | `ToolRateLimitError` (transient, `retry-after` kept); chain continues. |
| Tavily 432/433 (plan limit) | `QuotaExhaustedError`; provider marked exhausted for the **month** — later calls make no request. |
| Credits spent (local count) | `QuotaExhaustedError` before any request; `skipped`. |
| `TAVILY_API_KEY` unset / provider disabled | `ConfigError`; `skipped`. |
| DuckDuckGo bot challenge (HTTP 202 or challenge markup) | `ToolUnavailableError`, **not** "no results". |
| DuckDuckGo layout change (result markup present, none parseable) | `SchemaValidationError` — loud, not an empty list. |
| All providers failed | The first provider's own typed error is raised. |
| Providers answered, nothing usable, even broadened | `DataQualityError` with the account of what was tried. |

## Metering and compliance

The tool declares **no executor-level provider** (ADR-033): one call may try three providers and the
executor can charge only one. Each adapter checks its own allowance before a request and counts it
after (`tools/provider_http.py`, shared with T04): Tavily in **credits** (ERROR_LOG R8), so the pool
is charged where a request is made, not when the tool is invoked. A request that fails is still
counted — it may have reached the provider — so a 401 costs one credit in the books even though
Tavily probably did not bill it (TD-046). The Tavily key travels only in the `Authorization` header
of a request, never in a URL, a body, a log or a cassette.

## Tests

- `tests/unit/test_search_urls.py`, `test_search_tiers.py`, `test_search_normalize.py`: canonical
  table (21 duplicate spellings, 7 must-not-merge pairs), date formats, tier table, loader errors,
  dedupe, date filter, broadening.
- `tests/unit/test_search_providers.py`: Tavily and DuckDuckGo against **recorded** payloads;
  synthetic responses (marked) only where a real one cannot be produced on demand.
- `tests/unit/test_web_fetch.py`: robots refusals from recordings, then RFC 9309 edge cases,
  redirects, bot walls, caps, extraction, cache and metering.
- `tests/unit/test_web_search_tool.py`: the chain, broadening and status with scripted adapters.
- `tests/component/test_search_tool.py`: end to end through the real executor, governor and cache.
- `tests/component/test_search_live.py` (`ARA_LIVE=1`): six live checks.
- Recorded by `python -m scripts.record_search_cassettes` into `tests/fixtures/web_search/`.

## Known limits

- The publisher table is a starting list; unlisted domains are tier 5 by default, and issuer-owned
  sites cannot be tiered without knowing the subject company (TD-045).
- DuckDuckGo is an unofficial endpoint (TD-042); GDELT is disabled and unverified (TD-041); Brave and
  SerpAPI are not implemented (TD-044); no real bot-wall recording exists (TD-043).
- Tavily returns the closest semantic matches even for nonsense, so "empty" is rare on Tavily and a
  low `score` is the only signal; ARA-1 reports the score and applies no threshold.
- A cache hit carries no provenance or status (TD-031), as for every tool.
