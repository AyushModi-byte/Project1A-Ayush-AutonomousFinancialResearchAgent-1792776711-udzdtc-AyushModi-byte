# API Viability — verified free-tier facts

**Verification date: 2026-10-01.** Every figure below was taken from the provider's own
documentation on that date, or observed first-hand by probing the live API with this project's
keys. Nothing here is copied from `PRD.md` §79: the PRD marks its own numbers as possibly stale,
and CLAUDE.md §0.4 forbids reusing source figures without an independent check.

**Verdict vocabulary** — `REQUIRED` the system cannot work without it · `RECOMMENDED` materially
better with it, degradable without · `OPTIONAL` nice to have · `REPLACEABLE` used only until a
better free source exists.

**Evidence types** — `DOC` quoted from the provider's documentation · `LIVE` observed response
from the real API on 2026-10-01. The probe scripts used for the one-off `LIVE` checks were
throw-away; the reusable live check is `scripts/verify_quotas.py`, and the recorded
structured-output reliability run is `results/llm_reliability_2026-10-01.json`.

**Re-verification:** free tiers drift (Blueprint §15 R10). Run
`ARA_LIVE=1 python scripts/verify_quotas.py` at the start of every live session and update this
file whenever a number changes.

---

## 1. Summary table

| Dependency | Verdict | Free-tier limit (verified) | Key? | Quota readable at runtime | Primary fallback |
|---|---|---|---|---|---|
| SEC EDGAR | REQUIRED | 10 requests/second per IP | no (User-Agent required) | no — self-throttle | EDGAR full-text search, then XBRL companyfacts |
| Google Gemini API | REQUIRED (one LLM of) | not published per model; per **project**, visible only in AI Studio | yes | no | Groq, then another Gemini model |
| Groq | REQUIRED (one LLM of) | 30 RPM / 1,000 RPD / 8,000 TPM / 200,000 TPD per model | yes | **yes** — `x-ratelimit-*` headers | Gemini |
| sentence-transformers (local) | REQUIRED | none (runs locally) | no | n/a | none needed |
| Chroma (local) | REQUIRED | none (runs locally) | no | n/a | none needed |
| Financial Modeling Prep | RECOMMENDED / REPLACEABLE | 250 requests/day, US data only, personal use, `limit` max 5, 5 y / 5 q history | yes | no — count locally | SEC XBRL companyfacts |
| Tavily | RECOMMENDED / REPLACEABLE | 1,000 credits/month ("Researcher"), 100 RPM dev key | yes | **yes** — `GET /usage` | scoped sec.gov / web fetch, then memory |
| GDELT DOC 2.0 | **NOT USABLE from this host** (PRD suggested RECOMMENDED) | documented 1 request / 5 s; returned HTTP 429 on every attempt | no | no | not used; Tavily instead |
| Alpha Vantage | OPTIONAL | 25 requests/day | yes (none configured) | no | adapter built, disabled (TD-036) |
| Yahoo Finance fundamentals | UNOFFICIAL | none published | no | no | low-tier fallback (§14) |
| NewsAPI.org | OPTIONAL — **not adopted** | 100 requests/day, 24 h article delay, 1-month window, development/testing only | yes (none configured) | no | Tavily |
| OpenRouter | OPTIONAL — not adopted | free-model RPM/RPD published only as client-side constants | yes (none configured) | **yes** — `GET /api/v1/key` | – |
| Mistral La Plateforme | OPTIONAL — not adopted | **no API free tier documented on 2026-10-01** | yes (none configured) | unknown | – |

Keys configured in this repository's `.env` on 2026-10-01: `GOOGLE_API_KEY`, `GROQ_API_KEY`,
`FMP_API_KEY`, `TAVILY_API_KEY`, `SEC_CONTACT_EMAIL`. No key exists for Alpha Vantage, NewsAPI,
OpenRouter or Mistral, so those four are documented but not wired to an adapter.

---

## 2. SEC EDGAR — REQUIRED

- Evidence `DOC`: <https://www.sec.gov/about/privacy-information> (Internet Security Policy
  section) — "Current guidelines limit users to a total of no more than **10 requests per
  second**, regardless of the number of machines used to submit requests. If a user or
  application submits more than 10 requests per second, further requests from the IP address(es)
  may be limited for a brief period. Once the rate of requests has dropped below the threshold
  for 10 minutes, the user may resume accessing content on SEC.gov."
- Evidence `DOC`: <https://www.sec.gov/os/accessing-edgar-data> — "Please declare your user agent
  in request headers", with the sample `User-Agent: Sample Company Name AdminContact@<sample
  company domain>.com` plus `Accept-Encoding: gzip, deflate`. "The SEC does not allow botnets or
  automated tools to crawl the site." JSON APIs live on `data.sec.gov` (submissions and extracted
  XBRL). EDGAR data starts in 1994/1995; full and quarterly index files are rebuilt weekly early
  on Saturday mornings, so post-acceptance corrections reach older indexes late.
- **Consequence for ARA-1:** `SEC_CONTACT_EMAIL` is required and `ara/config.py` raises
  `ConfigError` without it. The 10 req/s ceiling is a hard cap we stay well under (default 5
  req/s in `config/budgets.yaml`). PRD §79's "mandatory descriptive User-Agent, 10 req/s" is
  **correct** — verified, not an error-audit finding.
- Cost: free, no key, no quota.

## 3. Google Gemini API — REQUIRED (one of two LLM providers)

- Evidence `DOC`: <https://ai.google.dev/gemini-api/docs/pricing> — the Free tier gives "Limited
  access to certain models", "Free input & output tokens", and **"Content used to improve our
  products: Yes"** (paid tiers: No).
- Evidence `DOC`: <https://ai.google.dev/gemini-api/docs/rate-limits> (page last updated
  2026-09-02) — limits are measured as RPM / TPM / RPD, are "applied **per project**, not per API
  key", and "Requests per day (RPD) quotas reset at midnight Pacific time". The page no longer
  publishes per-model free-tier RPM/TPM/RPD numbers: it says "View your active rate limits in AI
  Studio" and, for the per-model table, "see the AI Studio Rate Limit page" (login required).
  The only per-tier numbers still published are *batch enqueued tokens* — Free tier, text-out:
  3,000,000 for Gemini 3.8 / 3.7 / 3.6 / 3.5 Flash; 10,000,000 for the Flash-Lite models;
  5,000,000 for Gemini 2.5 Pro and 3.1 Pro Preview; 500,000 for Gemini Embedding.
- Evidence `LIVE`: `GET /v1beta/models` with the project key lists 44 models supporting
  `generateContent`, including `gemini-3.8-flash`, `gemini-3.7-flash`, `gemini-3.6-flash`,
  `gemini-3.5-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite` and
  `gemini-flash-latest`.
- Evidence `LIVE`: `gemini-2.5-flash:generateContent` returns **HTTP 404** — "This model
  models/gemini-2.5-flash is no longer available to new users. Please update your code to use
  models/gemini-3.8-flash". A model appearing in `GET /models` is therefore *not* proof it can be
  called; the adapter treats 404 as a permanent per-model failure and the router moves on.
- Evidence `LIVE`: `gemini-3.8-flash`, `gemini-3.5-flash` and `gemini-flash-latest` returned
  **HTTP 503 UNAVAILABLE** ("This model is currently experiencing high demand") on every attempt
  across four probes spread over about 20 minutes, while `gemini-3.5-flash-lite` and
  `gemini-3.1-flash-lite` answered successfully every time. On the free tier the flagship Flash
  models are capacity-gated and the Flash-Lite models are the ones that actually serve.
- Evidence `LIVE`: `gemini-flash-latest` also returned **HTTP 429** once ("You exceeded your
  current quota… Quota exceeded…") with no `Retry-After` header, so quota exhaustion is
  indistinguishable from throttling except by the message body.
- Structured output `LIVE`: `generationConfig.responseMimeType = "application/json"` together
  with `responseJsonSchema` (plain JSON Schema) works and returns schema-valid JSON.
  `usageMetadata` reports `promptTokenCount`, `candidatesTokenCount` and `totalTokenCount`.
- **Consequence for ARA-1:** quota is not discoverable through the API, so the budget governor
  counts locally and reacts to 429/503 instead of pre-checking. Model IDs live in
  `config/models.yaml` and are never hardcoded, because models get retired for new users. The
  "content used to improve our products" clause is disclosed in the README: do not send
  confidential input through the free tier.

## 4. Groq — REQUIRED (one of two LLM providers)

- Evidence `DOC`: <https://console.groq.com/docs/rate-limits> — the Free Plan table lists
  `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `openai/gpt-oss-safeguard-20b` and
  `qwen/qwen3.8-27b` each at **30 RPM / 1,000 RPD / 8,000 TPM / 200,000 TPD**;
  `meta-llama/llama-prompt-guard-2-{22m,86m}` at 30 RPM / 14,400 RPD / 15,000 TPM / 500,000 TPD;
  `whisper-large-v3{,-turbo}` at 20 RPM / 2,000 RPD plus 7,200 ASH / 28,800 ASD; and
  `canopylabs/orpheus-*` at 10 RPM / 100 RPD. Exceeding any limit returns HTTP 429.
- Evidence `DOC`: the rate-limit headers are "always included" except `retry-after`, which is set
  only on a 429: `x-ratelimit-limit-requests` (always RPD), `x-ratelimit-limit-tokens` (always
  TPM), `x-ratelimit-remaining-requests`, `x-ratelimit-remaining-tokens`,
  `x-ratelimit-reset-requests`, `x-ratelimit-reset-tokens`.
- Evidence `LIVE`: a real `chat/completions` call returned `x-ratelimit-limit-requests: 1000`,
  `x-ratelimit-limit-tokens: 8000` and `x-ratelimit-remaining-requests: 999` — the documented
  free-plan numbers confirmed first-hand.
- Evidence `LIVE`: `GET /openai/v1/models` returns `allam-2-7b`,
  `canopylabs/orpheus-arabic-saudi`, `canopylabs/orpheus-v1-english`,
  `meta-llama/llama-prompt-guard-2-22m`, `meta-llama/llama-prompt-guard-2-86m`,
  `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `openai/gpt-oss-safeguard-20b`,
  `qwen/qwen3.8-27b`, `whisper-large-v3` and `whisper-large-v3-turbo`. **There is no Llama-class
  chat model on Groq's free plan any more**, so PRD §79's "Groq free tier (Llama-class)" is stale
  guidance — not a seeded error, since the PRD flags that whole row as needing re-verification.
- Structured output `LIVE`: `response_format: {"type": "json_schema", "json_schema": {…,
  "strict": true}}` works, but Groq rejects a schema unless **every** object sets
  `additionalProperties: false` — `400 invalid_request_error … 'additionalProperties:false' must
  be set on every object`. `agent/llm/base.py::strict_json_schema` performs that rewrite on
  Pydantic-generated schemas. `usage` reports `prompt_tokens`, `completion_tokens` and
  `total_tokens`, and the gpt-oss models additionally report
  `completion_tokens_details.reasoning_tokens` (89–103 reasoning tokens for a three-field
  extraction). Reasoning tokens count against TPM and are accounted separately in `TokenUsage`.
- **Consequence for ARA-1:** 8,000 TPM is the binding constraint, not the 1,000 RPD. Filing-sized
  text cannot be handed to Groq wholesale, so Groq is the structured-extraction and
  classification workhorse while Gemini Flash-Lite takes longer-context reasoning.

## 5. Financial Modeling Prep — RECOMMENDED / REPLACEABLE

`site.financialmodelingprep.com` answers automated fetches with HTTP 403 (CloudFront), so the
documentation facts below come from Google's index of FMP's own pages, while the endpoint-level
facts come from live probes with the project key — the stronger evidence either way.

- Evidence `DOC` (FMP's own pages via the search index: <https://site.financialmodelingprep.com/faqs>,
  <https://site.financialmodelingprep.com/insights/platform/how-to-choose-the-right-financial-modeling-prep-plan-for-your-workflow>):
  the free plan allows **250 requests/day**, personal use only, **US data only**, no premium
  endpoints, a `limit` parameter capped at 5, 5 years of price history and 5 quarters of
  statements.
- Evidence `LIVE` (2026-10-01, free key, `https://financialmodelingprep.com/stable/…`):

  | Endpoint | Status | Note |
  |---|---|---|
  | `/stable/profile?symbol=MSFT` | **200** | full profile including `cik`, `ceo`, `description` |
  | `/stable/income-statement?symbol=MSFT&period=annual&limit=5` | **200** | 5 records returned |
  | `/stable/analyst-estimates?symbol=MSFT&period=annual&limit=5` | **200** | `epsAvg/High/Low`, `numAnalystsEps`, `ebitAvg`, `netIncomeAvg` |
  | `/stable/stock-peers?symbol=MSFT` | **200** | 9 peers with `mktCap` |
  | `/stable/earning-call-transcript?symbol=MSFT&year=2025&quarter=1` | **402** | "Restricted Endpoint: This endpoint is not available under your current subscription" |

- No rate-limit headers are returned, so the 250/day budget must be counted locally.
- Evidence `LIVE` (2026-10-05, P08 - failure shapes the adapter is built against):
  - `limit=10` → **HTTP 402** "Premium Query Parameter: ... 'limit' must be between 0 and 5" (the
    cap is re-verified, not just documented).
  - An unknown or uncovered symbol (`ZZZZ`, `7203.T`) → **HTTP 402** "...'symbol' is not available
    under your current subscription" - *not* 404 and not an empty list, so 402 alone cannot
    distinguish a typo from a non-US or premium-only company.
  - A missing or invalid key → **HTTP 401** `{"Error Message": "Invalid API KEY..."}`.
  - Values are raw currency units; cash outflows are **negative** (`capitalExpenditure:
    -115948000000`); `/ratios` publishes both `dividendYield` (a fraction) and
    `dividendYieldPercentage` in one payload.
- **Consequences for ARA-1:**
  - **Blueprint §15 R2 confirmed.** Earnings-call transcripts are *not* free, so tool T03
    (`earnings_transcript`) must run on its documented fallback chain — SEC 8-K Exhibit 99.1
    earnings release plus 10-Q MD&A, labelled as not a verbatim transcript — and disclose the
    substitution in the report.
  - **OQ2 resolved:** analyst consensus estimates *are* free via `/stable/analyst-estimates`, so
    Challenge 2 does not need the "disclose absence" path. Recorded in `docs/DECISIONS.md`.
  - `limit` max 5 and 5 quarters of history mean multi-year trend analysis must come from SEC XBRL
    companyfacts rather than FMP.
  - US-only coverage and personal-use terms are recorded in `docs/TECHNICAL_DEBT.md`.

## 6. Tavily — RECOMMENDED / REPLACEABLE

- Evidence `DOC`: <https://docs.tavily.com/documentation/api-credits> — "You get **1,000 free API
  Credits every month**. No credit card required."; the plan table lists "Researcher · 1,000 ·
  Free".
- Evidence `DOC`: <https://docs.tavily.com/documentation/rate-limits> — a Development key allows
  **100 RPM** and a Production key 1,000 RPM; the crawl endpoint 100 RPM, the research endpoint
  20 RPM, and the usage endpoint 10 requests per 10 minutes.
- Evidence `LIVE`: `GET https://api.tavily.com/usage` with the project key returns
  `{"account": {"current_plan": "Researcher", "plan_usage": 0, "plan_limit": 1000, …}}`, so
  remaining credits are computable as `plan_limit - plan_usage`, which
  `scripts/verify_quotas.py` reports.
- **Consequence for ARA-1:** Tavily is the primary `web_search` backend and, because GDELT is
  unusable from this host (§8), the news source as well. 1,000 credits/month across eight
  challenge runs plus development is tight, so every search goes through the cache and the budget
  governor.

## 7. Alpha Vantage — OPTIONAL

- Evidence `DOC`: <https://www.alphavantage.co/support/> — "We are pleased to provide free stock
  API service covering the majority of our datasets for **25 API requests per day** and unlimited
  API requests for verified open-source or educational projects." Realtime and 15-minute-delayed
  US market data are premium-only for exchange-licensing reasons.
- **Consequence:** 25/day is too small to be a meaningful fallback tier. No key is configured; the
  config field exists so the P08 fallback chain can use it if a key is ever added. PRD §79's "very
  low free quota" is **correct**.
- Evidence `LIVE` (2026-10-05, P08): the public key `apikey=demo` answers **IBM only**; every other
  symbol gets HTTP 200 `{"Information": "The **demo** API key is for demo purposes only..."}`.
  Errors are always HTTP 200 with a one-key body (`Information`, `Note`, `Error Message`), figures
  are strings and a missing one is the string `"None"`, and capital expenditure and dividends are
  **positive**. Each statement is a separate request, so a ratios request costs two of the 25.
  The adapter works as soon as a key is configured and `enabled: true` is set in
  `config/budgets.yaml`; until then it raises a typed error the chain treats as a skip (TD-036).

## 8. GDELT DOC 2.0 — documented free, but NOT USABLE from this host

- Evidence `DOC`: <https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/> — full-text search
  over a rolling window (3 months at launch), `format=json` supported, no API key.
- Evidence `LIVE`: every request to
  `https://api.gdeltproject.org/api/v2/doc/doc?query=…&mode=ArtList&format=json` returned
  **HTTP 429** with the body "Please limit requests to one every 5 seconds or contact … for
  larger queries. All high-traffic users should switch to our ngrams dataset…". Five attempts,
  spaced 0 s / 8 s / 45 s / 60 s apart, with two different User-Agent strings — all 429. The very
  first request from this host was already throttled, so this is host- or IP-level throttling
  rather than a per-second violation on our side.
- **Consequence for ARA-1:** GDELT is **not** adopted as the news fallback PRD §79 suggests. News
  and sentiment (T05) run on Tavily plus local VADER/FinBERT, with memory as the last resort.
  Logged as an API limitation in `docs/TECHNICAL_DEBT.md`; P11 re-tests GDELT before building
  T05, and if it answers from the runtime host it is re-added as a fallback with the documented
  1 request / 5 s spacing enforced by the rate limiter.

## 9. NewsAPI.org — OPTIONAL, not adopted

- Evidence `DOC`: <https://newsapi.org/pricing> — the Developer plan is "$0 totally free", "For
  development and testing of all project types", "Articles have a **24 hour delay**", "Search
  articles up to **a month old**", "CORS enabled for localhost", "**100 requests per day**", "No
  extra requests available", "No uptime SLA".
- **Consequence:** the licence limits it to development and testing, and a 24-hour delay
  disqualifies it for "current news" questions. Not adopted; the config field stays optional.
  PRD §79's warning about dev-tier restrictions is **correct**.

## 10. OpenRouter — OPTIONAL, not adopted

- Evidence `DOC`: <https://openrouter.ai/docs/api-reference/limits> — free-model variants (IDs
  ending in `:free`) are capped by a requests-per-minute and requests-per-day table keyed on
  all-time credits purchased. **That table's numbers are injected as client-side constants**
  (`FREE_MODEL_RATE_LIMIT_RPM`, `FREE_MODEL_NO_CREDITS_RPD`, `FREE_MODEL_HAS_CREDITS_RPD`,
  `FREE_MODEL_CREDITS_THRESHOLD`) **and are absent from the served HTML**, so they cannot be
  quoted from the documentation. `GET /api/v1/key` does report
  `free_model_daily_requests.{used,limit,remaining}`, and 429 responses carry
  `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset`; successful responses carry
  no rate-limit headers.
- **Consequence:** documented as the third LLM provider to add if Gemini and Groq both degrade.
  `OPENROUTER_API_KEY` is accepted by `ara/config.py` but no adapter ships in P02 (two adapters
  are the acceptance bar). `scripts/verify_quotas.py` reads `/api/v1/key` when a key exists.

## 11. Mistral La Plateforme — OPTIONAL, not adopted

- Evidence `DOC`: <https://mistral.ai/pricing> on 2026-10-01 describes consumer plans and "$10/mo
  in API credits" bundled with the free Vibe plan; it documents **no API free tier**. The tier
  page older guides point to, <https://docs.mistral.ai/deployment/laplateforme/tier/>, returns
  "Page not found". Secondary trackers quote 1 RPS and 500,000 TPM for an "Experiment" plan
  requiring phone verification and opting in to data training; that is **unverified** and not
  relied on.
- **Consequence:** not adopted. `MISTRAL_API_KEY` is accepted by config for symmetry only.

## 12. Local, quota-free components

- **Embeddings** — `sentence-transformers`, local, no key, no quota. PRD §29 shortlists
  `BAAI/bge-small-en-v1.5` and `sentence-transformers/all-MiniLM-L6-v2`; the choice is benchmarked
  in P15. `memory/embeddings.py` reads the dimension from the loaded model via
  `get_sentence_embedding_dimension()` and never hardcodes it (ADR-004).
- **Chroma** — local persistent client, no key, no quota (ADR-003).
- **Sentiment** — VADER baseline and local FinBERT, both free, added by P11.

---

## 13. What this means for the budget governor (`config/budgets.yaml`)

| Provider | Limit encoded | Where the number came from | Runtime check |
|---|---|---|---|
| groq | 30 RPM, 1,000 RPD, 8,000 TPM, 200,000 TPD | DOC plus LIVE headers | headers on every response |
| gemini | unknown (`null`) plus conservative client-side pacing | not published (§3) | reaction to 429/503 only |
| fmp | 250 requests/day | DOC (FMP's own pages) | local counter |
| tavily | 1,000 credits/month, 100 RPM | DOC plus LIVE `/usage` | `GET /usage` |
| sec | 10 requests/second (we use 5) | DOC (SEC Internet Security Policy) | local limiter |
| alphavantage | 25 requests/day | DOC | local counter |
| newsapi | 100 requests/day | DOC | local counter (unused) |
| gdelt | 1 request / 5 s, currently 429 from this host | DOC plus LIVE | disabled by default |

A `null` limit means "unknown, not unlimited": the governor treats the quota as unmeasurable,
relies on error reaction plus the global call cap, and the report discloses that the provider's
remaining quota could not be determined.

---

## 14. Yahoo Finance fundamentals — unofficial, adopted as a low-tier fallback (P08)

- Evidence `LIVE` (2026-10-05): `GET https://query2.finance.yahoo.com/ws/fundamentals-timeseries/
  v1/finance/timeseries/{SYMBOL}?type=annualTotalRevenue,...&period1=...&period2=...` returns JSON
  with **no key and no cookie/crumb**, which is the endpoint the `yfinance` package wraps. The
  older `v10/finance/quoteSummary` endpoint, by contrast, answers `401 Invalid Crumb`.
- It answers the honest `ARA-1/0.1.0 (<contact>)` User-Agent with data, and a generic
  `python-httpx` one with **HTTP 429 "Edge: Too Many Requests"** immediately.
- Coverage: about **4 annual** and **5 quarterly** periods. Each value has `raw` and a display
  string (`"331.84B"`) that rounds to two decimals.
- **Period ends are snapped to the month end** (Apple 2025-09-27 → `2025-09-30`; NVIDIA 2026-01-25
  → `2026-01-31`).
- An **unknown symbol is an empty HTTP 200** (series carrying only a `meta`); so is a `period2`
  far in the future (year 2100). A window ending in 2050 is accepted.
- No published terms, rate limit or schema: **unofficial**. ARA-1 therefore marks every Yahoo
  datapoint `official=False`, caps itself at one request per second (its own number, recorded in
  `config/budgets.yaml` as such), and never lets it outrank FMP or SEC. The `yfinance` package was
  not adopted (ADR-032). Terms-of-service status is unverified (TD-035).

---

## 15. Tavily search request shape and DuckDuckGo HTML fallback (P09)

**Tavily** (`POST https://api.tavily.com/search`, `Authorization: Bearer <key>`), `LIVE` 2026-10-05:

- Body `{"query", "max_results", "topic": "general"|"news", "search_depth": "basic",
  "start_date", "end_date"}`. A `basic` search costs **1 credit**; `advanced` costs 2 and is never
  requested. Results carry `url`, `title`, `content`, `score` and, for `topic: "news"`,
  `published_date` in **RFC 822** form (`Thu, 01 Oct 2026 08:55:42 GMT`); `general` results are
  usually undated.
- A bad key answers **HTTP 401** with `{"detail": {"error": "Unauthorized: missing or invalid API
  key."}}`.
- A nonsense query does **not** return an empty list: it returns the closest semantic matches
  (`asdkjhqwe zzzxcv ...` returned a QWERTY article). "Empty" is therefore rare on Tavily, and a
  low `score` is the only signal; ARA-1 reports Tavily's score and does not threshold it.
- Plan-limit statuses **432** and **433** are `DOC` only (not provoked, to avoid spending the
  allowance); the adapter treats them as a spent allowance.

**DuckDuckGo HTML endpoint** (`GET https://html.duckduckgo.com/html/?q=...`), `LIVE` 2026-10-05:

- Keyless; returns 10 organic results per page as HTML (`result__a` link, `result__snippet`
  excerpt). **No publication dates.** No documented rate limit, schema or terms for programmatic
  use (TD-042). ARA-1 caps itself at 30 requests/minute (own number, `config/budgets.yaml`).
- The `duckduckgo-search`/`ddgs` package wraps this endpoint; it was not adopted (ADR-039).

## 16. Page fetching (P09)

`fetch_page` requests pages that a search surfaced, from arbitrary hosts, so there is no provider
quota to verify. ARA-1 applies its own cap of 30 requests/minute across all hosts (`webfetch` in
`config/budgets.yaml`; **our own number, not a provider limit**), honours each origin's
`robots.txt` (RFC 9309) and does not retry or work around a block.

---

## 17. Earnings-call transcripts and the SEC substitute (P10)

- **FMP transcript endpoint** (`GET /stable/earning-call-transcript?symbol=&year=&quarter=` and
  `/earning-call-transcript-dates`), `LIVE` 2026-10-05: **HTTP 402** "Restricted Endpoint: This
  endpoint is not available under your current subscription" - a *plain-text* body, not JSON -
  re-confirming §5. The free plan cannot supply a transcript (Blueprint R2).
- **SEC `fiscalYearEnd`** in the submissions JSON, `LIVE`: Microsoft `0630`, Apple `0926`, NVIDIA
  `0131`. All three differ from the calendar year, and the real earnings 8-Ks fall where the
  fiscal mapping says (Apple's FY2026 Q3 release filed 2026-07-30; NVIDIA's FY2026 Q2 on 2025-08-27).
  The submissions `items` field carries `2.02` for an earnings release.
- **EDGAR filing index** (`.../{accession}-index.htm`) lists each document with its **Type**
  (`EX-99.1`); `index.json` does not. Microsoft's Ex-99.1 is ~900 KB (statement tables included),
  Apple's ~170 KB.
- **Public transcript pages**, `LIVE`: Microsoft's investor-relations page and a third-party site
  both allow ARA-1 under robots.txt; Seeking Alpha answers HTTP 403 and Yahoo Finance's transcript
  URL 404. Microsoft's page places the label on its own line and gives an analyst's firm only on the
  first turn; the third-party page uses inline labels and gives firms only in the operator's
  introduction. Both sit inside navigation and "read next" furniture (`docs/tools/earnings_transcript.md`).
- **Structured-output schema limits** (found during P10, `LIVE`): Gemini's `responseJsonSchema`
  answers **HTTP 400** to `maxLength`/`maxItems`/`minLength` on objects reached through `$ref`; Groq's
  strict mode answers HTTP 400 "Failed to validate JSON" unless every property is required. A wire
  model for either provider must be flat and unconstrained; apply limits after parsing (ADR-044).
