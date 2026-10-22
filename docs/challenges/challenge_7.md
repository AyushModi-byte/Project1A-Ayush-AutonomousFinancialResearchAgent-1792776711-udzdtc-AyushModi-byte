# Challenge 7 - "What themes emerge across the technology sector?" (P48)

Query: "Based on the companies you've already researched, what themes emerge across the technology sector? Identify cross-cutting risks and opportunities."
Objective: memory-driven synthesis (the Memory Master badge). Two live runs, before and after the post-challenge seed corpus. Runs 1-4 led to the fixes below and are kept as `results/_c7run1..4`.

| | Unseeded (run 5) | Seeded (run 6) |
|---|---|---|
| Artefacts | `results/challenge_7.*`, `results/traces/challenge_7.trace.jsonl` | `results/challenge_7_seeded.*`, `results/traces/challenge_7_seeded.trace.jsonl` |
| Store | 602 records | 2,254 records (1,652 `corpus=seed`) |
| Companies drawn from memory | 6 | 8 (cap) |
| Claims (verified) | 55 (48) | 83 (81) |
| Tool calls / tokens | 20 / 12.5k | 25 / 13.7k of 120k |
| Report length | 4,128 words (about 8 pages) | 5,299 words (about 10.6 pages) |

## What was built (ADR-135)
- **Memory as a source of evidence.** `vector_db_search` output was not evidence (run 1: empty sections). `synthesis/normalize/extract_memory.py` turns each recalled passage into evidence that keeps the original document type, source tier, URL, accession, filing date and retrieval date; its confidence is the stored confidence after age decay. A recalled passage is never written back to memory (`from_memory` write guard, tested).
- **Sector scope by SIC code, not by name.** "The technology sector" names no company. `agent/sector_scope.py` lists the tickers memory holds (at least 3 records each), reads each registrant's SEC SIC code, and keeps the ones in the configured technology ranges (`config/sectors.yaml`). Tesla (3711) and Amazon (5961) are included as labelled *adjacent* companies with the reason. Two tickers of one registrant count once. Companies the research runs produced rank before seed-only ones; the cap is 8. Everything left out is listed with its reason in the assumptions.
- **A scripted recall step.** `agent/exec_recall.py`: a step whose only tool is `vector_db_search` and that names companies runs one search per company and topic with the ticker as a hard filter, without a language model call. Hits are marked as answering the step.
- **Themes drafter.** `agent/draft_themes.py`, configured in `config/drafter.yaml`: a theme is a shared risk or opportunity only when at least two companies' recalled passages match its cues; the report lists the companies and passages. A stance cue turns a shared theme into a stated divergence, or an UNCERTAINTY when none is found. A freshness table flags passages older than 90 days. A theme x company matrix shows who raises what. Companies that memory holds only as a profile are named as a gap, and the Financial Analysis section says so instead of quoting generic sentences.
- **The seed corpus.** `scripts/seed_corpus.py` + `config/seed_corpus.yaml`: 35 technology registrants, three sections of the latest 10-K each (business, risk factors, MD&A), fetched by ARA-1's own `sec_filing_search` tool, chunked and stored as `corpus=seed`, `verified=false`, with URL, accession and filing date. They are verbatim extracts; no model wrote any of the text. **1,652 records written (target 500; 105 of 105 sections succeeded)**; `results/seed_corpus_report.md` lists every one.
- **Retrieval precision.** `scripts/eval_recall.py` -> `results/recall_precision.md`.

## Measured

| Metric | Unseeded | Seeded | Target |
|---|---|---|---|
| FA-1 numerical accuracy | 1.0 | 1.0 | >98% |
| FA-2 citation accuracy | 0.882 | 0.986 | 100% |
| FA-3 temporal accuracy | 0.5 | 0 | 100% |
| FA-4 entity accuracy | 0.947 | 0.984 | 100% |
| FA-5 hallucination | 0 | 0 | 0 |
| CO-1 section coverage | 1.0 | 1.0 | 100% |
| CO-2 source diversity | 4 | 3 | >=4 |
| CO-3 temporal coverage | 2 years | not available | >=3 |
| AD-1 / AD-2 / AD-3 | 0 / 0 / 0 | 0 / 0 / 0 | 3 per page / 5 / 10 |
| AD-4 forward-looking | 3 | 3 | >=2 |
| CS-1 / CS-3 (judge) | 3 / 5 | 3 / 3.5 | rubric |
| CS-4 formatting | 0.83 | 1.0 (met) | - |
| AB-1 tool efficiency | 0.95 | 1.0 | >=70% |
| AB-3 planning (judge) | 3 | 4 | rubric |
| AB-4 memory utilisation | 14.5 | 66 | >=0.3 |
| AB-5 latency | 476 s | 1,850 s | <5 min (single company) |

Memory retrieval precision@3 on the labelled recall set (35 seeded companies, 315 hits): **0.679**. Risk factors 0.981, outlook and developments 0.886, business overview 0.171.

## Reading the numbers honestly
- **AB-4 is far above its target, and that is a feature of the definition, not a sign of quality.** AB-4 = memory hits that answered a plan step / external calls. The memory searches are free local calls and are excluded from the denominator, so a run with many memory hits and few external calls scores high (run 5: 14.5; run 6: 66 hits per external call). Read it as "memory carried the run", not as 66 times anything.
- **Citations are inherited.** Every memory-derived statement cites the original filing URL, accession and date. FA-2 rose from 0.88 to 0.99 with the seed corpus; the cause of the remaining 1.4% was not investigated.
- **FA-3 fell to 0 and CO-3 is not available.** Seed passages carry a filing date but no fiscal period, so the automated temporal check finds no period on the cited evidence. The judge's second opinion on FA-3 is 5 (no conflicting period). This is a gap in the seed records, not in the dates shown to the reader. See TD-227.
- **AD-1 and AD-2 are 0 (judge: the document is "extracted quotes and keyword classifications" without substantive comparative synthesis).** That is accurate: the themes are keyword matches over verbatim passages, and the cross-company comparison is a matrix and stance statements. No model reasons across companies. See TD-227.
- **CO-2 dropped from 4 to 3 source types.** The cause was not investigated; the likely reason is that seeded recall is mostly 10-K text.
- **AB-5 is 1,850 s because of the verifier.** 1,540 s of it is the verification span: 83 claims checked against long 10-K passages on CPU. The unseeded run took 476 s; that the longer passages are the reason is a hypothesis, not measured. TD-228.
- **Precision of the business topic is low (0.171) by a strict label.** "business overview, segments and revenue" brings back MD&A passages that talk about segments and revenue; the label counts only the Item 1 section as relevant. Rewording the topic to raise the score would be tuning to the test, so it is reported as measured.
- **Page length.** Seeded: about 10.6 pages (5,299 words at 500 per page), inside the 10-15 target; unseeded about 8, below it. Words per page is an approximation; the report renderer has no page model.

## Before / after
The seed corpus changed what the report can say. Unseeded, Amazon and Alphabet were held only as profile records: the report named them as a gap and could support a theme with fewer companies. Seeded, all eight companies contribute 10-K passages: the cloud-services theme cites seven companies (it needed two), regulation seven, supply chain six, macroeconomic six, competition four, artificial intelligence four. Claims rose from 55 to 83 and verified claims from 48 to 81.

## Acceptance
- At least three companies drawn from memory with citations: MET (6 unseeded, 8 seeded; each passage cites its filing).
- AB-4 reported with an explanation: MET (above).
- Thematic report of 10-15 pages: MET seeded (about 10.6), NOT MET unseeded (about 8).
- Before / after comparison documented: MET (above and the two artefact sets).
- Seed corpus: MET and exceeded (1,652 against a target of 500), every record labelled and sourced.
- Not met: AD-1, AD-2, AD-3, CO-3, FA-3 (seeded), AB-5, CO-2 (seeded). Disclosed in TD-227 and TD-228.

Open: TD-227, TD-228.
