# Technical Debt & Issues Register

Track: technical debt, temporary implementations, TODOs, known limitations, API limitations, performance bottlenecks, deferred improvements. **No TODO may exist in code without a row here** (final audit reconciles `grep TODO|FIXME` with this file).

| ID | Type | Description | Introduced in | Planned resolution (prompt) | Status | Notes |
|---|---|---|---|---|---|---|
| TD-001 | Placeholder | LLM adapter retry is a protocol stub until real policy exists | P02 | P33 | OPEN | |
| TD-002 | Placeholder | Registry retry/breaker/fallback are hooks until implemented | P05 | P33–P35 | OPEN | |
| TD-003 | Placeholder | Graph synthesis/verification nodes are explicit not-implemented pass-throughs | P25 | P30, P31 | OPEN | |
| TD-004 | Limitation | Free-tier quotas may block full live runs of all challenges in one day | P02 | P42–P49 (schedule runs) | OPEN | |
| TD-005 | Limitation | Gold benchmark summaries must be authored by the user | P41 | user | OPEN | |

Types: TEMP · TODO · LIMITATION · API · PERF · DEFERRED · PLACEHOLDER
