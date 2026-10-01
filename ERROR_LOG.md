# ERROR_LOG.md — Deliberate Errors in the Project Document

Status: **scaffold only** — populated by Prompt 03 (Error Audit) after independent verification against authoritative external sources. Nothing here is pre-filled.

Required fields per entry: Error ID · Location (page/section) · Original claim · Verification method · Why it is incorrect · Correct version · Evidence (URL + retrieval date) · Implementation impact · Resolution status.

| Error ID | Location | Original claim | Verification method | Why incorrect | Correct version | Evidence | Implementation impact | Resolution status |
|---|---|---|---|---|---|---|---|---|
| E1 | | | | | | | | PENDING |
| E2 | | | | | | | | PENDING |
| E3 | | | | | | | | PENDING |
| E4 | | | | | | | | PENDING |
| E5 | | | | | | | | PENDING |
| E6 | | | | | | | | PENDING |
| E7 | | | | | | | | PENDING |

## Residual candidates (unconfirmed)
(none yet)

## P02 verification notes (API claims, NOT yet counted as seeded errors)

P02 verified every free-tier fact the implementation depends on and wrote the evidence up in
`docs/API_VIABILITY.md`. These findings are recorded here so P03's claims ledger starts from them,
but none is counted as one of the seven deliberate errors: `PRD.md` §79 marks that entire table as
"ALL free-tier facts must be re-verified at implementation time - source figures may be stale", so a
stale figure there is disclosed drift rather than a planted error. P03 decides whether the
*original project document* (not the PRD's re-verification caveat) states any of them as fact.

| Claim checked | Verdict | Finding | Evidence |
|---|---|---|---|
| SEC EDGAR 10 requests/second, descriptive User-Agent mandatory | **CONFIRMED CORRECT** | sec.gov states exactly 10 req/s across all machines sharing an IP, and publishes the User-Agent format | API_VIABILITY.md §2, retrieved 2026-10-01 |
| Alpha Vantage "very low free quota" | **CONFIRMED CORRECT** | 25 requests/day | API_VIABILITY.md §7 |
| NewsAPI dev tier has delay / article-age / licensing restrictions | **CONFIRMED CORRECT** | 24 h delay, 1-month window, 100 req/day, development and testing only | API_VIABILITY.md §9 |
| FMP free tier includes transcripts | **FALSE** | `/stable/earning-call-transcript` returns HTTP 402 "Restricted Endpoint" | API_VIABILITY.md §5, live probe 2026-10-01 |
| FMP free tier includes consensus estimates | **TRUE** | `/stable/analyst-estimates` returns 200 with `epsAvg`, `numAnalystsEps` and more; resolves OQ2 | API_VIABILITY.md §5, live probe |
| Groq free tier offers Llama-class chat models | **STALE** | The free plan now lists gpt-oss-120b/20b/safeguard-20b and qwen3.8-27b; the only Llama models are prompt-guard classifiers | API_VIABILITY.md §4 |
| GDELT is a usable free news alternative | **NOT REPRODUCIBLE HERE** | HTTP 429 on every attempt from this host, including the first | API_VIABILITY.md §8, TD-011 |
| Gemini free tier has documented per-model RPM/TPM/RPD | **NO LONGER PUBLISHED** | Google's rate-limits page defers to AI Studio; only batch-token quotas remain public | API_VIABILITY.md §3, TD-012 |
