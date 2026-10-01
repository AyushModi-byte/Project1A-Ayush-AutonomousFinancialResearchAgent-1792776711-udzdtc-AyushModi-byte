# Technical Debt & Issues Register

Track: technical debt, temporary implementations, TODOs, known limitations, API limitations, performance bottlenecks, deferred improvements. **No TODO may exist in code without a row here** (final audit reconciles `grep TODO|FIXME` with this file).

| ID | Type | Description | Introduced in | Planned resolution (prompt) | Status | Notes |
|---|---|---|---|---|---|---|
| TD-001 | Placeholder | LLM adapter retry is a protocol stub until real policy exists | P02 | P33 | OPEN | |
| TD-002 | Placeholder | Registry retry/breaker/fallback are hooks until implemented | P05 | P33–P35 | OPEN | |
| TD-003 | Placeholder | Graph synthesis/verification nodes are explicit not-implemented pass-throughs | P25 | P30, P31 | OPEN | |
| TD-004 | Limitation | Free-tier quotas may block full live runs of all challenges in one day | P02 | P42–P49 (schedule runs) | OPEN | |
| TD-005 | Limitation | Gold benchmark summaries must be authored by the user | P41 | user | OPEN | |
| TD-006 | DEFERRED | Blueprint §13 module files (e.g. `agent/core.py`, `tools/sec_edgar.py`), the required root tests `tests/test_{tools,memory,agent,synthesis}.py`, `.env.example`, `results/challenge_*.md` and `architecture_diagram.*` are not created in P01. Each is created by the prompt that implements it, so no empty placeholder modules exist. P01 creates only the package/directory tree. | P01 | P02–P54 per module; P56 audit verifies tree | OPEN | Tests go in `tests/unit/` etc. until the required root files exist |
| TD-007 | TEMP | `.zetheta-project.json` holds `[Your ...]` placeholders and the source D4 `tech_stack` verbatim ("OpenAI/Anthropic API", "Pinecone/Weaviate/Chroma"). The user must fill in identity fields and `tech_stack` should reflect the real stack (free LLM providers per ADR-002, Chroma per ADR-003). D4 values such as `duration_days` are not yet error-audited. | P01 | P03 (audit D4 values), P57 (user fills) | OPEN | USER ACTION |
| TD-008 | LIMITATION | Windows dev setup needs GNU Make (`winget install ezwinports.make`); `make live` uses POSIX `VAR=1 cmd` syntax, which needs `sh` on PATH (Git for Windows provides it). | P01 | – | OPEN | Documented in README |
| TD-009 | LIMITATION | pytest-socket allows loopback (127.0.0.1/::1) so asyncio works on Windows (ADR-013); only non-loopback traffic is blocked. | P01 | – | ACCEPTED | |

Types: TEMP · TODO · LIMITATION · API · PERF · DEFERRED · PLACEHOLDER
