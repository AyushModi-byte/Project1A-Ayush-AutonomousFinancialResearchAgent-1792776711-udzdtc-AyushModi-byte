# Tool T08 — `company_profile`

A US-listed company's identity, market facts and officers, **cross-verified between SEC and FMP**,
with an origin (source, as-of date, URL or accession) on every value. Implemented in P12. Spec
fields follow Blueprint §6; requirements PRD §19 (T08), FR-009 (entity guard, new-IPO and private
company paths), PRD §34 (source tiers: SEC 1, FMP 2).

| Field | Value |
|---|---|
| **Purpose** | Who the company is, what it does, how big it is, who runs it — each fact with the source and date to cite. |
| **Use when** | A report opens on a company, or needs its identity checked before anything is said about it. Feeds T09 `peer_comparison` (SIC, industry, market cap). |
| **Do not use for** | Financial statements (T04), filings text (T01), news (T02/T05). |
| **Modules** | `tools/company_profile.py` (tool), `profile_models.py`, `profile_sec.py` (10-K, proxy, XBRL share count), `profile_fmp.py`, `profile_officers.py` (two officer layouts), `profile_conflicts.py` (detection), `profile_assemble.py` (identity, entity guard, listing status), `profile_market.py`, `profile_execs.py`, `profile_report.py` |
| **Timeout** | 45 s (the 10-K is downloaded and parsed; the Blueprint's 20 s was for FMP alone). |
| **Cache** | `company_profile`, 7 d, keyed on the ticker. Staleness differs by field, so each value carries its own `as_of` rather than the entry's life being shortened. |
| **Quota** | Executor-level provider **unset** (ADR-033, ADR-048): FMP's four requests are counted by the adapter's own guard (250/day), SEC is paced by its client. |
| **Fallback** | Manifest: `sec_filing_search`, `financial_data_api`, `web_search`. In-tool: FMP unusable → SEC-only (below). |

## Input (`CompanyProfileArgs`)

`ticker` — letters, digits, `.` and `-`, upper-cased (`brk.b` → `BRK.B`).

## Sources and what each is trusted for

| Source | Gives | Notes |
|---|---|---|
| **SEC submissions** (tier 1) | legal name, CIK, exchange, SIC + description, fiscal year end, business address, state of incorporation, filing history | Current as of retrieval. Basis of listing status. |
| **Latest 10-K** (tier 1) | the opening of Item 1, verbatim, with a character span; the executive-officer table if the 10-K has one | `as_of` = the table's own "as of <date>", else the filing date (and the note says so). |
| **Latest DEF 14A** (tier 1) | officers | Read **only if** the 10-K gave none (Apple's 10-K defers to its proxy). |
| **SEC XBRL** (tier 1) | `dei:EntityCommonStockSharesOutstanding`, the cover-page share count | Skipped when several share classes report the same date (ambiguous; summing would be a guess). |
| **FMP** (tier 2) | market cap (dated), shares outstanding + the filing it cites, sector, industry, employees, IPO date, key executives, its own description | Four requests: `profile`, `market-capitalization`, `shares-float`, `key-executives`. Only `profile` is required. |
| **8-K Item 5.02 filings** | not parsed — *linked* in `leadership_filings` (last 12 months, ≤ 5) | They may explain an executive conflict. |

**Precedence.** Identity (name, CIK, exchange, fiscal year end, address, SIC) is SEC's; market facts
(market cap, sector, industry, employees) are FMP's, which SEC does not carry. Where both state
one fact and differ, the SEC value is the field and the difference is a conflict.

## Output (`CompanyProfileData`)

`ticker`, `retrieved_at`, then — each a `Sourced` value (`value` + `origin{source, as_of, url |
accession, retrieved_at, char_span?, note?}`): `name`, `cik`, `exchange`, `sector`, `industry`,
`sic{code, description}`, `description`, `description_alt`, `fiscal_year_end{mmdd, month, day,
label}`, `headquarters{street, city, state, postal_code, country}`, `employees`. Also:

* **`market_cap`** — `value`, `currency`, `origin` (dated by FMP's dated endpoint), `price`,
  `share_count` (FMP's, with the SEC filing FMP cites) and `share_count_sec` (the XBRL cover-page
  count), `notes`.
* **`executives`** — **one record per person per source**, each `{name, title, age?, origin}`. The
  same person from two sources is two records, so both are returned with provenance.
* **`executive_sources`** — what each source yielded: `ok | unavailable | none_listed | unparsed`,
  count, as-of, detail. A short list is explained, not mysterious.
* **`leadership_filings`**, **`listing`**, **`conflicts`**, `sources_used`, `disclosures`.

Every `origin.as_of` is a date: FMP values it does not date (sector, the officer list) are dated by
retrieval, and the origin's note says "FMP states no date for this; dated by retrieval".

`description` is the 10-K's own words (opening of Item 1, ~900–1,500 characters, cut at a sentence
end). `description_alt` is FMP's, which is a provider-written summary; when there is no 10-K,
FMP's text becomes `description` with an origin note saying so.

## Conflicts

Nothing is averaged, nothing is dropped, and a conflict holds *each* source's value with its own
origin. Presentation differences are normalised first, so "MICROSOFT CORP" = "Microsoft
Corporation", "Chairman & Chief Executive Officer" = "Chairman and Chief Executive Officer",
"Timothy D. Cook" = "Tim Cook" = "Kate/Katherine Adams", "Bob" = "Robert".

| Kind | Raised when | Severity |
|---|---|---|
| `entity_mismatch` | FMP's CIK ≠ SEC's for the ticker, or (FMP gave no CIK) the legal names differ. **None of FMP's data is then used.** | high |
| `executive_role` | two sources both name a holder of CEO / CFO / COO / President / Chair and the holders differ. A source that lists no holder says nothing. A *unit* CEO ("Chief Executive Officer, Microsoft Commercial Business") holds no company role. | CEO, CFO high; others medium |
| `executive_membership` | an officer in the company's own filing is absent from FMP's list (FMP's extra people are not flagged: it lists more than officers) | low |
| `name`, `exchange`, `headquarters` | the sources differ beyond case/punctuation/suffix, venue family, or city/state | low / medium / low |
| `share_count` | FMP's and SEC's cover-page counts differ by more than 3% of SEC's | medium |
| `market_cap_shares` | market cap ÷ price implies a share count > 5% from the filed one | medium |

An `executive_role` explanation names how many 8-Ks reporting an officer change were filed after the
earlier source's date, because the later source may simply be right.

**A real one, 2026-10-06.** Apple's proxy (filed 2026-01-08) names **Tim Cook** as CEO; FMP names
**John Ternus** (and Cook as Executive Chairman). The result returns both records, a high-severity
`executive:CEO` conflict with each side's `as_of`, and the 8-K Item 5.02 filing of 2026-04-20 that
postdates the proxy. ARA-1 does not say which is right.

## Entity guard, new IPOs and private companies

1. The ticker must be in **SEC's registry**. Otherwise `EntityNotFoundError` ("a private company, a
   mistyped ticker, a filer outside SEC's registry, or a listing too new to be in SEC's ticker file.
   Nothing is guessed."), and FMP is never asked.
2. FMP is used only if it describes the same company (CIK, else legal name) — see `entity_mismatch`.
3. **`listing`** — `recent_ipo` when the first SEC filing is under 365 days old, or there is no
   annual report (10-K, 10-K405, 20-F, 40-F) and a 424B4 or 8-A12B exists; else `established`. It
   reports `first_sec_filing_date`, `registration_filing_date`, FMP's `ipo_date`, whether an annual
   report exists, `months_since_first_filing` and reasons. **The first SEC filing can be a
   confidential draft registration (DRS)** made months before listing, so the registration date is
   given beside it.

Verified on a real IPO: **ACCV (Accelevation Holdings), priced 2026-10-01** — first filing a DRS on
2026-06-30 (97 days), no 10-K, 8-A12B on 2026-09-30, an 8-K with Item 5.02 on the listing day. FMP
answered its profile and HTTP 402 on market-cap, shares and key-executives; the profile is
`partial`, says so field by field, and offers no executives.

## Status and errors

| Outcome | Result |
|---|---|
| All sources present | `ok`. |
| FMP unavailable (quota, plan, unknown, another company) | `partial`, SEC-only, `confidence_penalty 0.20`, disclosure. |
| No description anywhere, or no officers from any source | `partial` (penalty 0 if FMP was usable). |
| A SEC source fails (10-K, proxy, XBRL) | its status is in `executive_sources`/`disclosures`; the proxy is tried if the 10-K gave no officers. |
| Ticker not in SEC's registry | **`EntityNotFoundError`**. |
| SEC identity lookup fails outright | SEC's typed error (`ToolAuthError`, `ToolRateLimitError` …). |

## Officer parsing — two layouts, and what it refuses

SEC has no structured officer list, so officers come from prose. `tools/profile_officers.py` reads
(a) a 10-K `Name | Age | Position` table after an "Executive Officers" heading, and (b) Apple-style
proxy biographies where name and title are run together and the biography's own surname marks the
split. A layout neither recognises yields `unparsed` — the intended failure, since a list built
from a half-understood layout would be a fabricated one (TD-062). The tests use invented text in
those layouts; the real filings are parsed from the recordings.

## Verified behaviour (recorded 2026-10-06)

| Ticker | Shows |
|---|---|
| MSFT | 10-K table (6 officers, as of 2026-07-29) + FMP; one `executive_membership` flag; share counts 7,425,550,000 (FMP) vs 7,425,545,491 (SEC, 2026-07-23): agree. |
| AAPL | 10-K defers to the proxy; proxy (5 officers, 2026-01-08) read; the CEO conflict above. |
| NVDA | clean: officers and share count agree (24.221 B vs 24.1 B). |
| ACCV | recent IPO; partial; gaps named. |
| unknown ticker | `EntityNotFoundError`; no FMP request. |

## Known limits

Blueprint fallback steps 2–3 are not implemented (TD-061); two officer layouts only (TD-062); FMP's
officer list is undated and its free plan thin for new listings (TD-063); heuristics and tolerances
are policy defaults (TD-064); first-filing date vs listing date, and SEC's ticker-file lag (TD-065);
a 3–9 MB filing is parsed per profile (TD-066).
