# Query disambiguation and edge-case policy (P22)

PRD §15 · FR-003 disambiguation · FR-009 private / IPO / thin-history handling · FR-010 rate of change.
Code: `agent/disambiguation.py` (decision), `agent/disambig_assumptions.py` (assumptions, question,
rendering), `agent/edge_policy.py` (handlers), `agent/historical_context.py` (verified-facts hook),
`agent/disambig_doc.py` (document generator). Policy: `config/disambiguation.yaml`,
`config/disambiguation_defaults.yaml`, `config/reference_facts.yaml`.

P21 says how unclear a request is. P22 decides **what to do about it**: ask once, or proceed on
stated assumptions; and it makes the limits of special cases (a private company, a new IPO, a fast
story, incomplete data) explicit before any research starts.

## 1. The decision

```
 AnalysisResult ──► pack match ──► readings (label, prior, entities, tools) ──► divergence
                                                                                   │
   ambiguity >= 0.75 ?  ──no──────────────────────────────────────────────────────►│
   no reading >= 0.50 (dominance) ? ──no── assume it, disclose the rest ───────────►│  ASSUME
   readings diverge (tools OR entities) ? ──no─────────────────────────────────────►│
   interactive AND no question yet ? ──no── assume the likeliest, note would_have_asked
                                       │ yes
                                       ▼
                                      ASK (once)  ──answer──►  ASSUME the chosen reading
```

PRD §15: ask iff ambiguity >= 0.75 **and** the readings diverge. This implementation adds one
guard (**ADR-073**): if a single reading has probability >= 0.50, it is a sensible default, so it is
assumed and the alternatives are disclosed. Without it, PRD §15's own worked example ("What's
happening with the banks?"), whose four readings do diverge, would produce a question instead of
the default set the PRD describes.

* **Divergence** is measured between the readings with probability >= 0.10 as `1 - Jaccard`
  overlap of their tool sets and of their entity sets. They diverge when the tool distance is
  >= 0.34 or the entity distance is >= 0.5 (all thresholds inclusive, in `disambiguation.yaml`).
* **At most one question.** A non-interactive run, or one whose question was already asked,
  always assumes (`would_have_asked` records that the rule fired). There is no loop to deadlock
  (Challenge 6). An answer picks an option by number or by label; an answer that picks none runs
  option 1 and says so.
* With **no matching pack** no alternative can be enumerated honestly, so the decision is *assume*,
  the trace says so, and the generic defaults apply. The disambiguator never invents readings.

Results on the shipped packs:

| request | ambiguity | likeliest reading | diverge | decision |
|---|---|---|---|---|
| What's happening with the banks? | 1.00 | US large-cap banks, 0.55 | yes (tools 0.60, entities 1.00) | **assume**, 3 alternatives disclosed |
| Analyze Amazon | 0.55 | Amazon.com as a whole, 0.55 | yes | **assume** (also below 0.75), 3 alternatives disclosed |
| What's happening in the markets? | 0.80 | US equities, 0.40 | yes (tools 0.67, entities 1.00) | **ask** once (non-interactive: assume US equities) |
| Describe Coca-Cola's business model | 0.00 | - | - | unambiguous, nothing assumed |

## 2. Assumptions

Each `Assumption` has the dimension (PRD §15: entity set, geography, time window, metric focus,
audience), what was **chosen**, the **alternatives not chosen**, the reason and a confidence.
`render_scope_and_assumptions(record)` renders them, with the edge-case disclosures, any verified
historical context and the confidence ceiling, as the report's *Scope & Assumptions* body.

* **Banks pack** (PRD §15): the six US large-cap banks (JPMorgan Chase, Bank of America,
  Citigroup, Wells Fargo, Goldman Sachs, Morgan Stanley), the last two completed quarters plus 30
  days of news, focus on earnings, credit quality, regulatory developments and interest rates, US
  only. Alternatives: regional banks, global banks, bank failures / crypto-bank stress.
* **Amazon** (a bare name with several meanings): the consolidated listed company is the stated
  primary reading; AWS, retail and logistics, and Amazon as an employer are listed as alternatives.
  Meta and Alphabet/Google have the same kind of pack.
* **Generic defaults** cover a missing time window, metric focus or geography no pack covered, and
  the audience when no stakeholder was given. A request naming no subject at all gets a clearly
  labelled "broad market overview from web and news sources only".
* Packs hold company **names**, never tickers; the SEC table resolves them at run time, and a name it
  cannot resolve appears in the reading's note ("Not found in the SEC table") instead of vanishing.

## 3. Edge-case policies (`apply_edge_policies`)

Pure functions: they recognise a case from evidence they are *given*, remove tools or lower confidence,
and produce a disclosure. None adds a source, so none can fabricate a filing.

| case | recognised from | effect | disclosure / limit |
|---|---|---|---|
| private company | a named company the SEC table cannot identify | `sec_filing_search` and `company_profile` excluded; web and news preferred; confidence <= 0.5 | no SEC filings exist to cite; forbidden: citing a filing for it or presenting web figures as reported statements |
| recent IPO | the profile tool's `ListingStatus` (or < 12 months since first filing) | S-1 / 424B4 / 8-K first; confidence <= 0.7; trend limited to the history | no annual report yet; **CO-3 exempt, not failed** |
| insufficient history | < 3 years of filings | trend limited; confidence <= 0.7 | CO-3 exempt with disclosure |
| rapid change | the analyzer's `temporal_sensitivity` | as-of stamps required; web and news rechecked before finalising; confidence <= 0.8 | current as of the stated date |
| incomplete API result | `DataGap`s from tools | each gap named; confidence <= 0.8 | missing items are "unavailable", never estimated |

The lowest applicable ceiling wins. Whether a company is a recent IPO is known only after the profile
tool has run, so its result is **passed in** (`histories=`); nothing here calls a tool. A name shared
by several registrants ("Target") is *ambiguous*, not private, and gets no private-company note.

## 4. Verified history only (`historical_context`)

"Bank stress tests in 2009" and "in 2007" are different questions, and the source's own worked
example of this got the dates wrong (Error Audit E3: SCAP put in 2007 and after Dodd-Frank). The hook
speaks only about facts in `config/reference_facts.yaml`, each with a primary source that was **opened
and read** on its `verified_on` date:

* SCAP results announced 7 May 2009 (Federal Reserve press release);
* Dodd-Frank Act approved 21 July 2010 (govinfo, Public Law 111-203).

For a year it says how that year sits against each event ("the year of this event", "after this
event") with the source URL; for a year before every fact it says **"No verified fact covers 2007"**
and asserts nothing about earlier programmes. The EBA's founding date (E3) is in the audit registry
but its EUR-Lex source could not be read on 2026-10-09, so it is deliberately absent from this file
and the hook never mentions Europe (TD-116).

## 5. The Challenge 6 document

`docs/challenges/challenge_6_disambiguation_logic.md` is **generated** by
`python scripts/generate_challenge6_doc.py` from decision records, so it cannot drift from the code:
the thresholds, readings, measured divergence, rule trace and assumptions are read off the record,
and a test fails if the committed file is out of date (`--check`). It documents the banks decision
and two contrasts (Amazon: assume with a primary; "the markets": ask). It is produced by the
rule-based path over the recorded SEC table with a fixed clock, and says it is **not a live run**;
Prompts 42-49 regenerate it from real runs.

## 6. Tests

109 tests: threshold boundaries for every inclusive / exclusive comparison (ask 0.75 / 0.7499,
dominance equal, tool distance equal, minimum probability, IPO months, history years); ask vs assume
on the banks, Amazon, markets and no-pack fixtures; answer handling and no re-asking; every handler
and their combination; assumption rendering; config validation (probabilities, primaries, tool ids,
dimensions, https sources). The edge-case handlers are also run on **real data**: the recent IPO is
ACCV (priced 2026-10-01) with its listing status produced by the `company_profile` tool over the
recorded SEC and FMP responses, the established company is Microsoft over its recorded responses, and
the private company is absent from the real recorded SEC table.

A hand-run mutation check (25 mutations: thresholds and their inclusivity, the three ask conditions,
the non-interactive and no-re-ask guards, divergence, answer parsing, handler thresholds, cap
selection, historical wording, audience assumption, config checks) left 0 survivors. Its first pass
had 5: two were tests missing (tool-distance boundary, sector-pack gating) and three were code that
could not be reached or was redundant, which was removed.

## 7. Thresholds and what is not measured

Only 0.75 is the PRD's. The dominance (0.5), divergence thresholds, minimum probability, confidence
caps, month / year limits and **every pack probability** are reviewed defaults; the probabilities
only order readings and decide dominance (TD-115).

## 8. Known limits

* Only banks, "the markets" and three bare names (Amazon, Meta, Alphabet/Google) have packs. For any
  other ambiguous request the system assumes with generic defaults and says no alternatives were
  enumerated; a model-enumerated reading set is not implemented (TD-118).
* Private companies are *detected* only when the model path names them (TD-112); on the rule path an
  unknown company is not seen at all.
* Nothing calls the disambiguator or the handlers in a run yet: the planner (P23), the graph and CLI
  that would put the question to a person (P25) and the gap checker that supplies `DataGap`s (P26)
  wire it (TD-117).
* The reference-fact set is two facts; it cannot disambiguate EU programmes (TD-116).

## 9. Using it

```python
disambiguator = Disambiguator(config=load_disambiguation_config(), defaults=load_defaults(),
                              facts=load_reference_facts(), table=table, clock=clock)
record = disambiguator.decide(request, analysis)             # ask or assume
if record.needs_answer:
    record = disambiguator.apply_answer(record, request, analysis, user_text)
later = disambiguator.decide(request, analysis, histories=[CompanyHistory.from_listing(name, listing)],
                             gaps=gaps)                       # after the profile tool and others ran
scope_text = render_scope_and_assumptions(record)
```
