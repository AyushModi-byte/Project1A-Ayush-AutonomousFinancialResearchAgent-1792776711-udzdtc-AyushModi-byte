# Graceful degradation (P36)

When a section cannot be completed the report says **which section, why, what was tried, what it
costs, and what the reader can do** - and writes nothing in it (PRD §54; source A4.3).
`agent/degradation.py` builds that account from what the run recorded; the texts are data in
`config/degradation.yaml`.

## What it reads

The gap checker's coverage flag per section, the plan, every step's status and run, every tool call
with its error kind, the circuit states, and the notes already recorded. It applies once, at the end
of the synthesizer node, and publishes a `DegradationReport` as `state["degradation"]`. The state's
`degradation_notes` stays the raw event log; the report's `notes` is what the report shows (the
generic notes the protocol replaces are left out of it, never deleted from the log).

## What a gap is called

First match wins, from the recorded facts:

| gap type | when |
|---|---|
| `not_planned` | no step targeted the section and no call can be attributed to it |
| `dependency` | every step for it was skipped because a step it needed did not finish |
| `budget_stopped` | a step for it was cut off by the run budget |
| `no_tool_called` | steps ran without calling a tool |
| `no_data_found` | a call answered but the section got nothing usable |
| `circuit_open` | every failure was an open circuit (or the tools' circuits are open) |
| `quota_exhausted` | every failure was a spent allowance or a rate limit |
| `tool_unavailable` | every failure was a key, plan or configuration refusal |
| `all_tools_failed` | every call failed (outage, timeout, malformed) |
| `partial_data` | the section has some evidence, not all (flag stays `partial`) |
| `nothing_gathered` | the executive summary of a run that gathered no evidence at all |

A replan can remove a step after it ran. Its calls are then attributed to a section through the
producer table (`config/planning.yaml`), so "the tools tried" does not vanish with the step.

## What is produced

* **A note per incomplete section** (`DegradationNote`): the section, the cause from the configured
  text, `tried` (each tool and how it ended: `financial_data_api: failed (outage)`), the impact, a
  suggestion (the configured one plus, for each failed tool, a place a person can look - SEC EDGAR,
  the investor-relations page; never data the system supplies) and a non-positive confidence
  deduction.
* **Completeness flags:** `missing` becomes `disclosed_gap`; `partial` stays; the renderer's own
  sections (Data Limitations, Sources, Confidence & Verification) are never gaps.
* **A banner** for every incomplete section, shown at the top of it, and an **executive-summary
  caveat** when a *critical* section (company overview, financial analysis, key developments, risk
  assessment) is incomplete.
* **A confidence deduction** for the report: the sum of the sections', capped at -0.50.
* **`gap_sections`** (sections with no content) and the **`drafter_rule`** text.

With no evidence at all, a required section the gap checker never judged (the report step composes
it) is a gap too, and so is the executive summary: a summary of nothing would be invention. Scope &
Assumptions and Research Methodology are written from the run's own assumptions and are never gaps.

## Not writing claims for a gap

Two layers. The **drafter** (P37) must carry `drafter_rule`: no figure, no statement of fact, no
estimate for a gap section; at most one UNCERTAINTY statement that it could not be completed.
The **verifier** enforces it whatever the draft says: `verification/gaps.py` raises a blocking
finding (`gap_section`) for any claim assigned to a gap section other than an UNCERTAINTY statement,
and the claim is removed. There is nothing to correct it against.

## In the report

`report_generator` takes `banners` (section to line) and shows each at the top of its section; the
caveat is the executive summary's banner. `partial_report_args(report, template=..., title=...)`
builds the arguments for a report with nothing it may state: every required section renders as
`Not completed` with its note, and Data Limitations lists every degradation with its suggested
action. The run summary prints the report's notes.

## The seeded acceptance run

`config/faults.yaml` has an `all_down` profile (probability 1.0, `server_error`, seed 36).
`tests/unit/test_degradation_e2e.py` runs the whole graph under it: the run finishes having fetched
nothing, the report names company overview, financial analysis and key developments as gaps with the
tools tried, carries the caveat and banners, lists the degradations, states no figure and no
citation, and the verifier removes a claim written for a gap section.

## Limits, stated

* The deductions, the critical sections and the alternatives are policy defaults (TD-191).
* The drafter and reporter are placeholders until P37: nothing yet reads `drafter_rule` or builds
  the final report from the object (TD-192).
* Composed sections are judged gaps only when the run has no evidence at all (TD-192); attribution
  after a replan is by tool (TD-193).
