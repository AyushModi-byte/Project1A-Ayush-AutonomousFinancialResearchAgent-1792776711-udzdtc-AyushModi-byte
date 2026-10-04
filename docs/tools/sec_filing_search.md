# Tool T01 — `sec_filing_search`

Official SEC filings (10-K, 10-Q, 8-K, DEF 14A), sectioned and citable, plus standardised XBRL
numbers. Implemented in P07. Spec fields follow Blueprint §6; requirement SEC-003.

| Field | Value |
|---|---|
| **Purpose** | Audited facts, risk factors, MD&A, segment disclosures, restatement signals — what a company itself disclosed to the SEC. |
| **Use when** | A report needs a Tier-1 source (`config/source_tiers.yaml`): a risk factor, a segment figure, a filed number. |
| **Do not use for** | News, prices, analyst opinion, transcripts (see T02, T04, T03). |
| **Module** | `tools/sec_edgar.py` (tool), `tools/sec_client.py` (HTTP), `tools/sec_html.py` + `tools/sec_sections.py` (parsing), `tools/sec_xbrl.py` (numerics), `tools/sec_index.py`, `tools/sec_select.py`, `tools/sec_models.py` |
| **Provider / auth** | SEC EDGAR (`data.sec.gov` JSON, `www.sec.gov/Archives`). No key. A descriptive `User-Agent` built from `SEC_CONTACT_EMAIL` is mandatory. |
| **Rate** | SEC publishes 10 requests/second; ARA-1 paces at **5** (`config/budgets.yaml`) and refuses any configured rate above 10. |
| **Timeout** | 45 s per logical call (a 10-K is megabytes). |
| **Cache** | Result: `sec_filing`, 30 days (filings are immutable once accepted). Ticker map: 7 days. Filing index: 24 h. |
| **Fallback chain** | Declared, not yet walked (P34): EDGAR full-text search (T01-internal, not implemented) → XBRL numerics (`financial_data_api`, which owns the SEC XBRL path from P08) → `web_search` restricted to sec.gov → `vector_db_search` (memory). In `tools/manifest.yaml`. |

## Input

Schema generated from `tools.sec_models.SecFilingArgs`. Required: `ticker`, `filing_type`. Matches
source A2.2/A2.4 (`year` optional; `required` omits it — ledger row A-17).

| Field | Type | Meaning |
|---|---|---|
| `ticker` | string | Resolved to a CIK from SEC's own company-tickers file — never guessed. `BRK.B` resolves to `BRK-B`. |
| `filing_type` | `10-K` \| `10-Q` \| `8-K` \| `DEF 14A` | Exact form. A `10-K/A` is a different form and is not returned for `10-K`. |
| `year` | int, optional | **10-K/10-Q: the year the period of report ends in** (a period ending 25 Jan 2026 is 2026). **8-K/DEF 14A: the filing year.** Omitted → most recent. |
| `section` | enum, optional | `outline` (default), `full`, `business`, `risk_factors`, `mdna`, `market_risk`, `financial_statements`, `segment_note`, `legal_proceedings`, `properties`, `cybersecurity`, `controls`, `exhibits`. |
| `accession` | string, optional | Exact accession (`0001628280-26-003952`). Overrides `year`; its form must match `filing_type`. |
| `max_chars` | int 1 000–200 000 (default 40 000) | Budget for returned text. |
| `chunk_offset` | int ≥ 0 | Resume point for a section that did not fit; use the previous `next_chunk_offset`. |
| `concepts` | list ≤ 20 | XBRL concept names. With no `section`, **no document is downloaded**. |

## Output (`SecFilingData`)

`company` (ticker, CIK, name, SIC, fiscal year end) · `filing` (**accession, form, filing_date,
period_of_report, url**, primary document, 8-K `items`, `document_chars`, `raw_sha256`) ·
`retrieved_at` · `other_filings` (alternatives, pick one by accession) · `outline` (every located Item
with its span) · `section` (chunked text: `chunks[]` each with `title`, `category`, `text`,
`char_span`; `total_chunks`, `truncated`, `next_chunk_offset`, `split_method`) · `xbrl[]` ·
`xbrl_missing_concepts` · `parser_version` · `notes` (disclosures).

Statuses: `ok`; `partial` when a requested section or every requested concept could not be found
(the `notes` say which). Never an empty success.

### Provenance (requirement 6)

Every `ToolResult` carries `Provenance` with `accession`, `url`, `retrieved_at` (injected clock),
`as_of` (= period of report; for a DEF 14A the filing date, because EDGAR's `reportDate` there is the
future meeting), `raw_hash` (SHA-256 of the downloaded bytes), tier 1. One entry per returned chunk,
each with a `snippet` and `char_span` such that **`document_text[char_span] == snippet`**.

`char_span` values index the text produced by `tools/sec_html.py` (`parser_version` is returned beside
them). Re-parsing the same bytes reproduces them; a parser change bumps the version.

> The executor's cache stores `data` only, so a cache hit has no `provenance` (TD-031). `data`
> therefore carries accession, URL, period, filing date, hash, `retrieved_at` and every span — a
> citation can be rebuilt from it alone.

## How a filing is parsed

1. **HTML → blocks** (stdlib `html.parser`, ADR-027): paragraphs and table rows, with each block's
   *emphasis fraction* and bold lead-in length. Hidden inline-XBRL, scripts, and "Table of Contents"
   page furniture are dropped. Decoding honours the declared charset, then Windows-1252.
2. **Items**: candidates must carry the Item's own title ("Item 1A. Risk Factors"), which rejects the
   running page headers and bare TOC cells some filings print. Of several candidates for one Item the
   one governing the **longest span** wins (the TOC row governs one line); survivors are put in
   canonical order by weighted longest-increasing-subsequence. 10-Q Items are numbered per Part.
3. **Risk factors**: an emphasised sentence ending in a full stop opens a risk factor; emphasised
   lines without one that mention "risk" are group headings (`category`); a bold *lead-in sentence*
   inside an ordinary paragraph also counts (Microsoft). If a filing has no usable emphasis the
   section is returned whole with `split_method: "none"` and a note — never guessed.
4. **Segment note**: the numbered note whose title mentions segments, searched in Item 8, then Item
   15, then the whole document (NVIDIA prints its statements under Item 15; Palantir numbers notes
   `13.` without the word "Note").
5. **Item 8 pointer**: if Item 8 is only a pointer (< 1 500 chars) and Item 15 is far larger, Item 15
   is returned **and the substitution is disclosed** in `notes`.

Long sections are windowed into ≈ 6 000-character paragraph-aligned chunks, so every part of a
section is reachable by paging and each chunk is separately citable.

## XBRL

`concepts` returns `XbrlSeries` per (concept, unit, period): **every filing that reported the period,
ordered by `filed`**. `restated` is true only when two filings disagree about the value; repetition
is not restatement. Series are keyed on `(start, end)`, never on `fy` — SEC's `fy`/`fp` describe the
*filing*, so a FY2019 comparative inside the FY2021 10-K says 2021. Values are `Decimal`. One concept
uses `companyconcept`; several use `companyfacts`. Exposed as functions for T04's fallback (P08):
`parse_company_facts`, `parse_company_concept`, `select_series`.

## Errors

| Situation | Exception | Class | Attempt outcome |
|---|---|---|---|
| Unknown / private / newly listed ticker | `EntityNotFoundError` | quality | `data_quality` |
| No filing for form/year/accession | `FilingNotFoundError` | quality | `data_quality` |
| 403 undeclared User-Agent | `ToolAuthError` | permanent | `auth_error` |
| 403 rate threshold, or 429 (with `Retry-After`) | `ToolRateLimitError` | transient | `rate_limited` |
| 5xx / connection failure | `ToolUnavailableError` | transient | `server_error` |
| Timeout | `ToolTimeoutError` | transient | `timeout` |
| Document over 30 MB, or no readable text | `DataQualityError` | quality | `data_quality` |
| Not JSON / unexpected shape | `SchemaValidationError` | permanent | `malformed` |

The tool never retries or masks; the executor classifies. Documents are streamed and abandoned at the
byte cap (decoded size, so a compression bomb is bounded).

## Compliance (SEC-003)

* `User-Agent` attached **per request** by the client regardless of any injected `httpx` client;
  construction raises `ConfigError` without `SEC_CONTACT_EMAIL`, so no code path sends undeclared.
* Every physical request takes a permit from the shared `sec` bucket; with no limiter the client paces
  itself at 5/s. Verified 2026-10-04 against
  <https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data> ("Current max
  request rate: 10 requests/second"; page updated 2024-06-26).

## Tests

`tests/unit/test_sec_{html,sections,xbrl,index,select,client,edgar_tool}.py`; real recorded traffic in
`tests/component/test_sec_tool.py`; pipeline in `tests/integration/test_sec_pipeline.py`; live in
`tests/component/test_sec_live.py` (`ARA_LIVE=1 pytest -m live tests/component/test_sec_live.py`).
Cassettes: `tests/fixtures/sec_filing_search/` (recorded 2026-10-04 by
`python -m scripts.record_sec_cassettes`; real bodies unmodified; the operator's contact address
replaced by `sec-contact@example.invalid`).

## Known limits

Emphasis is read from inline `style` and `<b>/<i>` only; a filing styled purely by CSS classes will
fall back to `split_method: "none"`. Pre-2001 filings (plain-text submissions) are found but not read.
8-Ks and proxies are returned whole (no Item parsing); an 8-K's item numbers come from the index.
See `docs/TECHNICAL_DEBT.md` TD-030..TD-034.
