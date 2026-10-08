# Episodic memory

`memory/episodic.py` (P20; PRD §25; Blueprint §7; MEM-003). The third memory layer: **process experience**. Semantic memory ([memory_service.md](memory_service.md)) answers "what do we know about X"; this layer answers "how did we research things like this, and what broke". Different object (a procedure, not a fact), different key (a query signature, not content), different consumer (the planner, P23), different test of correctness (utility, not truth). It is a SQLite file of its own.

```text
run ends ──record_episode(Episode)──┐
trace ─────record_calls(session, calls)──► EpisodicStore ──► lessons (rule-derived, support + episode ids)
breaker trip / fallback ─record_event──┘        │
                                                └─ strategy_hints(profile) ─► order_candidates / budget_multiplier ─► planner
```

## Files

| File | Role |
|---|---|
| `memory/episodic.py` | `EpisodicStore`: episodes, notable events, lessons (SQLite); `record_*`, `strategy_hints`, `similar_episodes` |
| `memory/episodic_lessons.py` | the lesson rules and the generalisation, pure functions over stored trace facts |
| `memory/episodic_hints.py` | ranking, signature similarity, and the planner-facing `order_candidates` / `budget_multiplier` |
| `memory/episodic_trace.py` | per-tool outcomes and notable events from `ToolCallRecord`s |
| `memory/episodic_models.py`, `episodic_policy.py` + `config/episodic.yaml` | `Lesson`, `RankedHint`, `NotableEvent`; thresholds as reviewed data |

The `Episode`, `EpisodeOutcome`, `QuerySignature` and `Hint` models are P04's (`ara/models/memory.py`), unchanged.

## Writing

* `record_episode(episode)` at the end of a run. The signature (type, entity kinds, entity count, complexity, time window) is stored in exact columns and, when an embedder is configured, as an embedding of `signature_text`. Recording the same `episode_id` again **replaces** it, so a retried write cannot double a lesson's support.
* `record_event(event)` / `record_calls(session_id, calls)` the moment something notable happens: a breaker trip, a fallback success, an exhausted budget. Events are persisted immediately, deduplicated, and counted by the next episode's lessons.
* `outcomes_from_calls(calls)` builds the per-tool `EpisodeOutcome`s from the trace. A call is a *success* (`ok`/`partial` from its own route), a *fallback* (a fallback source served it) or a *failure* (`error`); the three never overlap.

Nothing is deleted: episodes are kept, compacted lessons are flagged and hidden, not removed.

## Lessons: rules over trace facts

Lessons are derived **only** by the three rules below, from stored episodes and events. No model writes a lesson (phrasing by a model is not implemented, TD-107), so a lesson cannot say anything the trace does not. Each lesson stores its `facts` (the numbers the rule used), its `support_count` and the `episode_ids` that support it. Writing an episode re-derives the lessons of its query type from all stored episodes of that type, so the result depends only on the stored episodes.

| Rule | Fires when (per query type; thresholds in `config/episodic.yaml`) | Planner effect |
|---|---|---|
| `avoid_first` | a tool's primary route **let a run down** (a call failed, needed a fallback, or its breaker tripped) in at least 50 % of at least 3 runs that used it, and in at least 2 | ask a fallback source first (tool is ordered last) |
| `prefer_early` | at least 2 scored runs used the tool, their mean quality is at least 75 and at least 10 points above the runs that did not use it (at least 1 such run) | order the tool earlier; the evidence includes the mean position it held |
| `raise_budget` | runs of the type average at least 2 failed-or-fallback calls over at least 3 runs | multiply the call budget (1.5) |

Example text (from the trace): *"In 4 earnings runs that used earnings_transcript the quality score averaged 86.5, against 62.0 in 2 runs that did not; it ran at position 3.0 on average. Run it earlier."* A pattern seen in a single run, or with nothing to compare against (a tool used in every run), is not a lesson.

## Compaction

When the store holds at least `after_episodes` (20) episodes, the same rule on the same tool in at least 2 query types is generalised into one **derived** lesson (`derived=True`, `query_type='*'`): support is the sum, the episode ids the union, the facts list the types. The per-type originals stay in the store, flagged `compacted_into`, and are no longer returned as hints (so support is not counted twice). The derived lessons and flags are rebuilt from the per-type lessons on every write, so they are released again if the pattern ends in one of the types.

## Reading: `strategy_hints(profile)`

Returns `RankedHint`s for the lessons of the request's query type plus the derived ones. Each carries the plain `Hint` (text, `derived`, `support_count`, `source_episode_ids` - what the state's `strategy_hints` holds), the `action`, the `tool`, and the three terms of its rank:

* **support** - `min(1, support / 5)`;
* **similarity** - of the request's signature to the best of the lesson's supporting episodes: structural (type, entity-kind overlap, complexity and entity-count closeness, time window), blended 50/50 with the cosine of the signature embeddings when an embedder is configured and both sides have a vector from the same model; without one it is structural only;
* **recency** - `0.5 ** (age / 90 days)` from the newest supporting episode.

`score = 0.4 support + 0.4 similarity + 0.2 recency`. `similar_episodes(signature)` applies the query type as an exact filter and ranks the runs the same way.

The planner applies hints with two pure functions (no store behind them):

* `order_candidates(tools, hints)` - `prefer_early` tools first (best-ranked first), `avoid_first` tools last, the rest in their original order between them; a tool with both hints is demoted (a route that keeps failing cannot give the guidance). Returns the order, what moved, and the hint ids applied.
* `budget_multiplier(hints, 1.5)` - the factor for the call budget if a `raise_budget` hint is present.

`tests/integration/test_episodic_planner.py` shows the effect through a planner stub: with no episodes the candidate order stands; after seeded episodes in which transcripts coincided with the best scores, `earnings_transcript` moves from third to first, the other tools keep their relative order, a different query type is unaffected, and an unreliable source is asked last with a larger budget.

## Limits

See TD-106 to TD-109: thresholds are policy defaults; a lesson shows co-occurrence with quality, not cause; no model phrasing; nothing writes an episode or asks for hints in a run yet (P23, P24, P32).
