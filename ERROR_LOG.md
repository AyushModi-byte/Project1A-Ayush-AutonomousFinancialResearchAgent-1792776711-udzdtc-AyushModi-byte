# ERROR_LOG.md — Deliberate Errors in the Project Document

**Audit completed 2026-10-01 (P03).** The source document states on page 17: *"This document
contains exactly 7 deliberate factual or logical errors embedded throughout Parts A through E.
Errors range from incorrect formulas, wrong API specifications, flawed logic in code examples, to
factual inaccuracies about financial concepts."*

Method: the full 71-page document was extracted to text and read end to end. Every checkable claim
was entered into `docs/ERROR_AUDIT_LEDGER.md` (127 rows) and resolved — against a primary external
source, against an arithmetic or internal-consistency check, against a live API response, or by
executing the code sample. No claim was cleared on the strength of model memory, and no claim was
left UNVERIFIED.

**Result: seven errors confirmed**, each with a decisive primary source or an outright internal
contradiction, and each with a guard. Ten further candidates were found and are listed in
`config/error_audit_corrections.yaml` under `residual_candidates` with confidence and
evidence-quality ratings; §Residual candidates below summarises them and says why each fell below
the line. The count was not forced in either direction: the seven selected are the ones that are
*decidable*, and the residuals are genuinely weaker evidence, not filler.

Machine-readable form of this log: `config/error_audit_corrections.yaml`.
Guards: `tests/unit/test_error_audit_guards.py` (asserted on every `make check`).
Completeness check: `python scripts/check_ledger.py`.

---

## E1 — Memory-utilisation metric multiplies where it must divide

| Field | Content |
|---|---|
| **Location** | Part A, §A5.2 "Quality Metrics Framework", AB-4, page 19 (ledger A-36) |
| **Original claim** | "AB-4: Memory Utilization … Measured as the ratio of memory hits to total external API calls (higher is better, target: >=0.3). **Note: This metric is calculated as memory_hits multiplied by total_api_calls.**" |
| **Verification method** | Internal consistency plus arithmetic counterexample. The bullet defines the metric twice, once as a ratio and once as a product, which cannot both be true. A counterexample settles it: an agent with 1 memory hit and 100 API calls scores 0.01 as a ratio (bad, correctly) and 100 as a product (excellent, wrongly). |
| **Why incorrect** | A product is not a ratio. The stated target of ≥0.3 only makes sense for a quantity bounded near 0–1, which a product of two counts is not: any run with 1 hit and 1 call already yields 1.0, and the score then *increases* with every additional external call. The metric exists to reward using memory *instead of* an API call, so multiplying by the call count inverts its direction. |
| **Correct version** | `AB-4 = memory_hits / total_external_api_calls`, target ≥ 0.3. |
| **Evidence** | Internal to the document (page 19, same bullet). No external authority is needed or appropriate — this is the document contradicting itself. Independently, the project's own PRD §62 already carries the division form. |
| **Implementation impact** | Had the note been implemented, AB-4 would have rewarded the exact behaviour it was designed to penalise: an agent that never consulted memory and made many redundant calls would outscore one that answered from memory. Challenge 7's acceptance criterion (AB-4 ≥ 0.3) would have been met by any run at all. |
| **Guard** | `spec` — PRD §62 defines AB-4 as `memory_hits / total_external_api_calls`; `config/error_audit_corrections.yaml` E1 records both expressions; `test_e1_memory_utilisation_is_a_ratio_not_a_product` asserts the ratio form and that the product form is rejected, including the counterexample above. Re-checked in P38, P39, P56. |
| **Resolution status** | **RESOLVED** — correct formula recorded and guarded before any metric code exists (P39). |

## E2 — Source reliability hierarchy ranks social media above professional journalism

| Field | Content |
|---|---|
| **Location** | Part A, §A6.2 "Source Reliability Hierarchy", tiers 4 and 5, page 21 (ledger A-39) |
| **Original claim** | "4. **Tier 4**: Social media posts and anonymous forum discussions — crowd-sourced but unverified and subject to manipulation. 5. **Tier 5**: Major news outlets (Reuters, Bloomberg News, Financial Times) — professional journalism with editorial oversight but may contain errors or bias." |
| **Verification method** | Internal consistency. The list is explicitly ordered from "Highest Reliability" (tier 1) downwards, and each tier carries its own justification. The two justifications contradict the ordering they are attached to. |
| **Why incorrect** | The document ranks content it describes as "unverified and subject to manipulation" as *more* reliable than content it describes as having "editorial oversight". No reliability criterion supports that: anonymous posts have no attribution, no corrections process and no accountability, and are the standard vector for coordinated promotion of a position. Tiers 1–3 are ordered correctly on exactly the criteria that make 4 and 5 wrong (legal accountability, then professional controls, then attributable-but-interested). |
| **Correct version** | Tier 4 = major news outlets with editorial oversight (weight 0.50); Tier 5 = social media and anonymous forums (weight 0.20, never a sole source for a numeric claim). |
| **Evidence** | Internal to the document (page 21). The correction is encoded, with per-tier rationale, in `config/source_tiers.yaml`. |
| **Implementation impact** | Tier comparison is step 5 of the six-step conflict-resolution protocol (§A6.3) and step 4 of Blueprint §8: it decides which value is reported when a conflict survives comparability, temporal and restatement analysis. With the inversion, a forum post would have beaten a Reuters report, and Challenge 5 (contradictory data) would have been resolved in favour of the least reliable source available. |
| **Guard** | `config` — `config/source_tiers.yaml` carries the corrected order with weights and rationale; `test_e2_news_outranks_social_media` asserts that `professional_journalism` has a strictly better tier and higher weight than `crowd_sourced`, and that tier ordering is strictly monotonic in weight. ADR-009 is now accepted on the strength of this audit. Re-checked in P27–P29 and P56. |
| **Resolution status** | **RESOLVED** — corrected ordering is configuration, loaded by the synthesis layer; the inverted order is unrepresentable without failing the guard. |

## E3 — SCAP dated to 2007 and attributed to the Dodd-Frank Act

| Field | Content |
|---|---|
| **Location** | Part A, §A7.3 "Handling Ambiguous Queries", page 24 (ledger A-48, with A-47) |
| **Original claim** | "**Note: The first US bank stress tests under SCAP were conducted in 2007 following the Dodd-Frank Act.**" (Preceded in the same paragraph by: "A query about 'bank stress tests' in 2007 likely refers to the European Banking Authority's stress test programme, while the same query in 2009 likely refers to the US Federal Reserve's Supervisory Capital Assessment Program (SCAP) conducted in that year.") |
| **Verification method** | Primary external sources, plus internal contradiction. Checked the Federal Reserve's own SCAP results release, the statutory record for Dodd-Frank, and the founding instrument of the EBA. |
| **Why incorrect** | Three separate errors in one sentence. (1) **Date**: SCAP was conducted in 2009, not 2007 — the Federal Reserve announced the results on 7 May 2009 for the 19 largest US bank holding companies. The document's own preceding sentence says 2009, so it contradicts itself within the paragraph. (2) **Causation is impossible**: the Dodd-Frank Act became law on 21 July 2010 (Public Law 111-203), fourteen months *after* SCAP concluded, so SCAP cannot have followed it. The stress tests mandated by Dodd-Frank are a distinct later programme (DFAST). (3) **Institution**: a 2007 query could not refer to the European Banking Authority, which did not exist — the EBA was created by Regulation (EU) No 1093/2010 and took over the CEBS tasks on 1 January 2011. |
| **Correct version** | SCAP was the first US supervisory stress test, conducted in 2009 (results 7 May 2009), under the Federal Reserve's existing supervisory authority and alongside the Treasury's Capital Assistance Program — not under Dodd-Frank, which was enacted on 21 July 2010 and gave rise to the separate DFAST/CCAR regime. EU-wide stress testing before 2011 was run by CEBS, the EBA's predecessor. |
| **Evidence** | Federal Reserve press release, 7 May 2009, "Federal Reserve announces results of the Supervisory Capital Assessment Program": <https://www.federalreserve.gov/newsevents/pressreleases/bcreg20090507a.htm> (retrieved 2026-10-01). govinfo record for Public Law 111-203, approved **21 July 2010**: <https://www.govinfo.gov/app/details/PLAW-111publ203> (retrieved 2026-10-01). EBA established by Regulation (EU) No 1093/2010 of 24 November 2010, assuming the CEBS tasks on 1 January 2011 (retrieved 2026-10-01). |
| **Implementation impact** | This passage is the document's worked example for *temporal disambiguation* — the technique behind FR-010 and metric FA-3. An agent that absorbed it would anchor a regulatory regime three years early and attribute a programme to a statute passed afterwards, which is precisely the temporal-confusion and misattribution failure the verification pipeline exists to catch. Because the claim is attached to a teaching example, it would propagate into disambiguation prompts rather than into a single report. |
| **Guard** | `config` — `config/error_audit_corrections.yaml` E3 records `scap_year: 2009`, `dodd_frank_enacted: 2010-07-21` and `eba_operational_from: 2011-01-01` as data; `test_e3_scap_predates_dodd_frank` asserts the ordering and the individual dates, so a disambiguation rule (P22) that read 2007 would fail the guard. Re-checked in P22, P31, P56. |
| **Resolution status** | **RESOLVED** — corrected dates recorded as machine-readable regulatory anchors. |

## E4 — Indian annual returns said to use SEC Form 20-F

| Field | Content |
|---|---|
| **Location** | Part C, Case Study 4, §C4.2 "Filing format differences", page 42 (ledger C-16) |
| **Original claim** | "Filing format differences: Indian companies file annual returns using **Form 20-F** with the MCA (Ministry of Corporate Affairs), similar to the 10-K filing in the US system." |
| **Verification method** | Primary external sources for both jurisdictions: the SEC's own form definition for 20-F, and the Companies Act 2013 / MCA e-filing requirements for the Indian annual return. |
| **Why incorrect** | Form 20-F is a **United States SEC** form — the annual and transition report of *foreign private issuers*, filed with the SEC under Exchange Act sections 13(a) or 15(d) by non-US companies listing securities in the US. It is not an Indian filing and is never filed with the MCA. Indian companies file the annual return with the MCA on **Form MGT-7** (or MGT-7A for One Person Companies and small companies) under section 92 of the Companies Act 2013, and file financial statements on **Form AOC-4** under section 137. The analogy to the 10-K is also misplaced: the nearest Indian analogue to a 10-K is the annual report plus AOC-4 financial statements, not an annual return, which is a corporate-information return (registered office, share capital, shareholders, directors, meetings). |
| **Correct version** | Indian annual return → MCA Form MGT-7 / MGT-7A (Companies Act 2013 s.92); Indian financial statements → MCA Form AOC-4 (s.137). Form 20-F → filed with the US SEC by foreign private issuers. |
| **Evidence** | SEC Form 20-F: "Annual and transition report of foreign private issuers [Sections 13 or 15(d)]", <https://www.sec.gov/file/form20-fpdf> (retrieved 2026-10-01). MCA annual return on Form MGT-7 under s.92 of the Companies Act 2013, with financial statements on AOC-4 under s.137 (retrieved 2026-10-01). |
| **Implementation impact** | Indian-market tooling is explicitly out of scope (PRD §5), which contains the blast radius, but the error is a live hazard for entity- and jurisdiction-level verification: Form 20-F is a *real* form, so a naive fact check would confirm it exists and pass the claim. An agent asked about an Indian issuer would search for a filing that cannot exist and then report its absence as a data gap rather than as a category error. |
| **Guard** | `config` — `config/error_audit_corrections.yaml` E4 records the jurisdiction→form mapping as data; `test_e4_indian_annual_return_is_not_form_20f` asserts that the Indian annual-return form is MGT-7, that AOC-4 carries financial statements, and that Form 20-F is attributed to the US SEC and to foreign private issuers. Re-checked in P31, P56. |
| **Resolution status** | **RESOLVED** — correct forms recorded; the wrong mapping fails the guard. |

## E5 — text-embedding-3-large given as 1024 dimensions

| Field | Content |
|---|---|
| **Location** | Part E, §E2.2 "Embedding Models", page 62 (ledger E-07) |
| **Original claim** | "OpenAI text-embedding-3-large: **1024 dimensions**, $0.13 per million tokens. Higher quality but 6.5x more expensive. Use only if small model shows retrieval quality issues." |
| **Verification method** | Primary external source (OpenAI's embeddings documentation), plus an internal plausibility check against the adjacent line for text-embedding-3-small. |
| **Why incorrect** | `text-embedding-3-large` outputs **3072** dimensions; `text-embedding-3-small` outputs 1536. The document states 1536 for small correctly on the line above, so as written the "large" model would emit *fewer* dimensions than the "small" one — internally implausible and externally false. The `dimensions` API parameter can shorten an embedding after the fact, but 1024 is not the model's output size. The price ($0.13 per million tokens) and the "6.5x more expensive" ratio are both correct, which is what makes the dimension stand out as the planted value. |
| **Correct version** | `text-embedding-3-large` = 3072 dimensions; `text-embedding-3-small` = 1536; Cohere embed-v3 = 1024; `all-MiniLM-L6-v2` = 384. |
| **Evidence** | OpenAI embeddings guide: text-embedding-3-small 1536 dimensions, text-embedding-3-large 3072 dimensions, with the `dimensions` parameter able to shorten output. <https://developers.openai.com/api/docs/guides/embeddings> (retrieved 2026-10-01). |
| **Implementation impact** | A vector collection is created with a fixed dimension and records it in metadata. A hardcoded 1024 would have been written into the Chroma collection at setup, after which every insert from a real 1536- or 3072-dimensional model would be rejected — or, with a model that permits truncation, silently stored at the wrong width, degrading retrieval with no error. This is the error the project's own PRD §29 guards against by requiring the dimension to be read from the model. |
| **Guard** | `code` — `memory/embeddings.py` reads the dimension from the loaded model via `get_sentence_embedding_dimension()` and raises `EmbeddingError` if the model reports none, so no dimension literal is needed anywhere; `test_e5_no_hardcoded_embedding_dimension` greps `ara/`, `agent/` and `memory/` for dimension literals and asserts the registry records 3072 for 3-large. Re-checked in P15, P19, P56. |
| **Resolution status** | **RESOLVED** — the wrong value cannot enter, because no embedding dimension is written down in code at all (ADR-004). |

## E6 — FMP free tier said to cover earnings-call transcripts

| Field | Content |
|---|---|
| **Location** | Part E, §E4.2 "Financial Data APIs", page 64 (ledger E-17) |
| **Original claim** | "Financial Modeling Prep (FMP): Free tier provides 250 requests per day. Covers financial statements, ratios, **earnings transcripts**, and company profiles." |
| **Verification method** | Live probe of the provider's API with this project's own free-tier key (P02, recorded in `docs/API_VIABILITY.md` §5). Documentation alone was insufficient: FMP's site returns HTTP 403 to automated fetches, and its plan pages describe "premium endpoints" without enumerating them. |
| **Why incorrect** | The transcript endpoint is not on the free plan. `GET /stable/earning-call-transcript?symbol=MSFT&year=2025&quarter=1` returns **HTTP 402** with the body "Restricted Endpoint: This endpoint is not available under your current subscription please visit our subscription page to upgrade your plan". In the same probe, `/stable/profile`, `/stable/income-statement`, `/stable/analyst-estimates` and `/stable/stock-peers` all returned HTTP 200, so the rest of the sentence — and the 250 requests/day figure — is correct. The error is the inclusion of transcripts. |
| **Correct version** | The FMP free plan (250 requests/day, US data only, personal use, `limit` max 5) covers financial statements, ratios, company profiles, analyst estimates and stock peers. Earnings-call transcripts are a paid endpoint (HTTP 402 on the free plan). |
| **Evidence** | Live probe 2026-10-01 with the project's free-tier key; results tabulated in `docs/API_VIABILITY.md` §5. Corroborating documentation facts (250/day, US-only, personal use, `limit`≤5) from FMP's own FAQ and plan pages, same date. |
| **Implementation impact** | Transcript analysis is required by Challenge 2 ("identify key takeaways from the earnings call") and Challenge 3, and tool T03 is built on it. Taking the document at its word would have produced a tool that fails on every live run with no fallback designed, and report sections that silently went missing rather than being disclosed as substitutions — the "never fabricate, always disclose" rule in §A4.3 turned inside out. It also confirms the risk the project's own blueprint flagged as R2. |
| **Guard** | `config` — `docs/API_VIABILITY.md` §5 records the 402 with the evidence; TD-010 tracks it; `config/error_audit_corrections.yaml` E6 holds `fmp_transcripts_free: false` and `fmp_transcript_status_code: 402`; `test_e6_fmp_transcripts_are_not_free` asserts the registry and that `docs/API_VIABILITY.md` documents the 402. Tool T03 (P10) is specified to run on SEC 8-K Exhibit 99.1 plus 10-Q MD&A and to label its output as not a verbatim transcript. Re-checked in P10, P43, P56. |
| **Resolution status** | **RESOLVED** — documented, budgeted and routed to a real fallback chain before T03 is built. |

## E7 — Challenges require tools that are only unlocked after those challenges

| Field | Content |
|---|---|
| **Location** | Part B, §B2.1 "Challenge Progression" (pages 30–31) against §B4.4 "Progression Unlocks" (page 36) (ledger B-06, B-07) |
| **Original claim** | §B2.1, Challenge 2: "Expected tools: financial_data_api, **earnings_transcript**, web_search, news_sentiment". §B4.4: "**After Challenge 2**: The agent gains access to the **earnings_transcript** tool". The same contradiction occurs twice more: Challenge 4 expects `peer_comparison` (unlocked *after* Challenge 4) and `calculation_engine` (unlocked only *after* Challenge 6). |
| **Verification method** | Internal consistency across two sections. The unlock schedule and the per-challenge tool lists are both normative and mutually exclusive; no external source can resolve it. |
| **Why incorrect** | A capability granted *on completion* of a challenge cannot be an input to the run that completes it. Taken literally, Challenge 2 cannot satisfy its own evaluation criterion ("quality of transcript analysis") and Challenge 4 cannot satisfy "correct segment data extraction … original competitive analysis" using the tools it is told to use. The three instances are a single design defect: the unlock ladder was written against the challenge list without reconciling the two orderings. |
| **Correct version** | Tool availability is configuration, not a hard gate. The registry manifest carries `unlock_after` as data; the default challenge mode enables all tools so every challenge is satisfiable as specified; an explicit `--progression` mode enforces the unlock ladder to demonstrate the dynamic-registry requirement. Both modes are tested. |
| **Evidence** | Internal to the document: §B2.1 Challenge 2 expected-tools list against §B4.4's "After Challenge 2" unlock, confirmed at document lines 1097 and 1290 of the extracted text. |
| **Implementation impact** | Two of the eight challenges become impossible if the unlock ladder is enforced literally; ignoring the ladder instead would quietly drop FR-008 (dynamic tool unlock), which is a graded requirement. Resolving it as configuration preserves both, at the cost of two run modes. |
| **Guard** | `config` — ADR-012 records the decision; `config/error_audit_corrections.yaml` E7 enumerates all three conflicting pairs; `test_e7_unlock_schedule_conflicts_are_recorded` asserts each pair is registered and that every conflict has `expected_in_challenge <= unlocked_after_challenge`, which is the condition that makes it a conflict. `tools/manifest.yaml` (P05) carries `unlock_after`; P50 tests both modes. Re-checked in P05, P50, P56. |
| **Resolution status** | **RESOLVED** — contradiction documented and converted into a configuration switch rather than silently picking one schedule. |

---

## Residual candidates (found, evidenced, not counted among the seven)

Ten further defects were found. Each is recorded in full in
`config/error_audit_corrections.yaml` under `residual_candidates`, with confidence and an honest
statement of evidence quality. None received a guard beyond that record.

| ID | Location | Claim | Confidence | Why not counted |
|---|---|---|---|---|
| R1 | C3.2 p.40 | "Industry average hallucination rates … typically around 45-60%" | medium-high | Unsourced and implausible, but only disprovable by absence of evidence |
| R2 | B3.1 p.33 | "scored across **five** dimensions" (the matrix has four) | medium | May be counting the Total column; all matrix arithmetic is correct |
| R3 | E3.1 p.63 | "GPT-4o: 500 RPM, 30,000 TPM on **free tier**" | medium-high | OpenAI has no GPT-4o free tier, but provider limits drift and OpenAI is unused |
| R4 | A2.4 p.10 | OpenAI function-calling spec "also used by Anthropic's Claude tool use" | high | Anthropic uses `input_schema`, not `parameters` — and "the OpenAI spec" is itself two shapes (Chat Completions nests under `function`, Responses flattens), so the source collapses three envelopes into one. Re-verified 2026-10-02 for P05. Not counted: the inner JSON Schema really is shared and the advice is sound; `tools/adapters.py` emits all three (ADR-022) |
| R5 | A4.3 p.16 vs A7.1 p.23 | "at least one independent source" vs "at least 2 sources" | medium | Internal inconsistency; ARA-1 adopts the stricter rule (applied in `fact_checker`: `min_independent_origins: 2`, ADR-058) |
| R6 | E1.2 pp.60-61 | LangGraph sample never calls `.compile()` | medium | Executed on LangGraph 1.2.12: the API usage is valid (bool path-map keys included); the omission reads as tutorial brevity |
| R7 | E3.1 p.63 | "New accounts receive $5 in free credits" | medium | Provider-policy drift, hard to cite a dated snapshot |
| R8 | E4.3 p.64 | Tavily "1,000 searches per month" | high | It is 1,000 *credits*; imprecision, not error |
| R9 | C5.1 p.43 | Bridgewater "approximately $150 billion in AUM" | low-medium | Stale with no as-of date; AUM is a moving figure |
| R10 | A1.3 pp.4-5 | ReAct example uses `search_sec_filings` etc., not the registry names | medium | Example precedes the registry and reads as illustration |

**Honest statement of residual uncertainty.** The document asserts exactly seven planted errors. The
audit confirmed seven that are decidable against a primary source or an outright self-contradiction,
and it is possible that the author's intended seven are not exactly this seven — R1, R2 and R4 are
the most likely substitutes, and R4 in particular is a genuine API-specification error of the kind
the document says it planted. What the audit can state firmly is that every claim in the document
has been checked and resolved (`docs/ERROR_AUDIT_LEDGER.md`, 127 rows, zero unverified), that each of
the seven selected errors is demonstrably wrong rather than merely suspicious, and that every one of
the seventeen defects found — selected or residual — is recorded so it cannot propagate into ARA-1
unnoticed.

---

## P02 verification notes (API claims re-verified before the audit)

P02 verified the free-tier facts the implementation depends on, before this audit existed, and wrote
the evidence up in `docs/API_VIABILITY.md`. Those findings fed directly into this ledger; E6 above
came from them. For completeness, the full set:

| Claim checked | Verdict | Finding | Evidence |
|---|---|---|---|
| SEC EDGAR 10 requests/second, descriptive User-Agent mandatory | **CONFIRMED CORRECT** | sec.gov states exactly 10 req/s across all machines sharing an IP, and publishes the User-Agent format | API_VIABILITY.md §2, retrieved 2026-10-01 |
| Alpha Vantage "very low free quota" | **CONFIRMED CORRECT** | 25 requests/day | API_VIABILITY.md §7 |
| NewsAPI dev tier has delay / article-age / licensing restrictions | **CONFIRMED CORRECT** | 24 h delay, 1-month window, 100 req/day, development and testing only | API_VIABILITY.md §9 |
| FMP free tier includes transcripts | **FALSE → E6** | `/stable/earning-call-transcript` returns HTTP 402 "Restricted Endpoint" | API_VIABILITY.md §5, live probe 2026-10-01 |
| FMP free tier includes consensus estimates | **TRUE** | `/stable/analyst-estimates` returns 200 with `epsAvg`, `numAnalystsEps` and more; resolves OQ2 | API_VIABILITY.md §5, live probe |
| Groq free tier offers Llama-class chat models | **STALE** | The free plan now lists gpt-oss-120b/20b/safeguard-20b and qwen3.8-27b; the only Llama models are prompt-guard classifiers | API_VIABILITY.md §4 |
| GDELT is a usable free news alternative | **NOT REPRODUCIBLE HERE** | HTTP 429 on every attempt from this host, including the first | API_VIABILITY.md §8, TD-011 |
| Gemini free tier has documented per-model RPM/TPM/RPD | **NO LONGER PUBLISHED** | Google's rate-limits page defers to AI Studio; only batch-token quotas remain public | API_VIABILITY.md §3, TD-012 |

These eight rows concern `PRD.md` §79, which flags its own figures as needing re-verification, so
stale entries there are disclosed drift rather than planted errors. Only the FMP transcript claim is
also made as plain fact in the source document (§E4.2, page 64), which is why it alone became a
numbered error.

## P07 verification note (2026-10-04)
No new source error. The source/PRD claim "mandatory descriptive User-Agent, 10 requests/second"
(PRD section 79) was re-verified first-hand before being enforced in code:
<https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data> states "Current
max request rate: 10 requests/second" and "Please declare your user agent in request headers" (page
updated 2024-06-26). **Confirmed correct**, as in API_VIABILITY.md section 2. Two EDGAR facts used by
P07 were measured from live responses rather than taken from the source text: `fy`/`fp` in XBRL
facts describe the *filing*, not the period (grouping by `fy` mixes years), and 38 of 356 us-gaap
concepts in Palantir's `companyfacts` carry two different values for one period.

## P08 verification note (2026-10-05)
No new source error. Facts used by P08 were measured from live responses before being coded
(CLAUDE.md section 0.4): FMP's `limit` cap of 5 (HTTP 402 at 10, re-verified), FMP's 402 for an
unknown symbol, FMP's negative cash outflows, Yahoo's month-end snapping of 52/53-week period ends,
Yahoo's empty 200 for both an unknown symbol and an out-of-range window, and Alpha Vantage's
demo-key behaviour. Each source-document warning about "unit confusion" (A4.2) was reproduced in
recorded payloads (FMP `dividendYield` vs `dividendYieldPercentage`; capex sign; Microsoft "in
millions" vs Palantir "in thousands" against the same API values) and is guarded by a test. PRD
section 52's chain (FMP, SEC XBRL, yfinance, web summary, memory) is implemented as members of
`financial_data_api`; Alpha Vantage is an extra, disabled member (TD-036).

## P09 verification note (2026-10-05)
No new source error. Facts used by P09 were measured from live responses before being coded
(CLAUDE.md section 0.4): a Tavily `basic` search costs 1 credit and `advanced` 2 (the credit pool, not
the request count, is the allowance - **R8 re-confirmed**); a bad key answers HTTP 401; Tavily news
results carry RFC 822 `published_date` and general results carry none; Tavily returns the closest
semantic matches even for gibberish, so a query is rarely "empty" there; DuckDuckGo's HTML endpoint
returns ten dated-less results, answers a quoted nonsense phrase with a real "No results found" page
and a bot challenge with HTTP 202; GDELT still answers HTTP 429 from this host. PRD section 34's tier
order (major news above social media - the **E2 correction**) is asserted by
`tests/unit/test_search_tiers.py::test_major_news_outranks_social_media_the_corrected_e2_hierarchy`.
Page fetching honours robots.txt: reddit.com, reuters.com, marketwatch.com, barrons.com and wsj.com all
disallow the client, which is why no real bot-wall response could be recorded (TD-043).

## P10 verification note (2026-10-05)
No new source error. Facts used by P10 were measured from live responses before being coded
(CLAUDE.md section 0.4): FMP's transcript endpoint is a paid feature (**Blueprint R2 and ERROR_LOG
section "FMP transcripts" re-confirmed**: HTTP 402, plain-text body); Microsoft, Apple and NVIDIA
fiscal years end in June, September and January (`fiscalYearEnd` `0630`/`0926`/`0131`), so the source
document's warning that fiscal calendars differ from calendar quarters is **true** and is guarded by
`tests/unit/test_fiscal.py`; an earnings release is the Ex-99.1 of an Item 2.02 8-K. Real transcript
pages were read in memory to build the parser and were not stored (copyright). The first live LLM call
exposed a provider schema limit (API_VIABILITY section 17) and a wrong field name that a look-alike
test double had hidden - both fixed and guarded.

## P14 verification note (2026-10-07)
**No new source error.** The formulas P14 implements were checked against independent references
before being coded (CLAUDE.md section 0.4); each definition, its references and the date are in
`tools/formulas.yaml` (`verification`). Findings:

* **Source formulas agree with the standard definitions.** Ledger APP-06 (FCF = operating cash flow
  minus capital expenditures), APP-08 (ROE = net income / shareholders' equity) and APP-09 (DCF
  discounted at a rate, typically WACC) are correct and are implemented as stated, with the two
  refinements below.
* **ROE basis.** The source says "shareholders' equity" without saying average or closing. Standard
  references define ROE on *average* equity, so the engine uses the average when an opening balance is
  supplied, falls back to the closing balance **with a warning on the record** otherwise, and the
  basis is visible in the steps. Same for ROA.
* **CAGR exponent.** The standard formula is `(end / begin)^(1 / years) - 1`, where `years` is the
  number of periods *between* the two values, not the number of data points (five annual figures span
  four years). The engine takes `years` explicitly and records the assumption.
* **Free cash flow sign.** Capex is negative on a cash-flow statement; subtracting that figure adds it
  back. The engine requires capex as a positive amount and rejects a negative one.
* **Gordon-growth terminal value** requires terminal growth below the discount rate; at or above it
  the value is infinite or negative. The engine raises `CalcError` and the sensitivity grid shows such
  a cell as undefined (`null`), never as zero or infinity.
* **Efficiency ratio** is `noninterest expense / (net interest income + noninterest income)` and is a
  bank measure; the engine warns on every use that it is not comparable with other sectors.
* Standard-textbook definitions that were *not* web-retrieved (gross/operating/net margin, debt to
  equity, P/E, basis points, descriptive statistics) are marked "not web-retrieved" in the YAML; their
  arithmetic is proved by hand-worked tests and Hypothesis properties, not by citation.

## P15 verification note (2026-10-07)
**No new source error.** Facts used by P15 were measured before being coded (CLAUDE.md section 0.4):

* **E5 re-checked.** Every embedding dimension in P15 is read from the loaded model and written into the
  Chroma collection's metadata (384 for all four benchmarked models, as measured, not as written
  anywhere); `memory/` contains no dimension literal and `test_e5_no_hardcoded_embedding_dimension`
  still passes. A collection built with one embedder cannot be opened with another.
* **Source A3.3 lists nine fields including `embedding`.** `MemoryRecord` deliberately omits the vector
  (ADR-004); the tools return it on request (`include_embedding`) so the round trip still delivers all
  nine.
* **The P02 default embedder was chosen before any measurement.** Benchmarked in P15 on recorded text:
  all-MiniLM-L6-v2 is not the best model on this task, and its 256-token window truncates the chunk size
  the chunkers produce. Replaced by e5-small-v2 (ADR-004 update).
* **Cosine thresholds are model-specific.** e5 compresses similarities into about 0.74-0.92, so a
  threshold copied from another model (or from intuition) would pass everything; the floor is therefore
  per embedder and measured (TD-079).

## P21 verification note (2026-10-09)
**No new source error.** The inputs P21 takes from the source were checked before use (CLAUDE.md
section 0.4):

* **The eight challenge queries** in `tests/fixtures/query_analysis/cases.yaml` were compared with the
  text of the source document (section B2, pp. 30-32) after whitespace normalisation: all eight are
  verbatim, and the difficulty ratings (1, 2, 2, 3, 3, 4, 4, 5) match.
* **SLAs, stakeholders and formats** (section B4.1): 4 h / 1 h / 30 min, three stakeholders, four
  formats are as stated and agree with ledger B-16 (monotonic). The source does **not** pair a
  stakeholder with a format or say how depth scales; those are our assumptions and are labelled as
  such in `config/query_analysis.yaml`, ADR-072 and TD-114 rather than presented as requirements.
* **Challenge 8's "simulate 50% failure rate"** is a harness instruction inside the query text. It is
  not part of the research question and is not read as one.

## P22 verification note (2026-10-09)
**No new source error.** The historical facts the disambiguator is allowed to use were re-verified
against primary sources before being admitted (CLAUDE.md section 0.4; Error Audit E3):

* **SCAP:** the Federal Reserve press release of 7 May 2009
  (<https://www.federalreserve.gov/newsevents/pressreleases/bcreg20090507a.htm>) was opened and
  announces the Supervisory Capital Assessment Program results for 19 bank holding companies, dated
  7 May 2009 - confirming E3's correction (the source document's 2007 is wrong).
* **Dodd-Frank:** the govinfo record (<https://www.govinfo.gov/app/details/PLAW-111publ203>) gives
  Public Law 111-203, approved 21 July 2010, which is after SCAP, as E3 states.
* **EBA founding (1 January 2011):** **not re-verified.** EUR-Lex returned no readable text to the
  fetcher and the EBA pages consulted gave no dates, so this fact stays only in
  `config/error_audit_corrections.yaml` (as audited on 2026-10-01) and is deliberately not in
  `config/reference_facts.yaml` (TD-116).
* **Source's PRD §15 worked example** ("the banks": US large-cap set, two quarters plus 30 days of
  news, four themes) is the project PRD's, not a factual claim about the world, and is implemented
  as an assumption pack with unmeasured priors.

## P23 verification note (2026-10-09)
**No new source error.** What P23 takes from the source was checked before use (CLAUDE.md section 0.4):

* **Expected tools per challenge** (section B2, pp.30-32), read from the PDF text: C1 company_profile,
  financial_data_api, web_search; C2 financial_data_api, earnings_transcript, web_search,
  news_sentiment; C3 sec_filing_search, web_search, news_sentiment, financial_data_api,
  earnings_transcript; C4 financial_data_api, sec_filing_search, earnings_transcript, web_search,
  peer_comparison, calculation_engine; C5 "all tools, especially fact_checker"; C6 "analyzer /
  disambiguator + subset"; C7 vector_db_search (primary), web_search (supplementary); C8 "all tools with
  fallback chains". The planner tests assert exactly these. (Part of E7's contradiction - the source
  expects tools in challenges that its own unlock ladder would not yet have - is handled by ADR-012; the
  planner reads availability from the registry and does not assume the ladder.)
* **AB-3** is defined in the source (A5.2) as "whether the agent's initial plan covers all necessary
  research steps and whether plan revisions are reasonable. Assessed qualitatively." The planner
  therefore supplies rubric data and no score.
* **Internal inconsistency found in our own code (not the source):** planning-time recall aged a record's
  confidence by the document's date while runtime substitution (ADR-067) uses the age of the reading, so
  a plan would have refused memory the executor would have used. Fixed by `MemoryHit.held_confidence`
  (ADR-078).

## P24 verification note (executor)
* **A7.1 system-prompt constraints** were adapted, not copied: the source's flat "20 tool calls" cap is
  superseded by the run's logical-call budget (ADR-007), so the prompt states the remaining budget of the
  run. The other constraints (no fabrication, cite, cross-check numerics, report conflicts, no
  recommendations or predictions) are kept in substance. No formula, API spec, date or financial claim was
  taken from the source text into code.
* **Internal point worth recording (our own design, not the source):** a blocked duplicate is not a tool
  call, so it is traced as a `guard` span (ADR-081); otherwise AB-1 tool-call counts would be inflated.

## P25 verification note (graph assembly)
* **LangGraph API checked against the installed package** (`langgraph` 1.2.12, `langgraph-checkpoint-sqlite`
  3.1.1), not the source sample: `StateGraph` over a `TypedDict` with `Annotated` reducers, `interrupt` /
  `Command(resume=...)`, `AsyncSqliteSaver`, conditional edges naming every target. The source's sample graph
  (`planner -> executor -> synthesizer -> verifier -> reporter`) was used only as the skeleton, as Blueprint §2
  directs. Checked behaviours: reducers run on resume, an interrupt closes cleanly and resumes with the answer,
  Pydantic models, tuples and frozensets round-trip through the checkpoint (tuples come back as lists, which the
  reducers accept), and an unregistered type in a checkpoint is warned about by default.
* **Defects found in earlier prompts by wiring them together (fixed, regression-tested):** `Planner.replan` left a
  step whose only remaining tools were unregistered (invalid plan) and removed a failed step a finished step
  depended on (invalid plan); the validator checked tool availability on steps that had already run. None changes a
  claim in the source document; all are our own code (ADR-087).
* **Internal naming trap, recorded:** the central redaction filter masks any log or span attribute whose name
  contains `key` or `token`; the graph's first log field (`keys`) and span attribute (`tokens_spent`) were
  redacted to `***REDACTED***`. Renamed (`changed`, `model_usage`), and a test pins the delta log's content.

## P27 verification note (evidence normalization)

P27 implements PRD §32-§36 and relied on three things in the source text; each was checked rather than copied (CLAUDE.md §0.4).

* **Fiscal calendars (PRD §36).** The PRD lists the conventions to support (calendar, April-March, October-September, 52/53-week). Checked against real SEC submissions, which is how Apple and NVIDIA actually report: Apple's `fiscalYearEnd` is `0926` and its recorded period ends (27 Jun 2026, 28 Mar 2026, 27 Sep 2025) are all Saturdays; NVIDIA's is `0131` and its ends (25 Jan 2026, 26 Apr 2026) are Sundays; Microsoft ends 30 June; Take-Two (the April-March filer, recorded by `scripts/record_normalization_fixtures.py`) ends 31 March. A period end that is not a month end is therefore classed `fiscal_52_53_week`, and the engine refuses to treat Apple's FY2026Q3 as the calendar quarter it nearly coincides with. No error in the source.
* **Unit confusion (source A4.2).** Confirmed as a real hazard in real text: NVIDIA's recorded fiscal Q2 2026 release states "($ in millions, except per share data)" in table headers and "$46.7 billion" in prose, and a first version of the prose extractor attributed a segment's revenue to the company. The rules in ADR-094 are the result; no change to the source's claim.
* **Source-tier ordering (E2).** Unchanged and still guarded: the new tier loader refuses a weight that increases with the tier number, so a later edit cannot reintroduce the inversion (`tests/unit/test_normalize_registry.py`).

**Findings in our own code, recorded because they are the kind a reviewer should know about** (all found by running real tool output through the first version, none in the source): segment revenue read as company revenue; a `$180 million` release paired with a per-share metric; every amount in a list attributed to one quarter; "unfavorable impact of 1.1%" read as a gross margin; a snippet with trailing whitespace whose span no longer matched it (the model layer strips strings); and `on` read by YAML as the boolean true inside a word list. Each has a regression test. Cross-tool disagreement found: the transcript tool and `financial_data_api` name Apple's quarter with different conventions (ADR-093).

## P28 verification note (conflict detection)

P28 implements PRD §35-§37 and relied on three claims in the source text; each was checked rather than copied (CLAUDE.md §0.4).

* **The 1% and 5% thresholds.** PRD §35 and ledger A-27 (source A4.3: "flag any claim where sources disagree by more than 5%") are consistent with each other and with the implementation already in `tools/fin_reconcile.py` (ADR-035); they are *not* one threshold. The prompt's "default 1%; cross-source flag threshold per audited value" is read as: 1% decides a conflict, 5% flags it, measured against the audited value. A test holds the engine's configuration equal to T04's constants so the two cannot drift. No error in the source.
* **Blueprint §8 example (a)** (FMP 60.9B vs 10-K 61.0B "within 1% -> agree") is arithmetically right (0.16%); it is used as labelled case L01. Example (c) (news "18.5%" vs 10-K "5.3%") reuses the figure ledger C-10 marked IMPRECISE (no fiscal year); it is used only to check that a three-fold gap between a news item and a filing is a flagged conflict, not as a financial claim.
* **Real data agrees with an earlier prediction.** TD-039 (P08) recorded the FMP/Yahoo differences in depreciation and amortisation, EBITDA and NVIDIA FY2023 operating income (4.224B vs 5.577B) by hand; the P28 engine finds exactly those, plus Microsoft FY2024 D&A and NVIDIA FY2023 operating expenses, from the recorded responses.

**Finding in our own code:** the pattern reading a figure's printed precision ignored a `%` suffix (`\b` after a non-word character never matches), so `18.5%` was given the precision of a whole number. Found by a unit test on the first run; it did not change any labelled result because the affected cases do not depend on it, which is the reason the unit test exists.

## P29 verification note (conflict resolution)

P29 implements PRD §38-§39 and Blueprint §8 steps 1-6; each claim it relied on was checked, not copied (CLAUDE.md §0.4). No new error in the source text was found.

* **"Newest filing wins" (step 3).** Checked against the recorded Palantir XBRL facts: the same period carried 355,624,000 (filed 2026-02-17) and 409,552,000 (filed 2026-08-04), and the later value is the restated one. It holds only when the filings disagree: XBRL repeats an unchanged fact in every later filing with a new `filed` date, so a differing filing date alone is not a restatement (detection requires a changed value, P28).
* **Step order.** The spec checks the as-of date (step 2) before the tier tie-break "newer as_of" (step 4). Taken literally, an as-of difference would always be separated first and the tie-break unreachable; they are reconciled by using the source as-of for separation and the record's own `as_of` for the tie-break (ADR-100).
* **"At least 3 independent sources" (PRD §39) versus 2.** The same text says two agreeing sources make a figure HIGH; ARA-1 follows ERROR_LOG R5 (a minimum of two independent origins, three sought) and says how many were found.
* **Blueprint example (c)** (news 18.5% against 10-K 5.3%) is illustrative; its numbers appear only in `tests/fixtures/conflicts/worked_examples.yaml`.

## P30 verification note (multi-source synthesis)

P30 implements PRD §33, §40-§41 and Blueprint §8 steps 7-9; the claims it relied on were checked, not copied (CLAUDE.md §0.4). No new error in the source text was found.

* **PRD §41 "thread = ... ordered evidence from at least two source types".** Taken literally, a thread over one provider (NVIDIA statements from FMP and Yahoo, with no XBRL record) cannot exist; it is built and labelled single-source instead, as Blueprint §8 says, so the reader can see the limit rather than lose the thread.
* **AD-2 "thread/evidence link count >= 5 per report"** counts cross-source instances; a thread of two mirrors of one origin is one source type, so mirrors cannot inflate it.
* **PRD §40 "divergence beyond threshold".** The threshold is a neutral band on each side. Checked on the recorded data: Tesla's seven scored articles have a mean of -0.17, which is neutral under the 0.25 band, so no divergence is claimed for Tesla; the band was not moved to produce one (ADR-105).
* **Finding in our own code:** a citation-bearing sentence was first split at full stops, which cut a quoted passage at "U.S."; the traceability unit is now the run of text ending in its citation handles.

## P31 verification note (fact verification)

P31 implements PRD §43, §45, §55 and Blueprint §10; the claims it relied on were checked against the code and the recorded data, not copied (CLAUDE.md §0.4). No new error in the source text was found.

* **"Max 2 correction loops; remaining failures are removed" (Blueprint §10)** is implemented as the router's bound (`max_corrections`, config/graph.yaml) handed to the pipeline, so the two cannot disagree; the test drives a repair that never settles and shows exactly two correction rounds and a removal on the third pass (ADR-106).
* **"Unmapped = suspect" and "no numeric claim without evidence or calc id"** are enforced twice: `Claim` refuses a number with no id at construction (P04), and the verifier removes a sentence whose *text* carries a figure that no cited record states, which the model cannot see.
* **Single-source numeric (ERROR_LOG R5):** the source's "at least one independent source" (A4.3) and "at least 2" (A7.1) disagree; ARA-1 keeps the stricter, counted in origins, not records (ADR-108).
* **Finding in our own code, found by the real-data run:** the scale-slip repair first wrote "$61,858.0 million" for "$61.9 million" (it kept the wrong scale word and re-expressed the digits). Planting the mutation on 30 real claims found it (1/30 repaired); the repair now keeps the digits when they already equal the evidence at another scale and changes only the scale word (30/30).
* **Finding in our own tests:** the disclaimer exemption in the policy check was not exercised: the control sentence matched no recommendation pattern, so removing the exemption changed nothing. The mutation check found it; the control now names a pattern the exemption must stop.

## P32 verification note (error handling framework)

P32 implements PRD §46 and Blueprint §9; the Blueprint table was read row by row and a test parses it, so a row cannot be dropped or renamed unnoticed. No new error in the source text was found.

* **The prompt's eight classes versus the PRD's five.** The prompt lists transient, quota, permanent-auth, malformed, stale, missing, contradictory and reasoning; PRD §46 and `ErrorClass` have five (transient, quota, permanent, quality, reasoning). The eight are recovery distinctions, not retry distinctions, so they are a finer `ErrorKind` (one per Blueprint row) and `ErrorClass` is unchanged (ADR-112).
* **Blueprint §9 "Rate limit 429: transient/quota".** One row, two kinds: a 429 is `rate_limited` (wait, retry) and a spent allowance is `quota_exhausted` (skip, no retry); the row's own text says so ("quota exhausted -> skip"), and collapsing them would make the governor wait out a window that will not move.
* **Blueprint §9 "Malformed response: permanent-ish; one re-fetch".** Classed permanent (the PRD §47 retry policy never retries it) with a separate `refetches: 1`; a re-fetch is a new request after an unusable response, not a retry of the same one.
* **Findings in our own code, found by making the executor ask the table:**
  * the executor recorded a builtin `TimeoutError` with outcome `timeout` but class `permanent`, which could never be retried (P05 noted and worked around it by wrapping); the table now classes it transient;
  * a `CalcError` (the data cannot be used) was recorded as a `server_error` attempt; it is now `data_quality`, which is what the AB metrics assumed;
  * the breaker hook was told of **every** failure, so an auth or malformed-response failure, which says nothing about whether the provider is up, would have counted toward opening the circuit once P35 made it real; only timeout, outage and unknown count now;
  * only a failed *step* produced an `ErrorRecord`; a tool call that failed and was answered by another tool never reached AB-2. Every failed call is a record now, and recovery needs a later success and a named method (ADR-113).
* **Finding in our own table:** the loader's overlap check caught status 504 listed under both timeout and the 5xx range on the first run; 504 is a gateway timeout and is a timeout.

## P33 verification note (retry, backoff and jitter)

P33 implements PRD §47-§50 and source A4.3. The numbers were taken from the PRD and checked against the prompt's own test schedule; no new error in the source text was found, but one inconsistency between the source and our configuration was.

* **"Max 5 retries" versus "at most 5 attempts per call".** PRD §48 (source A4.3) says five retries with delays 1 s, 2 s, 4 s, 8 s, 16 s - five waits, hence six attempts - and the prompt's test asserts exactly that schedule. `config/budgets.yaml` capped a *call* at 5 **attempts** and its comment said "ERR-001 allows at most 5 attempts per call", which would have made the fifth retry (the 16 s one) impossible and left the stated schedule untestable end to end. The ceiling is 6 now (ADR-115).
* **"Retry-After honoured when larger" (PRD §48).** Taken literally this does not say what to do with a hint of an hour. A `Retry-After` beyond `max_retry_after_s` (60 s) is treated as "the allowance will not clear inside this run": the call is not retried and the fallback chain takes over, with the reason on the exception; a hint is never silently clamped to a shorter wait, which would only earn another 429.
* **Findings in our own code, found while making retries pass through the pipeline:**
  * the executor consumed the provider's allowance once per logical call; with retries each physical attempt is another request, so it is charged, paced and quota-checked per attempt (a retry that would breach the quota is refused before it reaches the provider and is not charged);
  * the attempt record of a call was hard-wired to "attempt 1, success"; it is now the real trail, including the delay and jitter before each attempt;
  * a `TimeoutError` raised inside a tool's retry loop has to be classified as transient *before* the retry decision, which the P32 table now does (it was the P05 finding restated for the loop).
* **Finding from the mutation check:** one decision, `if not verdict.retryable`, is redundant with the next check (a non-transient kind has `retries: 0`, which the error-policy loader enforces), so removing it changes nothing; it is kept as a defensive second check and recorded here as an equivalent mutant rather than covered by a contrived test.

## P34 verification note (fallback chains)

P34 implements PRD §52, Blueprint §6 (the "Fallback chain" column) and §9 (the fallback and confidence columns). No new error in the source text was found; four points where the specification is silent, ambiguous or in tension were settled and recorded.

* **"At least two fallbacks per tool" (ERR-002) versus the Blueprint's own table.** T12 `calculation_engine` is "none needed (pure)" in Blueprint §6 itself, and T10's two fallbacks are internal renderings, not alternative sources. The rule is therefore read as "where a source can fail": 11 tools have at least two chain steps that exist, and the pure local tool is declared `pure_local` with a stated reason (`config/fallbacks.yaml`, tested). Blueprint links that name another tool or an unbuilt endpoint (EDGAR full text, web on sec.gov, Brave/SerpAPI, GDELT tone, Yahoo `info`) are listed as `unimplemented` with their debt entry rather than counted as fallbacks that exist (TD-034, TD-044, TD-056, TD-061, TD-185).
* **"Chain executes on ... BudgetExceeded".** Two different things carry that name: a *provider* quota that is spent (another provider can answer) and the *run* budget that is spent (every later call is refused identically). The first is one more failed step and the walk goes on; the second stops the walk and the original failure stands (ADR-117).
* **Two penalty tables.** Blueprint §9 gives a penalty per *failure* (-0.05 timeout, -0.10 outage, -0.15 malformed) and `config/fallbacks.yaml` gave one per *chain step*. Adding them charges one substitution twice; using only one ignores half the information. A served fallback costs the larger of the two, once (ADR-117, TD-178 reconciled; the values remain unmeasured, TD-188).
* **"Memory" as a chain link.** Blueprint §6 ends most chains with memory, but ARA-1 consults memory *before* a call (PRD §20), so a second lookup after a failure is not made. The link is kept in the chain so it is whole, and the gap is registered (TD-186).
* **Findings in our own code, found while making fallbacks visible to AB-2:**
  * a call that failed and then succeeded (a retry that worked, since P33; a fallback, now) left no error record at all, because the step executor recorded only failed *results*; `ErrorHandler.recovered_in_call` now records those failures as recovered by the method that produced the data (`retry:` or `fallback:`), so metric AB-2 can count them;
  * the evidence normalizer reads a call by its tool name and expects that tool's output shape, so a result produced by a *different* tool could not simply be returned under the primary's name; this is why only same-tool variants are executed (TD-185);
  * the `served_by` check in `graph/gap_confidence.py` treated any value other than the tool's own name as weak evidence, which would have flagged every cheap same-tool variant; a variant is `<tool>:<step>` and is weak only when `material` or at or above the penalty floor.
* **Finding from the mutation check:** 22 mutations of the walker's decisions; 4 survivors on the first round (skipping an identical variant, remembering tried values across steps, which end of a long trail is kept, and a mis-specified trail test), each closed by a test; 0 remaining.

## P35 verification note (circuit breaker)

P35 implements PRD §53, Blueprint §9 and source A4.3. No new error in the source text was found; these readings were settled and recorded.

* **"More than 50 % failures in the last 10 calls".** With fewer than ten calls it is undefined, and with three calls "2 of 3" would trip on noise. The ratio is judged once the window holds ten calls and strictly more than half failed (exactly five of ten does not open it); the consecutive rule covers early failures (ADR-119, TD-189).
* **What counts as a failure.** Not every error: `config/error_policy.yaml` marks the kinds (outage, timeout, unknown), so a 429, an auth error or a missing ticker does not take a tool offline.
* **Unit of count.** Per logical call after retries, not per attempt (TD-183): otherwise one flaky call with five retries would open the circuit alone.
* **"Cross-tool cascade protection"** has no number in the source. Three different non-closed tools is ours (TD-189).
* **Findings in our own code:** the first persistence design saved the state on transitions only, so a restart between the OPEN to HALF_OPEN transition and the probe grant would have granted a second probe; the probe grant is now persisted (found by the restart test). The planner's `circuit_state` map had been read since P23 but nothing ever wrote it; it is now published after every step. A variant of an open tool shares its circuit, so the chain walker no longer tries it (TD-187).
* **Mutation check:** 17 mutations of the breaker's decisions (thresholds, boundaries, probe, history, cascade, publishing, the walker rule); 4 survivors on the first round (the ratio boundary was untestable because a success never evaluates it, history not cleared on close, half-open not counted in a cascade, the walker rule), each closed; 0 remaining.

## P36 verification note (graceful degradation)

P36 implements PRD §54 and source A4.3 items 1-4. No new error in the source text was found; these readings were settled.

* **"Use best available info" versus "never fabricate".** Read as: keep and label what was gathered (a partial section keeps its content, flagged), write nothing for a section with none. A summary of nothing is a fabrication, so with no evidence at all the executive summary is itself a gap (ADR-120).
* **"Refuses to generate claims for gap sections (prompt + verifier enforcement)".** The drafter does not exist until P37, so the prompt half is the rule text the drafter must carry (`drafter_rule`) and the verifier half is a check that removes any claim assigned to a gap section; the one thing allowed in a gap section is an UNCERTAINTY statement.
* **Findings in our own code, found by the seeded all-tools-down run:**
  * after two replans the plan no longer listed the steps that had made the failed calls, so "which tools were tried for this section" read as "none planned"; calls are now attributed through the producer table when their step is gone (TD-193);
  * the report's Executive Summary said "no reason was recorded" for a run whose every source had failed; the protocol now gives it its own note;
  * the planner's `Not completed` text for composed sections says "no reason recorded" (Scope & Assumptions, Methodology) because the drafter that writes them from the run's assumptions is P37 (TD-192).
* **Finding from the mutation check:** 20 mutations of the classification, attribution, caveat, cap and enforcement; 5 survivors on the first round (call attribution after a replan, two classification guards, and the verifier node not passing the gap sections), each closed; one more was an equivalent mutant (the claim model already refuses an UNCERTAINTY claim with a figure), so the redundant check was removed instead.


## P37 verification note (full report pipeline)

P37 implements PRD §44-45, §54 and the report flow of Blueprint §2 and §10. No new error in the source text was found; these readings were settled.

* **"Every report statement is tagged".** The Scope & Assumptions and Research Methodology sections state facts about the run, which no evidence supports, so a FACT tag would be false and an UNCERTAINTY tag would mislabel them. They are written from recorded state as verbatim run records, like Data Limitations and Sources, which are also untagged and also not claims about the company (ADR-122).
* **"Scenario/outlook sections with explicit assumptions labelled INTERPRETATION".** The calculation engine has no projection and the run holds no consensus, so a scenario with a forward value would need arithmetic outside the engine (the LLM never does arithmetic, PRD §42). Each scenario therefore sets the latest reported growth rate beside the earlier one and states three assumptions; no future figure is given (TD-200).
* **"Citations, bibliography".** A record with neither a URL nor an accession number (a memory record, a local calculation) cannot be a citation, so the drafter never cites one; the bibliography is exactly the evidence the blocks cite.
* **Findings in our own code, found by running the real verifier on the real draft of the Challenge 1 replay:**
  * the P30 trend-inflection insight stated "a change of 15.8 points between consecutive years", a difference computed in code that no calculation record holds; the verifier removed both insights (`ungrounded_number`). The sentence no longer states a figure (ADR-121, TD-199);
  * the checkpoint's allow-list did not include the `verification` package, so a state read back from the checkpoint returned the verification appendix (and the repair records) as plain dicts and the run summary failed; the package is now allowed (`graph/checkpoint.py`);
  * the verification section of a report counted only claims present in the report, so claims the verifier removed vanished from it while Data Limitations said they had been removed; removed claims are now counted and listed;
  * the bibliography listed one row per evidence record, thirty rows for one API response; records sharing a document and description now share a row;
  * for a short format (brief, alert) the planner researches only that template's sections (TD-197): the Challenge 1 replay holds no news, so the brief is a disclosed-gap report. Not changed here: it is the planner's documented policy (P23).
* **Finding from the mutation check:** 5 mutations of the new decisions (every written figure mis-scaled by ten, the reporter shipping an unverified draft, the drafter ignoring the gap sections, the ledger accepting an id the run does not hold, a constant confidence in place of the recorded one); 2 survivors on the first round (the ledger's id guard and its confidence rule), each closed by `tests/unit/test_draft_book.py`; 0 remaining. The mis-scaled figure is caught first by the real-verifier test.

## P38 verification note (evaluation framework)

P38 implements PRD §61-§65 and source A5.2, B1.2, B3.1, B3.2. The source pages were read from the project document itself. No new error was found; these readings were settled.

* **E1 re-checked (recheck_in P38).** AB-4's specification states `memory_hits / total_external_api_calls`, records the product expression as rejected, and the loader refuses a specification that adopts it; the formula is compared with `config/error_audit_corrections.yaml` in a test, and the 1-hit-in-100-calls counterexample is asserted.
* **B3.1 "five dimensions" (R2).** The matrix has four scoring dimensions plus a Total column; the four are used. All matrix arithmetic was re-added by the loader: rows 50, 70, 75, 100, 100, 85, 110, 110; columns 205, 165, 190, 140; grand total 700.
* **FA-1 ">98%" and AB-5 "<5 minutes" are strict;** the other targets are "at least". The comparators are encoded and tested at the boundary.
* **Targets the source does not give.** CS-1, CS-3 and AB-3 are rubric scores with no threshold; CS-4's target is "template and length" with no number. They carry no threshold and `met_target` stays `None`.
* **AD-4 against the no-prediction rule.** The source asks for at least two forward-looking sections; ARA-1 never predicts a price (CLAUDE.md §0.7), so its scenarios compare reported rates (TD-200). Recorded in the specification's limitations; a judge may not accept it.
* **Not in the source (ours, TD-201):** how metrics feed the matrix and the board, how a value becomes credit, and how the three qualitative badge sentences are made measurable.
* **Finding from the mutation check:** 4 mutations (a missing metric counted as zero, a non-strict resilience comparison, the range check skipped, the product form of AB-4 accepted); all caught, 0 survivors.

## P39 verification note (automated metrics)

P39 implements PRD §62-§64 and source A5.2. No new error in the source text was found; these readings were settled.

* **E1 re-checked.** AB-4 is `memory_hits / total_external_api_calls`: the engine divides, a test asserts that more hits raise the value and that 1 hit in 100 calls is 0.01, and the specification guard (P38) still refuses the product.
* **"External API calls".** The source does not say which calls are external. A call to a local tool (calculation, report generation, the local stores) or served from the cache makes no external request and is not counted (`metric_config.yaml`); a failed external call is still an external call.
* **"A useful call is one whose results are cited".** Evidence is not linked to the call that produced it, so usefulness is judged per tool: a call is useful when its tool produced evidence the final report cites and the call did not fail (TD-205).
* **FA-5 "claims that cannot be traced".** A stated gap (UNCERTAINTY with no source) makes no claim about the world and is not counted; a statement citing an id the run does not hold, or a dangling marker, is.
* **Findings in our own code, from running the engines on the Challenge 1 replay:** FA-1 first marked the headquarters sentence wrong because its postal code (98052) was read as a figure with no record behind it; a figure quoted from the cited text now counts as stated. A state not shaped as an engine reads (an empty record) raised `KeyError` in the runner; the run view skips records with no id and the runner reports an unreadable state as a gap in that metric.
* **Finding from the mutation check:** 9 mutations of the engines (the AB-4 product, failed calls counted useful, untooled errors counted, unknown ids tolerated, tables skipped, disclosed gaps counted missing, a huge contradiction tolerance, uncited calculations counted, the figure comparison loosened); 1 survivor on the first round (FA-5's unknown-id rule, masked by a second rule), closed by a test; 0 remaining.

* **P43 finding in our own code:** the fiscal quarter label was derived from the newest quarter's end month, which mislabels any company whose latest quarter is not its fiscal Q4 (Apple's June quarter became FY2026Q4). The fiscal year end now comes from SEC submissions (`tools/fin_xbrl.py`), with a disclosure when it is unavailable.

* **P44 finding in our own code:** `financial_data_api` treated `metrics: []` as a filter that selects nothing, so a model-written call returned zero datapoints and a partial status. An empty list now means every metric (`tools/financial_api.py`, a component test). CO-4 and BM-4 also compared the 10-K with the report's risk statements only, ignoring the risk register's table rows; both now read the table rows too.
