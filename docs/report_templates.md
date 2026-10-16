# Report templates

Eleven templates ship in `tools/templates/<id>.yaml`. A template is data: an ordered list of sections, each `required` or optional, and a page target. The **required** list is what CO-1 (section coverage) measures; `tools/report_config.py` validates every template at load, so a typo is a `ConfigError`, not a report with a hole in it.

Rules the loader enforces: every section is one of the 14 of PRD §44; no section appears twice; sections are in PRD §44 order; **Data Limitations, Sources and Confidence & Verification Notes are in every template and required** (they are written by the renderer from run state, so a caller never supplies them); `min_pages` ≤ `max_pages`; the file name equals its `id`.

| Template | Pages (PRD §44) | Required sections (besides the three automatic ones) | Optional |
|---|---|---|---|
| `full_report` | 15-20 | all 11 content sections | - |
| `company_profile` | 3-5 | executive summary, scope, company overview, financial analysis, key developments, methodology (P37) | risk assessment |
| `earnings_analysis` | 5-7 | executive summary, scope, financial analysis, key developments, quantitative analysis | risk assessment, outlook, methodology |
| `risk_assessment` | 8-10 | executive summary, scope, risk assessment, key developments, methodology | company overview, competitive position, cross-source findings, quantitative analysis, outlook |
| `comparison` | 10-12 | executive summary, scope, company overview, financial analysis, competitive position, quantitative analysis, methodology | key developments, risk assessment, cross-source findings |
| `investigation` | 8-10 | executive summary, scope, financial analysis, key developments, **cross-source findings**, quantitative analysis, methodology | risk assessment, competitive position |
| `disambiguated_analysis` | 5-7 | executive summary, **scope & assumptions** (carries the interpretation chosen), company overview, financial analysis, key developments | risk assessment, quantitative analysis, methodology |
| `sector_thematic` | 10-15 | executive summary, scope, competitive position, financial analysis, key developments, risk assessment, cross-source findings, quantitative analysis, methodology | company overview, outlook |
| `executive_brief` | 1-2 | executive summary, key developments | risk assessment |
| `data_table` | 1-3 | scope & assumptions, quantitative analysis | - |
| `risk_alert` | 1-2 | executive summary, risk assessment, key developments | - |

The page ranges of the first eight are PRD §44's; the last three (briefs and alerts) are policy defaults of this project, not from the source document (TD-093). Which template a query uses is decided upstream (P21/P23); this tool only renders the one it is given.

The 14 sections, in order: Executive Summary · Scope & Assumptions · Company Overview · Financial Analysis · Key Developments · Risk Assessment · Competitive Position · Cross-Source Findings · Quantitative Analysis · Outlook / Scenario Analysis · Research Methodology · Data Limitations · Sources · Confidence & Verification Notes. The outlook section is the only place an INTERPRETATION must state assumptions.

Adding a template is adding a file; nothing in Python lists the templates, and a test checks that every file's required sections render with no `Not completed`.

**Run records (P37).** `report_generator` takes `run_records`, a verbatim text for Scope & Assumptions and/or Research Methodology, written by code from the run's recorded state (`agent/draft_record.py`). Such a section carries no tag and no citation because it makes no claim about the company; supplying one both as blocks and as a record, or for a section the template lacks, is refused. The drafter that fills the other sections is described in [report_pipeline.md](report_pipeline.md). The Sources section groups citations that share a document and description into one row with all their markers, and the Confidence & Verification section lists the claims the verifier removed from the draft.
