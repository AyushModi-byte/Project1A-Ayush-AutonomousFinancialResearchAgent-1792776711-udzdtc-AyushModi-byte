# Tool T03 — `earnings_transcript`

What management said for a **fiscal** quarter: prepared remarks by speaker, each analyst question
paired with its answer, and the guidance statements, quoted verbatim with spans - or, when no
verbatim transcript is available, a *disclosed* substitute. Implemented in P10. Spec fields follow
Blueprint §6 T03; requirements PRD §19, §28, §36, §52, Blueprint §15 R2 and R9.

| Field | Value |
|---|---|
| **Purpose** | Management commentary, Q&A and guidance for one fiscal quarter. |
| **Use when** | A report needs what management said or guided, or how it answered analysts. |
| **Do not use for** | Figures (T04 `financial_data_api`); filings and risk factors (T01 `sec_filing_search`). |
| **Modules** | `tools/earnings_transcript.py` (tool, chain), `transcript_models.py`, `transcript_parse.py` (speakers, Q&A, chunks), `transcript_guidance.py` (rules + verified LLM), `transcript_fmp.py`, `transcript_web.py`, `transcript_sec.py`, `transcript_assemble.py` (disclosure, caps, provenance), `transcript_rights.py` (copyright policy); `ara/fiscal.py` (fiscal calendars; re-exported by `synthesis/temporal.py`), `ara/fallbacks.py` |
| **Config** | `config/transcript_sources.yaml` (rights; reviewed web allowlist), `config/fallbacks.yaml` (confidence penalties) |
| **Timeout** | 60 s (a page plus two SEC documents). |
| **Cache** | `earnings_transcript`, 90 d (a published transcript is immutable). |
| **Fallback** | The `sources` argument is the in-tool chain (below). Tool-level fallbacks in the manifest: `sec_filing_search`, `web_search`, `vector_db_search`. |

## Input (`EarningsTranscriptArgs`)

| Field | Default | Notes |
|---|---|---|
| `ticker` | required | Upper-cased. |
| `quarter` | required | `Q1`-`Q4`, the **fiscal** quarter as the company names it. |
| `year` | required | The **fiscal** year as the company names it: the calendar year in which it *ends*. |
| `sources` | `[fmp, web, sec_filings, memory]` | Order of the chain. The prompt's order is `[fmp, sec_filings, web, memory]` (ADR-041). |
| `max_chars` | 60,000 | Cap on returned chunk text; what is cut is counted in `omitted_chunks`. |

## Fiscal quarters, never calendar ones (`ara/fiscal.py`)

SEC's `fiscalYearEnd` is read per company (`0630` Microsoft, `0926` Apple, `0131` NVIDIA, observed
2026-10-05) and a fiscal year is named for the calendar year it ends in. So the same label is a
different period for each company:

| Company | `FY2026 Q1` | `FY2026 Q4` | Convention |
|---|---|---|---|
| Microsoft | Jul - Sep 2025 | Apr - Jun 2026 | `fiscal_jul_jun` |
| Apple | Oct - Dec 2025 | Jul - Sep 2026 | `fiscal_oct_sep` |
| NVIDIA | Feb - Apr 2025 | Nov 2025 - Jan 2026 | `fiscal_feb_jan` |

Boundaries are month ends; 52/53-week filers end a few days either side, so `exact_dates` is
`false` and matching allows 7 days. An unreadable year-end is a `DataQualityError`, never December.
A quarter that has not ended is **not found** (and no source is asked). The result's
`fiscal_period` states the months covered, so a report can print what "Q3" meant.

## The chain

| Source | Key | Returns | Penalty | Notes |
|---|---|---|---|---|
| `fmp` | `FMP_API_KEY` | verbatim transcript | 0.00 | **Paid endpoint; HTTP 402 on the free plan** (re-verified 2026-10-05). Reported as paywalled; the success shape is unverified (TD-048). |
| `web` | none | verbatim transcript | 0.05 | The **issuer's own** published page, only where a person listed it (`config/transcript_sources.yaml`; today Microsoft). robots.txt obeyed; the page verified to be that quarter. |
| `sec_filings` | none | **not a transcript** | 0.30 | The Ex-99.1 earnings release and the MD&A of the 10-Q (10-K for a fourth quarter). |
| `memory` | - | transcript stored earlier | 0.15 | The store is built in P15; until then reported *unavailable* and never faked. |

A source is **skipped** when it cannot be asked (no key, paywalled, allowance spent), **not_found**
when it has nothing for the quarter, **rejected** when what came back is not that quarter or not a
call, and **error** when it failed; the next source is tried in every case and every outcome is in
`attempts`. Penalties are policy defaults awaiting calibration (TD-049): they encode the order of
trust, not a measurement.

### A substitute is not a transcript

`not_a_transcript` is `true`, `is_transcript` is `false`, `disclosure` begins **"NOT A TRANSCRIPT."**
and names what was tried and why it failed, and the chunks are `release_section` / `mdna_section`
(never `prepared_remarks` / `qa_pair`; the model enforces it). It has no analyst questions and its
prose is edited, so it supports claims about reported results and stated outlook, not about what
was said or how management answered. A 10-K MD&A covers the whole year, which the result says.
`ToolResult.status` is `fallback` with `served_by` and the configured `confidence_penalty`.

Provenance is one entry per document: the release (`earnings_release`, tier 3: management
commentary, *furnished* under Item 2.02) and the MD&A (`10-Q`/`10-K`, tier 1: *filed*), each with its
accession, URL, period, `retrieved_at` and a hash of the text.

### Why the web page comes before the SEC substitute

The prompt and Blueprint list the substitute first. A verbatim transcript is strictly better evidence
for Q&A and guidance, and the SEC documents exist for every quarter anyway, so the default tries the
page first (ADR-041). `sources=["fmp","sec_filings","web","memory"]` restores the prompt's order.

## Parsing (`transcript_parse.py`)

Built from two real layouts read on 2026-10-05 (not stored): Microsoft's page puts the label on a
line of its own (`SATYA NADELLA:`) and gives an analyst's firm only on the first turn; a public
transcript page uses inline labels (`Amit Daryanani: ...`) with firms only in the operator's
introduction. Both are wrapped in navigation, glossaries and "read next" lists; one contains a
paragraph that *begins* `Amy, two related questions:` inside an answer.

| Rule | Why |
|---|---|
| A label is a speaker only when **confirmed**: the operator, a name labelling ≥ 2 lines, or one the operator introduces | `Advanced Nodes: ...` (glossary) and `Amy, two related questions:` are not turns |
| The transcript starts at the first confirmed speaker and ends where **prose** ends; an operator takes no continuation lines | page furniture before and after |
| Analysts are those the operator introduces; the call's first speaker, if they open with welcome / safe harbour, is **IR**, and IR moderator turns are in no answer | MSFT: IR interjects between answers and the operator |
| **One chunk per prepared-remarks turn**; one chunk per **analyst question + the management answer** (a follow-up after an answer is its own pair) | PRD §28 |
| An analyst turn nobody answered ("Great, thank you.") is not a pair | a courtesy, not a question |
| Firm carried forward from wherever first given; stage directions after a turn are dropped | |
| No confirmable speaker → `DataQualityError`; nothing is attributed that the page did not attribute | no invented structure |

Every span is an offset into the normalised transcript and every chunk's text is the verbatim
slice at its span (tested). Run against the real pages, in memory: Microsoft FY2026 Q4 → 39 turns, 6
analysts, **7 Q&A pairs** (one analyst's follow-up its own pair), 10 prepared-remarks chunks, the
nav menus before and after dropped; the public Apple page → IR identified, 7 analysts, the
glossary and "read next" list excluded.

## Guidance (`transcript_guidance.py`)

**Rules** read management's turns (never an analyst's or the operator's) sentence by sentence and
keep those with a forward verb (*expect*, *anticipate*, *project*, *should be*, *guiding* ...) and a
figure or a period, or - for noun cues (*guidance*, *outlook*, *target*) - a figure and no
past-tense result verb. The statement is the sentence **exactly as spoken**, its figures are the
substrings in it, and `char_span` indexes the transcript. Safe-harbour language and "we do not
provide guidance" are excluded. Tuned on the real calls: Microsoft's whole first-quarter and
full-year outlook (25 statements after dropping three lead-ins and one past-tense capex sentence),
Apple's September-quarter guide (12).

**An LLM may help, and cannot cite what is not there.** A model (task `extract`) is shown
management's text and proposes `quote` + labels. A proposal is kept only if its quote is a verbatim
substring (whitespace-collapsed) **whose span we compute**, inside a **management** turn, with
every listed figure in the quote. It then annotates an overlapping rules statement or is added
(`method: "rules+llm"`); otherwise it is counted in `guidance_rejected`. The model cannot remove or
alter a rules statement. Live (Gemini, 2026-10-05) it added one the rules missed ("we expect to have
our Cobalt 200 racks in over 25 datacenters ..."), verified verbatim. The model sees only the first
6,000 characters of management text (the free-tier token ceiling), which the result notes (TD-053).

## Copyright hygiene (`transcript_rights.py`)

Every result carries a `rights` notice from `config/transcript_sources.yaml`:

| Source | Basis | May store full text | Quote limit |
|---|---|---|---|
| `fmp` | licensed API | no | 75 words |
| `web` | issuer published | no | 75 words |
| `memory` | as stored | no | 75 words |
| `sec_filings` | public record | yes | none |

The limits are **ARA-1 policy** (conservative, mechanical), not a legal conclusion. `excerpt()` cuts
at a word with a visible `[...]` and refuses an uncited quote; `storable_chunks()` yields nothing for
a source that may not be stored whole (memory then keeps cited excerpts). **No transcript text is in
the repository**: the prompt allows recording a transcript only if redistribution is permitted, and
it is not clearly permitted for either page ARA-1 can read. Third-party transcript sites
(fool.com, seekingalpha.com, finance.yahoo.com) are recorded as *not cleared* with the reason; none
is fetched.

## Errors

| Situation | Behaviour |
|---|---|
| FMP HTTP 402 | `ToolAuthError` (paywalled); source `skipped`; chain continues. |
| FMP row for another quarter/year | `FilingNotFoundError` "fiscal-quarter mismatch"; never returned. |
| Issuer page for another quarter, dated outside the window, or redirected off the reviewed path | `rejected`/`not_found` with the reason. |
| robots.txt disallows | The page is not requested. |
| Text that does not parse as a call | `rejected` - never returned as a transcript. |
| Quarter not yet ended | `FilingNotFoundError`; no source asked. |
| Ended, nothing on file | `FilingNotFoundError` listing every source tried; "Nothing is invented." |
| Unknown company / unreadable fiscal year-end | `EntityNotFoundError` / `DataQualityError`. |
| Memory not built (P15) | `skipped`, said plainly. |

## Metering

No executor-level provider (ADR-033): FMP's 250/day through its own guard (a 402 still counts, it
reached FMP), the page fetcher's 30/min `webfetch` cap, SEC's pacing in T01's client.

## Tests

- `tests/unit/test_fiscal.py`: the three real calendars, naming, SEC `fiscalYearEnd`, `locate`.
- `test_transcript_parse.py`: golden parses of three **synthetic** layouts, spans, degenerate input.
- `test_transcript_guidance.py`: rules per sentence, exclusions, LLM verification with the real
  `ModelResult`, the wire-schema regression guard.
- `test_transcript_rights.py`, `test_transcript_sources.py` (FMP's real 402; SEC recordings; synthetic
  issuer pages), `test_earnings_transcript_tool.py` (the chain with scripted sources).
- `tests/component/test_transcript_tool.py`: through the real executor, governor and cache on the
  SEC/FMP recordings; `test_transcript_live.py` (`ARA_LIVE=1`): 5 live checks including a real LLM.
- Recorded by `python -m scripts.record_transcript_cassettes` into `tests/fixtures/earnings_transcript/`.

## Known limits

- Only Microsoft has a reviewed issuer page; every other company falls to the SEC substitute (TD-051).
- No real transcript is recorded; the parser is tested on invented text in the real layouts, and was
  additionally exercised on two real pages in memory (TD-050).
- The success shape of FMP's transcript endpoint is unobserved on the free plan (TD-048).
- Penalties are policy defaults (TD-049). The executor caches `data` locally for 90 days, including
  chunk text, even where `store_full_text` is false; P15 must apply `storable_chunks` (TD-052).
- Parsing needs speaker labels; a transcript with none is rejected rather than guessed.
