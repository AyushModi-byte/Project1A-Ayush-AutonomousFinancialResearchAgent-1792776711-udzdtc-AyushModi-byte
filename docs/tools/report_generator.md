# Tool T10 — `report_generator`

Renders a research report as markdown from **verified, structured sections**, with tagged statements, inline `[E#]` citations, a bibliography, tables, deterministic charts, and the three sections that describe the run itself. Implemented in P17. It **never invents content**: it lays out what it is given, refuses what is ungrounded, and discloses what is missing.

| Field | Value |
|---|---|
| **Purpose** | Template-driven rendering of verified sections (PRD §44-45; Blueprint §6 T10). |
| **Use when** | Last, after synthesis and verification. The full pipeline (P37) calls it once per report; a corrected draft is re-rendered with `version` + 1. |
| **Do not use for** | Producing content, researching, or fixing a draft: it raises rather than repairs. |
| **Modules** | `tools/report_generator.py` (tool, length control), `report_assemble.py` (one render pass), `report_render.py` (grounding gate, block markdown), `report_auto.py` (run-derived sections), `report_charts.py`, `report_config.py`, `report_models.py`. AST: `ara/models/report_blocks.py`, `ara/models/report.py`. |
| **Config** | `config/report.yaml` (words per page, truncation floor, disclaimer, headings, chart style); `tools/templates/*.yaml` (see [../report_templates.md](../report_templates.md)). |
| **Timeout / cache** | 30 s; never cached (`report_render: null`). |
| **Quota** | None (local). |
| **Fallbacks** | A chart that cannot be drawn becomes a table, disclosed in `warnings`. No other tool in the chain. |
| **Dependency** | `matplotlib` (`Figure` + Agg only: no pyplot state, no display). |

## The AST

`ReportDoc` → `ReportSectionNode` (`section`, `heading`, `blocks`, `claim_ids`, `coverage`, `body_markdown`) → blocks → `Statement`.

| Block | Content | Must cite |
|---|---|---|
| `ParagraphBlock` | `statements[]` | each statement, by its kind |
| `CalloutBlock` | `level` (`key_finding` / `warning` / `note`), `statements[]` | each statement |
| `TableBlock` | `title`, `columns`, `rows`, `note` | the table (`evidence_ids` / `calc_ids`) |
| `ChartBlock` | `ChartSpec` (`bar` / `line`, labels, series, y label) | the chart |

Every block has a `priority` 1-5 (default 3; charts 4). `Statement` = `text`, `kind` (FACT / CALCULATION / INTERPRETATION / UNCERTAINTY), `evidence_ids`, `calc_ids`, `confidence`, `assumptions`, `claim_id`. Grounding is *not* enforced when a statement is constructed (a draft may have gaps while it is verified); it is enforced at render.

## Input (`ReportGeneratorArgs`)

`template` (id), `title`, `sections[]` (`{section, blocks[], partial}`), `sources[]` (the bibliography: `Citation` per evidence id). Source A2.2 shows `sections` as an object; here it is a list keyed by `section`, the same information without invented keys. Run state, which the renderer needs for the sections it writes: `calculations[]` (`CalcRecord`), `degradations[]` (`DegradationNote`), `verification[]` (`VerifResult`). Optional: `target_pages` (overrides the template maximum), `report_id`, `version`.

## What the renderer refuses (`ReportRenderError`, every violation listed)

A report is **not rendered** if any of these holds (checked before anything is written):

| Rule | Why |
|---|---|
| a FACT with no `evidence_ids` | an unsourced assertion is not a fact |
| a CALCULATION with no `calc_ids` | the number must come from the engine |
| an INTERPRETATION with neither evidence nor calculation (premises) | interpretations are kept only if their premises are cited |
| an INTERPRETATION in the **outlook** section with no `assumptions` | scenarios are labelled with their assumptions (CLAUDE.md §0.7) |
| an UNCERTAINTY that states a money amount or percentage with no citation | a figure needs a source even when it is doubted |
| a table or chart citing nothing | its numbers are factual claims |
| a cited evidence or calculation id that is not in `sources` / `calculations` | no invented citations (PRD §45) |
| a duplicated evidence id, marker or calc id | markers must be unambiguous |
| content supplied for Data Limitations / Sources / Confidence & Verification | those are written from run state |
| a section the template does not contain | nothing is silently dropped |
| a statement that reads as a recommendation ("we recommend that investors buy…", "investors should sell") or, in an INTERPRETATION, a price target / rating / "will reach $…" | the system gives no investment advice or price predictions (CLAUDE.md §0.7) |

The recommendation guard is a **pattern list**, not a classifier (TD-094): it catches the common phrasings and is a backstop to the drafting prompts, not a proof. Reporting a third party's rating as a cited FACT ("Broker X published a buy rating [E2]") is allowed.

## Output (`ReportGeneratorData`)

`report` (`ReportDoc` with `markdown`), `citation_map` (marker → evidence id), `calculation_map`, `chart_files` (relative to `results/`, e.g. `assets/chart-3f9a….png`), `required_sections` / `not_completed` / `coverage` (CO-1), `statements_by_kind`, `words`, `pages_estimate`, `max_pages`, `truncated`, `warnings`. Status `ok`; `partial` when a required section is `Not completed`. Provenance: one `report` entry whose tier is the weakest cited source (5 if none).

## What the markdown contains

1. Title, template line, the **disclaimer** (research output, not investment advice; from `config/report.yaml`) and the **tag legend**.
2. The sections in template order (headings from `config/report.yaml`). Statements read `text [E1][C2] _(FACT)_`; a confidence under 0.7 is shown (`_(FACT, confidence 0.40)_`); assumptions follow an interpretation. Tables carry a `Source:` line, charts a `Figure:` caption with their sources.
3. **Markers are the evidence ids**, so `E12` is always `[E12]`: it does not renumber when content moves or a block is dropped. The bibliography lists only what is cited, sorted numerically (`E2` before `E10`): marker, type, title, published, URL / accession, retrieved, tier. Calculation records follow, with formula, result, inputs' evidence and assumptions.
4. **Data Limitations**: the recorded degradation notes (cause, what was tried, impact, suggested action, confidence adjustment), sections not completed or partial, blocks omitted for length, and every UNCERTAINTY statement. With nothing recorded it says exactly that.
5. **Confidence & Verification Notes**: statement counts by kind, mean confidence, a verdict tally from `verification`, and every claim that is not simply verified. With no verification results it says every statement is an **unverified draft**.

## Missing sections (requirement 4)

A **required** section with no content is rendered `_Not completed: <cause> Tried: … Impact: … Suggested action: …_` from its `DegradationNote`; with no note it says no content was produced *and no reason was recorded*. Never filler. It is listed in `not_completed`, in Data Limitations, and as `DISCLOSED_GAP` coverage. An **optional** section with no content is simply absent. A `partial` section shows its content and the note.

## Length control (requirement 5)

Target = the template's maximum pages (or `target_pages`) × `words_per_page` (500, the prompt's heuristic). While over, the renderer drops the **lowest-priority, latest** block of priority ≥ 4 — never priority 1-3, never a section's last block — and re-renders. Each drop is named in `truncated` and Data Limitations. A chart that is dropped is never drawn. If nothing droppable is left the report stays over length and `warnings` says so; a report under the template minimum is also warned. Words are counted over the whole document including the auto sections.

## Charts

`results/assets/chart-<hash>.png`, where the hash is of the chart spec: the same spec gives the same file name and the same bytes (fixed size, dpi, palette; no embedded software version or timestamp), and an existing file is reused. Charts plot numbers the report already cites; they add none.

## Errors

`ReportRenderError` (ungrounded or ill-fitting input), `ConfigError` (unknown or invalid template / policy). Invalid arguments are rejected by the registry. Chart failures are not errors: the chart becomes a table.

## Not done (disclosed)

Page counts are a word-count heuristic, not a layout (TD-093); the recommendation guard is a pattern list (TD-094); the renderer does not verify that a cited source *supports* the sentence (that is the verifier, P31); there is no PDF/HTML output, only markdown and PNG charts (TD-095).
