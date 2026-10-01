# Error Audit Claims Ledger

Every checkable claim in the source project document, extracted and resolved. Built by P03 from the
full 71-page document (`docs/source/project_document.pdf`, extracted with `pdftotext -layout`), read
end to end: Parts A–F plus the appendix glossary.

**Audit date: 2026-10-01.** The document states on page 17: *"This document contains exactly 7
deliberate factual or logical errors embedded throughout Parts A through E."* Confirmed errors are
written up in full in `ERROR_LOG.md`; this ledger is the working paper behind it and records the
cleared claims too, because "we checked it and it was right" is itself a result.

## How to read this

- **Claim ID** — `<part>-<nn>`. Referenced from `ERROR_LOG.md` and from code guards.
- **Verify** — `Y` the claim asserts something checkable about the world or about itself; `N` it is
  scenario-setting, instruction, opinion or a hypothetical case study with no external truth value.
- **Method** — `EXT` primary external source · `INT` internal consistency or arithmetic ·
  `LIVE` observed API response · `CODE` executed against the installed library.
- **Status** — `OK` verified correct · `ERROR` confirmed wrong (→ `ERROR_LOG.md`) ·
  `CANDIDATE` wrong or unsupportable but not among the seven selected (→ residual list) ·
  `IMPRECISE` defensible but loose, no implementation impact · `N/A` not verifiable by design ·
  `UNVERIFIED` could not be checked (→ `docs/TECHNICAL_DEBT.md`).

Rule followed throughout (CLAUDE.md §0.4): no figure from this document entered ARA-1's code or
config without an independent check recorded here.

---

## Part A — Training material

| Claim ID | Loc. | Verbatim claim (≤25 words) | Category | Verify | Method | Status |
|---|---|---|---|---|---|---|
| A-01 | p.1 Task | "tool registry with a minimum of 10 tools" | internal count | Y | INT | OK — registry table (p.7–8) defines 12 tools, satisfies "minimum 10" |
| A-02 | p.1 Task | "evaluation framework covering 20+ quality metrics" | internal count | Y | INT | OK — §A5.2 defines 22 (5+4+4+4+5) |
| A-03 | p.1 Task | "validated across 8 progressive research challenges" | internal count | Y | INT | OK — §B2.1 lists exactly 8 |
| A-04 | p.2 Exec | "score above 70% tool efficiency and below 2% hallucination rate" | target | Y | INT | OK — matches AB-1 ≥70%; FA-5 target 0 is stricter than 2%, not contradictory |
| A-05 | p.2 Exec | "global investment research market is valued at over $8 billion annually" | market size | Y | EXT | IMPRECISE — no authoritative figure located for this exact scope; order of magnitude is plausible, unsourced in document |
| A-06 | p.2 Exec | "financial institutions spend an estimated $50+ billion per year on junior analyst labour" | market size | Y | EXT | IMPRECISE — presented as an estimate, no source given, not independently confirmable |
| A-07 | p.3 A1.1 | Agent characteristics: autonomy, reactivity, proactivity, social ability, memory | definition | N | – | N/A — standard agent taxonomy, descriptive |
| A-08 | p.3 A1.2 | "Generation 1: Rule-Based Systems (Pre-2020)" era labels | history | Y | EXT | IMPRECISE — era boundaries are editorial, not falsifiable |
| A-09 | p.3 A1.2 | "The release of GPT-3.5 and GPT-4 enabled natural language interaction" (2022-2023) | date | Y | EXT | OK — GPT-3.5 Nov 2022, GPT-4 Mar 2023 |
| A-10 | p.4 A1.3 | "The ReAct (Reasoning + Acting) framework, introduced by Yao et al. (2022)" | citation/date | Y | EXT | OK — arXiv:2210.03629, Oct 2022, Yao et al. |
| A-11 | p.4 A1.3 | ReAct example calls `search_sec_filings`, `get_earnings_transcript`, `generate_report` | naming consistency | Y | INT | CANDIDATE (R10) — registry (p.7–8) names these `sec_filing_search`, `earnings_transcript`, `report_generator` |
| A-12 | p.4 A1.3 | "[Returns 10-K filing with 42 risk factors listed]" | illustrative | N | – | N/A — bracketed placeholder inside an example |
| A-13 | p.5 A1.4 | Plan-and-Execute 7-step plan for JPM/GS/MS comparison | illustrative | N | – | N/A |
| A-14 | p.7–8 A2.2 | Tool registry: 12 tools with input/output schemas | internal | Y | INT | OK — all 12 referenced consistently later; input schemas match §A2.4 example |
| A-15 | p.9 A2.3 | Five tool-selection anti-patterns | guidance | N | – | N/A |
| A-16 | p.10 A2.4 | "Each tool schema must follow the OpenAI function calling specification (which is also used by Anthropic's Claude tool use)" | API spec | Y | EXT | CANDIDATE (R4) — Anthropic tool definitions use `input_schema`, not `parameters`; the inner JSON Schema is shared, the envelope is not |
| A-17 | p.10 A2.4 | Example tool schema JSON for `sec_filing_search` | code validity | Y | INT | OK — valid JSON, valid JSON Schema, `required` omits the optional `year` correctly |
| A-18 | p.12 A3.2 | "vector database such as Pinecone, Weaviate, Chroma, or Qdrant" | product | Y | EXT | OK — all four exist and are vector stores |
| A-19 | p.12 A3.2 | "OpenAI's text-embedding-3-small or Cohere's embed-v3" | product | Y | EXT | OK — both exist |
| A-20 | p.13 A3.3 | Vector record schema: id, content, embedding, ticker, source_type, date, confidence, researcher_session, verified | internal count | Y | INT | OK — 9 fields, matches PRD MEM-004 |
| A-21 | p.13 A3.3 | "confidence float … (0-1)" with example 0.92 | range | Y | INT | OK — example inside stated range |
| A-22 | p.14 A3.3 | Chunking strategy per document type (filings, transcripts, news, statements) | guidance | N | – | N/A |
| A-23 | p.15 A4.2 | Error taxonomy: tool execution, reasoning, data quality | definition | N | – | N/A |
| A-24 | p.16 A4.3 | "initial retry delay should be 1 second, doubling with each subsequent attempt up to a maximum of 5 retries" | formula | Y | INT | OK — standard exponential backoff; 1·2ⁿ for n=0..4 |
| A-25 | p.16 A4.3 | "jitter component (random delay of 0-500ms) to prevent thundering herd" | formula | Y | EXT | OK — jitter on retry is the documented remedy for synchronised retries |
| A-26 | p.16 A4.3 | "cross-reference against at least one independent source" | internal consistency | Y | INT | CANDIDATE (R5) — §A7.1 system prompt says "at least 2 sources"; registry says "multiple authoritative sources" |
| A-27 | p.16 A4.3 | "flag any claim where sources disagree by more than 5% for manual review" | threshold | Y | INT | OK — adopted as the cross-source flag threshold (PRD §35) |
| A-28 | p.17 A4.3 | Graceful degradation: state gaps, give partial results, suggest alternatives, never fabricate | guidance | N | – | N/A |
| A-29 | p.17 note | "This document contains exactly 7 deliberate factual or logical errors" | self-claim | Y | INT | OK as a premise; see `ERROR_LOG.md` for what the audit could and could not confirm |
| A-30 | p.18 A5.2 | FA-1 numerical accuracy "Target: >98%" | target | Y | INT | OK |
| A-31 | p.18 A5.2 | FA-2/FA-3/FA-4 "Target: 100%"; FA-5 hallucination "Target: 0" | target | Y | INT | OK |
| A-32 | p.18 A5.2 | CO-2 "Target: >=4 source types"; CO-3 ">=3 years"; CO-4 ">=80%" | target | Y | INT | OK |
| A-33 | p.19 A5.2 | AD-1 ">=3 per page"; AD-2 ">=5 per report"; AD-3 ">=10 original calculations"; AD-4 ">=2" | target | Y | INT | OK |
| A-34 | p.19 A5.2 | CS-1..CS-4 qualitative criteria | target | N | – | N/A — judged, not measured |
| A-35 | p.19 A5.2 | AB-1 tool efficiency "Target: >=70%"; AB-2 error recovery ">=90%" | target | Y | INT | OK |
| **A-36** | **p.19 A5.2** | **AB-4 "ratio of memory hits to total external API calls … calculated as memory_hits multiplied by total_api_calls"** | **formula** | **Y** | **INT** | **ERROR → E1** |
| A-37 | p.20 A5.2 | AB-5 latency "should be <5 minutes for single-company analysis" | target | Y | INT | OK |
| A-38 | p.20 A5.2 | Metric count by category: 5 + 4 + 4 + 4 + 5 | arithmetic | Y | INT | OK — 22 metrics, consistent with the "20+" heading |
| **A-39** | **p.21 A6.2** | **"Tier 4 … Social media posts and anonymous forum discussions"; "Tier 5: Major news outlets (Reuters, Bloomberg News, Financial Times)"** | **ranking** | **Y** | **INT** | **ERROR → E2** |
| A-40 | p.21 A6.2 | "Tier 1 … SEC filings (10-K, 10-Q) — legally mandated, audited, subject to criminal penalties" | regulatory | Y | EXT | IMPRECISE — 10-K is audited; 10-Q financials are reviewed, not audited. Recorded; PRD §34 already distinguishes them |
| A-41 | p.21 A6.3 | Six-step conflict resolution protocol | guidance | Y | INT | OK — adopted as SYN-002; internally ordered consistently |
| A-42 | p.22 A6.4 | "triangulate by comparing the same metric from at least three independent sources" | threshold | Y | INT | OK — stricter than A-26/A7.1; adopted as the triangulation rule |
| A-43 | p.22 A6.4 | "If two of three sources agree, the agent can report with high confidence" | logic | Y | INT | OK — majority-agreement rule is coherent given independence |
| A-44 | p.23 A7.1 | System prompt constraint 3: "Cross-reference numerical data from at least 2 sources" | internal consistency | Y | INT | CANDIDATE (R5) — the stricter half of the inconsistency recorded at A-26 |
| A-45 | p.23 A7.1 | System prompt constraint 6: "Maximum 20 tool calls per research task" | budget | Y | INT | OK as written; ARA-1 adjusts it per report type with justification (ADR-007) |
| A-46 | p.23 A7.1 | Report template sections: Executive Summary, Company Overview, Financial Analysis, Risk Assessment, Competitive Position, Research Methodology Notes | internal count | Y | INT | OK — 6 sections; CO-1 lists 5 of them plus "outlook" (minor wording drift, no impact) |
| A-47 | p.24 A7.3 | "A query about 'bank stress tests' in 2007 likely refers to the European Banking Authority's stress test programme" | date/institution | Y | EXT | ERROR → E3 (same sentence group) — EBA began operating 1 Jan 2011 |
| **A-48** | **p.24 A7.3** | **"The first US bank stress tests under SCAP were conducted in 2007 following the Dodd-Frank Act."** | **date/regulatory** | **Y** | **EXT** | **ERROR → E3** |
| A-49 | p.24 A7.3 | "the same query in 2009 likely refers to the US Federal Reserve's Supervisory Capital Assessment Program (SCAP) conducted in that year" | date | Y | EXT | OK — SCAP results announced 7 May 2009; this sentence is correct and contradicts A-48 |
| A-50 | p.25–26 A8.2 | RAG pipeline stages 1–6 | guidance | N | – | N/A |
| A-51 | p.25 A8.2 | "query decomposition prompt that generates 3-5 specific retrieval queries" | parameter | Y | INT | OK |
| A-52 | p.26 A8.2 | "Cohere's rerank-english-v3 or a locally-run cross-encoder model from sentence-transformers" | product | Y | EXT | OK — both exist |
| A-53 | p.26 A8.2 | "40% for primary data … 30% supporting evidence … 20% system prompt … 10% generation space" | arithmetic | Y | INT | OK — sums to exactly 100% |
| A-54 | p.27 A8.3 | Iterative RAG / Self-RAG, Adaptive Retrieval, HyDE descriptions | definition | Y | EXT | OK — HyDE (hypothetical document embeddings) described correctly |
| A-55 | p.28 A8.4 | Six RAG failure modes with mitigations | guidance | N | – | N/A |

## Part B — Gamified simulation

| Claim ID | Loc. | Verbatim claim (≤25 words) | Category | Verify | Method | Status |
|---|---|---|---|---|---|---|
| B-01 | p.29 B1.1 | "secured $12 million in Series A funding"; founders from "Goldman Sachs, Citadel, and Two Sigma" | fiction | N | – | N/A — fictional firm |
| B-02 | p.29 B1.1 | "You have 15 working days to deliver" | internal | Y | INT | OK — matches Part D's 15-day plan and `duration_days: 15` |
| B-03 | p.29 B1.2 | RQB weights: 40% + 35% + 25% | arithmetic | Y | INT | OK — sums to exactly 100% |
| B-04 | p.29 B1.2 | "Marcus Thompson … with 15 years of investment research experience" | fiction | N | – | N/A |
| B-05 | p.30–32 B2.1 | Eight challenges with difficulty 1/5 → 5/5 and page targets 3-5 … 15-20 | internal | Y | INT | OK — monotonically increasing difficulty and output size |
| **B-06** | **p.30 B2.1 vs p.36 B4.4** | **Challenge 2 "Expected tools: financial_data_api, earnings_transcript, …" vs "After Challenge 2: the agent gains access to the earnings_transcript tool"** | **internal logic** | **Y** | **INT** | **ERROR → E7** |
| B-07 | p.31 B2.1 vs p.36 B4.4 | Challenge 4 expects `peer_comparison` (unlocked after C4) and `calculation_engine` (unlocked after C6) | internal logic | Y | INT | ERROR → E7 (same defect, second and third instance) |
| B-08 | p.31 B2.1 | Challenge 5 premise: Palantir "news reports suggest … struggling, but their financial statements show strong growth" | scenario | N | – | N/A — hypothetical premise for the exercise, not asserted as current fact |
| B-09 | p.32 B2.1 | Challenge 8: "simulate 50% failure rate" | parameter | Y | INT | OK — a challenge-specific injection rate; B4.1's 10% is the baseline, not a contradiction |
| B-10 | p.33 B3.1 | "Each challenge is scored across five dimensions" | internal count | Y | INT | CANDIDATE (R2) — the matrix defines four scoring dimensions (Accuracy, Completeness, Insight, Architecture) plus a Total column |
| B-11 | p.33 B3.1 | Scoring matrix row totals: 50, 70, 75, 100, 100, 85, 110, 110 | arithmetic | Y | INT | OK — every row sums to its stated total |
| B-12 | p.33 B3.1 | Column totals: 205, 165, 190, 140 | arithmetic | Y | INT | OK — every column sums to its stated total |
| B-13 | p.33 B3.1 | Grand total 700 | arithmetic | Y | INT | OK — 205+165+190+140 = 700 = sum of row totals |
| B-14 | p.34 B3.2 | "Resilience Badge: … Challenge 8 report quality exceeds 80% of Challenge 1 quality" | threshold | Y | INT | OK |
| B-15 | p.34 B3.2 | "Full Stack Badge: … successfully uses all 12 tools" | internal count | Y | INT | OK — consistent with the 12-tool registry |
| B-16 | p.35 B4.1 | "standard: 4-hour SLA, urgent: 1-hour SLA, critical: 30-minute SLA" | parameter | Y | INT | OK — monotonic, consistent with AB-5 |
| B-17 | p.35 B4.1 | "intermittent network failures on 10% of external API calls" | parameter | Y | INT | OK — baseline injection rate (ERR-006) |
| B-18 | p.35 B4.1 | "data staleness where cached results may be up to 24 hours old" | parameter | Y | INT | OK — adopted as the market-data TTL, pending per-class refinement in `config/ttl.yaml` |
| B-19 | p.35 B4.2 | Benchmark set: 12-page MSFT profile, 8-page AAPL earnings analysis, 15-page cloud sector comparison | fiction | N | – | N/A — simulated benchmark reports |
| B-20 | p.35 B4.2 | "LLM judge uses a detailed scoring rubric … on a 1-5 scale" | parameter | Y | INT | OK |
| B-21 | p.35 B4.3 | "curate a Trace Gallery of 5-8 interesting traces" | parameter | Y | INT | OK — matches Day 14 deliverable |
| B-22 | p.36 B4.4 | "After Challenge 7 … pre-populated with a corpus of 500 industry research summaries" | parameter | Y | INT | OK as a number; provenance is an open question (OQ4), not an error |

## Part C — Case studies

| Claim ID | Loc. | Verbatim claim (≤25 words) | Category | Verify | Method | Status |
|---|---|---|---|---|---|---|
| C-01 | p.37 C1.1 | "Bloomberg LP … serving over 325,000 subscribers globally" | company fact | Y | EXT | OK — widely reported terminal subscriber count of roughly 325,000–350,000; order and magnitude correct |
| C-02 | p.37 C1.1 | "BloombergGPT, a 50-billion parameter language model trained specifically on financial data" | model spec | Y | EXT | OK — the BloombergGPT paper (arXiv:2303.17564, Mar 2023) describes a 50-billion-parameter model |
| C-03 | p.37 C1.1 | Bloomberg "began integrating AI capabilities into its terminal platform in 2023" | date | Y | EXT | OK — BloombergGPT announced March 2023 |
| C-04 | p.37 C1.2 | "a proprietary news service with over 2,700 journalists" | company fact | Y | EXT | OK — Bloomberg News publicly cites roughly 2,700 journalists and analysts |
| C-05 | p.37 C1.2 | "a filing database covering 80+ countries, and structured financial data on 50+ million instruments" | company fact | Y | EXT | IMPRECISE — marketing-scale figures, no primary source located; not relied on |
| C-06 | p.39 C2.1 | "Kensho Technologies, acquired by S&P Global for $550 million in 2018" | M&A fact | Y | EXT | OK — S&P Global announced the acquisition in March 2018 at approximately $550 million |
| C-07 | p.39 C2.1 | "Their platform, NERD (Named Entity Recognition and Disambiguation)" | product | Y | EXT | OK — Kensho NERD is a real named-entity product |
| C-08 | p.40 C3.1 | "Alpha Research Labs is a mid-tier quantitative hedge fund" | fiction | N | – | N/A — the document labels this case study HYPOTHETICAL |
| C-09 | p.40 C3.2 | "Hallucination rate of 23%" before redesign | fiction | N | – | N/A — hypothetical case study figure |
| C-10 | p.40 C3.2 | "it reported that Amazon's operating margin was 18.5% when the actual figure from their 10-K was 5.3%" | financial fact | Y | EXT | IMPRECISE — no fiscal year given; 5.3% matches Amazon FY2021 (operating income ÷ net sales) but not FY2022 or FY2023. Illustrative only; never used in code |
| C-11 | p.40 C3.2 | "Note: Industry average hallucination rates for unverified financial agents are typically around 45-60%." | statistic | Y | EXT | CANDIDATE (R1) — no authoritative source supports a 45–60% industry average; published grounded-generation benchmarks are an order of magnitude lower |
| C-12 | p.41 C3.3 | "Redesigned the system prompt from 1 paragraph to 47 carefully structured paragraphs" | fiction | N | – | N/A |
| C-13 | p.41 C3.3 | Post-redesign: hallucination 23%→1.2%, tool efficiency 34%→78%, error recovery 0%→94%, quality 41→82/100 | fiction | Y | INT | OK as internally consistent — each result clears the corresponding A5.2 target |
| C-14 | p.42 C4.1 | "SEBI … RBI … IRDAI" publish in varied formats; EDGAR is structured by comparison | regulatory | Y | EXT | OK — all three regulators exist with those remits |
| C-15 | p.42 C4.2 | "Indian companies follow the April-March fiscal year" | regulatory | Y | EXT | OK — the Indian financial year runs 1 April to 31 March |
| **C-16** | **p.42 C4.2** | **"Indian companies file annual returns using Form 20-F with the MCA (Ministry of Corporate Affairs), similar to the 10-K"** | **regulatory form** | **Y** | **EXT** | **ERROR → E4** |
| C-17 | p.42 C4.2 | "Companies listed on both the Bombay Stock Exchange and the National Stock Exchange may file different supplementary documents" | regulatory | Y | EXT | IMPRECISE — plausible and not load-bearing; India is out of scope (PRD §5) |
| C-18 | p.43 C5.1 | "Bridgewater Associates, the world's largest hedge fund with approximately $150 billion in assets under management" | company fact | Y | EXT | CANDIDATE (R9) — Bridgewater's AUM has been reported well below $150bn in recent years; the figure is dated rather than evidently fabricated |
| C-19 | p.43 C5.1 | "since its founding by Ray Dalio in 1975" | date | Y | EXT | OK — Bridgewater was founded by Ray Dalio in 1975 |
| C-20 | p.43 C5.3 | Five specialist agents: financial statement, market sentiment, competitive intelligence, risk, synthesis | internal count | Y | INT | OK — 5 listed, 5 described |
| C-21 | p.44 C5.4 | Radical transparency → decision logging, confidence scoring, disagreement tracking, performance attribution | guidance | N | – | N/A |

## Part D — Methodology and deliverables

| Claim ID | Loc. | Verbatim claim (≤25 words) | Category | Verify | Method | Status |
|---|---|---|---|---|---|---|
| D-01 | p.46 D1 | Phases: days 1-3, 4-7, 8-10, 11-13, 14-15 | arithmetic | Y | INT | OK — contiguous, no gaps or overlaps, totals 15 days |
| D-02 | p.47 D2 | Day 1: "Agent Architecture Specification document (minimum 10 pages)" | parameter | Y | INT | OK |
| D-03 | p.48 D2 | Day 3: "Configure LLM API access (OpenAI and/or Anthropic)" | API | Y | EXT | IMPRECISE — both are paid APIs; ARA-1 uses free-tier providers instead (ADR-002, `docs/API_VIABILITY.md`) |
| D-04 | p.49 D2 | Day 5: "EDGAR full-text search API is free and does not require authentication" | API spec | Y | EXT/LIVE | OK — free, no key; a descriptive User-Agent is still mandatory (see E-07) |
| D-05 | p.49 D2 | Day 5: "at least 5 of the 10+ tools" with real APIs | parameter | Y | INT | OK |
| D-06 | p.52 D2 | Day 9: "at least 2 fallback options per primary tool" | parameter | Y | INT | OK — adopted as ERR-002 |
| D-07 | p.54 D2 | Day 12: "run 5 concurrent research tasks" | parameter | Y | INT | OK — adopted as the stress target (NFR) |
| D-08 | p.56 D2 | Day 15: "Record a 10-minute Loom video demonstrating the agent running Challenge 4" | instruction | N | – | N/A |
| D-09 | p.56 D2 | Repository naming: `Project1A-[YourName]-AutonomousFinancialResearchAgent` | instruction | Y | INT | OK — this repository follows it |
| D-10 | p.57–58 D3 | Required repository structure (agent/, tools/, memory/, synthesis/, evaluation/, results/, docs/, tests/) | internal | Y | INT | OK — Blueprint §13 preserves it; additive packages documented in ADR-013 |
| D-11 | p.58 D3 | Required root tests: `test_tools.py`, `test_memory.py`, `test_agent.py`, `test_synthesis.py` | internal | Y | INT | OK — tracked as TD-006 until the owning prompts create them |
| D-12 | p.59 D4 | `.zetheta-project.json` specification with `duration_days: 15` | code validity | Y | INT | OK — valid JSON; `duration_days` matches Part D |
| D-13 | p.59 D4 | `"tech_stack": ["Python", "LangChain/LangGraph", "OpenAI/Anthropic API", "Pinecone/Weaviate/Chroma", …]` | internal | Y | INT | IMPRECISE — a template placeholder; ARA-1's real stack differs (TD-007) |

## Part E — Tools and platforms

| Claim ID | Loc. | Verbatim claim (≤25 words) | Category | Verify | Method | Status |
|---|---|---|---|---|---|---|
| E-01 | p.59 E1.1 | "LangChain is the most widely adopted open-source framework for building LLM-powered applications" | claim | Y | EXT | IMPRECISE — widely held but not a measurable fact |
| E-02 | p.59 E1.1 | Components: `ChatOpenAI`/`ChatAnthropic`, `Tool`, `AgentExecutor`, `PromptTemplate`, `OutputParser` | API spec | Y | EXT | OK — all exist in LangChain, though `AgentExecutor` is legacy in 1.x |
| E-03 | p.60 E1.2 | LangGraph concepts: `StateGraph`, nodes, conditional edges, checkpointing | API spec | Y | CODE | OK — all four present in installed LangGraph 1.2.12 |
| E-04 | p.60–61 E1.2 | LangGraph sample: `StateGraph(ResearchState)`, `set_entry_point`, `add_edge`, `add_conditional_edges('executor', should_continue, {True: 'executor', False: 'synthesizer'})` | code validity | Y | CODE | CANDIDATE (R6) — builds and runs on LangGraph 1.2.12, including the boolean path-map keys, but the sample never calls `.compile()`, and `StateGraph` has no `.invoke()`, so as written it cannot be executed |
| E-05 | p.62 E2.1 | Vector DB free tiers: Pinecone "100K vectors free", Weaviate "Sandbox cluster free", Chroma "Fully free", Qdrant "1GB free cluster" | pricing | Y | EXT | IMPRECISE — tiers have changed since publication; ARA-1 uses local Chroma, so not load-bearing (ADR-003) |
| E-06 | p.62 E2.2 | "OpenAI text-embedding-3-small: 1536 dimensions, $0.02 per million tokens" | dimension/pricing | Y | EXT | OK — 1536 dimensions and $0.02/M confirmed in OpenAI's embeddings guide |
| **E-07** | **p.62 E2.2** | **"OpenAI text-embedding-3-large: 1024 dimensions, $0.13 per million tokens. … 6.5x more expensive"** | **dimension** | **Y** | **EXT** | **ERROR → E5** — the model outputs 3072 dimensions. The price and the 6.5× ratio are correct |
| E-08 | p.62 E2.2 | "Cohere embed-v3: 1024 dimensions" | dimension | Y | EXT | OK — Cohere embed-english-v3.0 outputs 1024 dimensions |
| E-09 | p.62 E2.2 | "sentence-transformers/all-MiniLM-L6-v2: 384 dimensions, fully free (runs locally)" | dimension | Y | EXT | OK — 384 dimensions |
| E-10 | p.63 E3.1 | "New accounts receive $5 in free credits" (OpenAI) | pricing | Y | EXT | CANDIDATE (R7) — OpenAI no longer grants free credits to new API accounts |
| E-11 | p.63 E3.1 | "Rate Limits: GPT-4o: 500 RPM, 30,000 TPM on free tier" | API spec | Y | EXT | CANDIDATE (R3) — the OpenAI API has no free tier for GPT-4o; those figures correspond to the paid Tier 1 limits |
| E-12 | p.63 E3.2 | "Claude Sonnet 4 for the reasoning engine … Claude's tool use API … supports parallel tool calls" | API spec | Y | EXT | OK — parallel tool use is documented |
| **E-13** | **p.64 E4.1** | **"Rate limit: 10 requests per second with a mandatory User-Agent header identifying your application"** | **rate limit** | **Y** | **EXT** | **OK — sec.gov states exactly 10 requests/second and publishes the User-Agent requirement** |
| E-14 | p.64 E4.1 | "The SEC's EDGAR full-text search system (efts.sec.gov) provides free access to all public company filings" | API spec | Y | EXT | OK — efts.sec.gov is the full-text search endpoint, free and key-less |
| E-15 | p.64 E4.2 | "Alpha Vantage: Free tier provides 25 requests per day" | rate limit | Y | EXT | OK — alphavantage.co states 25 requests/day |
| E-16 | p.64 E4.2 | "Financial Modeling Prep (FMP): Free tier provides 250 requests per day" | rate limit | Y | EXT | OK — 250/day confirmed |
| **E-17** | **p.64 E4.2** | **FMP free tier "Covers financial statements, ratios, earnings transcripts, and company profiles"** | **API spec** | **Y** | **LIVE** | **ERROR → E6** — `/stable/earning-call-transcript` returns HTTP 402 "Restricted Endpoint" on the free plan |
| E-18 | p.64 E4.2 | "yfinance … No rate limit documentation but aggressive scraping may result in IP blocking" | API spec | Y | EXT | OK — unofficial wrapper, no published limits |
| E-19 | p.64 E4.3 | "Tavily … Free tier: 1,000 searches per month" | rate limit | Y | LIVE | IMPRECISE (R8) — the free "Researcher" plan grants 1,000 *credits* per month; a search costs one or more credits |
| E-20 | p.64 E4.3 | "SerpAPI: Free tier: 100 searches per month" | rate limit | Y | EXT | OK — SerpAPI's free plan is 100 searches/month |
| E-21 | p.64 E4.3 | "NewsAPI.org: Free tier: 100 requests per day … limited to articles from the past month" | rate limit | Y | EXT | OK — newsapi.org Developer plan states 100 requests/day and a one-month window |
| E-22 | p.65 E5.1 | `requirements.txt` minimum pins (langchain>=0.2.0, langgraph>=0.1.0, chromadb>=0.4.0, pydantic>=2.0.0, …) | version | Y | EXT | OK as *minimums*, but two major versions stale for LangChain/LangGraph and one for Chroma; superseded by ADR-010 |
| E-23 | p.65 E5.2 | Miro, Excalidraw, Notion, draw.io free tiers | pricing | Y | EXT | IMPRECISE — not load-bearing |
| E-24 | p.65–66 E5.3 | AI assistance policy: understand your code, validate output, cite tools used | instruction | N | – | N/A — honoured in README |

## Part F and appendix

| Claim ID | Loc. | Verbatim claim (≤25 words) | Category | Verify | Method | Status |
|---|---|---|---|---|---|---|
| F-01 | p.67 F | "1000-point rubric covering seven dimensions: Problem Understanding, Solution Quality, Research & Analysis, Presentation & Clarity, Innovation & Creativity, Feasibility & Practicality and CV alignment" | internal count | Y | INT | OK — exactly seven dimensions listed |
| APP-01 | p.69 | "10-K Filing: The annual report filed by publicly traded companies with the SEC. Contains audited financial statements" | regulatory | Y | EXT | OK |
| APP-02 | p.69 | "10-Q Filing: The quarterly report … Contains unaudited financial statements" | regulatory | Y | EXT | OK — 10-Q financials are reviewed, not audited |
| APP-03 | p.69 | "8-K Filing: A current report … to announce material events" | regulatory | Y | EXT | OK |
| APP-04 | p.69 | "DEF 14A (Proxy Statement): Filed before the annual shareholder meeting" | regulatory | Y | EXT | OK |
| APP-05 | p.69 | "EBITDA: Earnings Before Interest, Taxes, Depreciation, and Amortization. EBITDA Margin = EBITDA / Revenue" | formula | Y | EXT | OK |
| APP-06 | p.69 | "Free Cash Flow (FCF) … Calculated as Operating Cash Flow minus Capital Expenditures" | formula | Y | EXT | OK — standard simple FCF definition |
| APP-07 | p.69 | "P/E Ratio … ratio of a company's stock price to its earnings per share" | formula | Y | EXT | OK |
| APP-08 | p.70 | "ROE (Return on Equity): Net Income divided by Shareholders' Equity" | formula | Y | EXT | OK |
| APP-09 | p.70 | "DCF … expected future cash flows, discounted back to present value using a discount rate (typically WACC)" | formula | Y | EXT | OK |
| APP-10 | p.70 | "Market Capitalization … Calculated as Share Price multiplied by Total Shares Outstanding" | formula | Y | EXT | OK |
| APP-11 | p.70 | "Basis Points (bps): One hundredth of one percentage point (0.01%). … 100 basis points = 1 percentage point." | formula | Y | EXT | OK — both statements correct and mutually consistent |
| APP-12 | p.70 | "SEBI … equivalent to the SEC in the United States" | regulatory | Y | EXT | OK |
| APP-13 | p.70 | "EDGAR: Electronic Data Gathering, Analysis, and Retrieval" | definition | Y | EXT | OK — the SEC's own expansion of the acronym |
| APP-14 | p.70 | "League Tables: Rankings of investment banks by market share … Published by providers like Dealogic and Refinitiv" | definition | Y | EXT | OK |

---

## Ledger summary

Counts below are computed by `scripts/check_ledger.py`, which fails if they disagree with the rows
actually present — so this table cannot quietly go stale.

| Status | Rows |
|---|---|
| OK | 98 |
| N/A | 20 |
| IMPRECISE | 13 |
| CANDIDATE | 10 |
| ERROR | 9 |
| UNVERIFIED | 0 |
| Total | 150 |

The nine `ERROR` rows cover **seven distinct errors**: A-47 and A-48 are two halves of one wrong
sentence (E3), and B-06 and B-07 are two instances of one defect (E7).

Rows requiring verification (`Y`): 130. Unresolved (a `Y` row with no status): **0**.

Nothing was left `UNVERIFIED`, so no rows were added to `docs/TECHNICAL_DEBT.md` for unreachable
sources. Ten `CANDIDATE` rows map to the ten residual candidates in `ERROR_LOG.md`; the thirteen
`IMPRECISE` rows are loose but defensible statements with no implementation impact, kept in the
ledger so a later reader can see they were considered rather than missed.
