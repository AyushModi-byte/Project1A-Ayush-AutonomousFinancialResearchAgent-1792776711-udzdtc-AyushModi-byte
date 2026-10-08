"""Rule-based lesson extraction from stored episodes and events (PRD §25; ADR-069).

Pure functions: stored trace facts in, lessons out. Nothing here calls a model, and every number in
a lesson's text is one the rule computed from the episodes it cites. A lesson needs a minimum of
support (:class:`~memory.episodic_policy.LessonPolicy`); a pattern seen once is not a lesson.

Rules (per query type):

* ``avoid_first`` - a tool's primary route failed in a run (a call failed, needed a fallback, or its
  breaker tripped) in at least ``unreliable_rate`` of the runs that used it: ask a fallback first.
* ``prefer_early`` - runs that used a tool scored at least ``high_quality`` and beat the runs that
  did not by ``quality_delta`` points: put it earlier. The mean position the tool held in the good
  runs is part of the evidence.
* ``raise_budget`` - runs of the type average at least ``hard_type_trouble_per_run`` failed or
  fallback calls: allow more calls.

Generalisation (:func:`generalise`) merges the same rule on the same tool across query types.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Mapping, Sequence
from statistics import fmean

from ara.models.memory import Episode, EpisodeOutcome
from memory.episodic_models import ANY_TYPE, Lesson, LessonAction
from memory.episodic_policy import CompactionPolicy, LessonPolicy

__all__ = ["extract_lessons", "generalise", "lesson_id", "primary_failed"]

#: ``session_id -> tool -> event kinds`` recorded for the session.
EventIndex = Mapping[str, Mapping[str, frozenset[str]]]


def lesson_id(rule: str, tool: str | None, query_type: str) -> str:
    """Return a stable id (<= 40 chars) for a rule on a tool in a query type."""
    digest = hashlib.sha1(f"{rule}|{tool}|{query_type}".encode(), usedforsecurity=False)
    return f"L-{digest.hexdigest()[:12]}"


def _outcome(episode: Episode, tool: str) -> EpisodeOutcome | None:
    return next((o for o in episode.outcomes if o.tool == tool), None)


def primary_failed(episode: Episode, tool: str, events: EventIndex) -> bool:
    """Return True when the tool's primary route let this run down."""
    out = _outcome(episode, tool)
    tripped = bool(events.get(episode.session_id, {}).get(tool, frozenset()) & {"breaker_trip"})
    return tripped or (out is not None and (out.failures > 0 or out.fallbacks_used > 0))


def _latest(episodes: Sequence[Episode]) -> Episode:
    return max(episodes, key=lambda e: e.recorded_at)


def _make(
    rule: LessonAction,
    tool: str | None,
    query_type: str,
    text: str,
    facts: dict[str, float | int | str],
    support: Sequence[Episode],
) -> Lesson:
    return Lesson(
        lesson_id=lesson_id(rule, tool, query_type),
        rule=rule,
        tool=tool,
        query_type=query_type,
        text=text,
        facts=facts,
        support_count=len(support),
        episode_ids=tuple(sorted(e.episode_id for e in support)),
        last_episode_at=_latest(support).recorded_at,
    )


def _unreliable(
    episodes: Sequence[Episode], qt: str, events: EventIndex, p: LessonPolicy
) -> list[Lesson]:
    tools = sorted({o.tool for e in episodes for o in e.outcomes if o.calls > 0})
    out: list[Lesson] = []
    for tool in tools:
        users = [e for e in episodes if (o := _outcome(e, tool)) is not None and o.calls > 0]
        failed = [e for e in users if primary_failed(e, tool, events)]
        if (
            len(users) >= p.min_runs
            and len(failed) >= p.min_support
            and len(failed) / len(users) >= p.unreliable_rate
        ):
            text = (
                f"{tool} failed or needed a fallback in {len(failed)} of {len(users)} {qt} runs; "
                "ask a fallback source first."
            )
            facts: dict[str, float | int | str] = {
                "runs_using": len(users),
                "runs_failed": len(failed),
                "failure_rate": round(len(failed) / len(users), 3),
            }
            out.append(_make("avoid_first", tool, qt, text, facts, failed))
    return out


def _position(episode: Episode, tool: str) -> int | None:
    return episode.tool_sequence.index(tool) + 1 if tool in episode.tool_sequence else None


def _valuable(episodes: Sequence[Episode], qt: str, p: LessonPolicy) -> list[Lesson]:
    scored = [e for e in episodes if e.quality_score is not None]
    tools = sorted({t for e in scored for t in e.tool_sequence})
    out: list[Lesson] = []
    for tool in tools:
        with_tool = [e for e in scored if tool in e.tool_sequence]
        without = [e for e in scored if tool not in e.tool_sequence]
        if len(with_tool) < max(p.min_with, p.min_support) or len(without) < p.min_without:
            continue
        mean_with = fmean(e.quality_score or 0.0 for e in with_tool)
        mean_without = fmean(e.quality_score or 0.0 for e in without)
        if mean_with < p.high_quality or mean_with - mean_without < p.quality_delta:
            continue
        positions = [pos for e in with_tool if (pos := _position(e, tool)) is not None]
        mean_pos = fmean(positions)
        text = (
            f"In {len(with_tool)} {qt} runs that used {tool} the quality score averaged "
            f"{mean_with:.1f}, against {mean_without:.1f} in {len(without)} runs that did not; "
            f"it ran at position {mean_pos:.1f} on average. Run it earlier."
        )
        facts: dict[str, float | int | str] = {
            "mean_quality_with": round(mean_with, 2),
            "mean_quality_without": round(mean_without, 2),
            "runs_with": len(with_tool),
            "runs_without": len(without),
            "mean_position": round(mean_pos, 2),
        }
        out.append(_make("prefer_early", tool, qt, text, facts, with_tool))
    return out


def _hard(episodes: Sequence[Episode], qt: str, p: LessonPolicy) -> list[Lesson]:
    if len(episodes) < p.min_runs:
        return []
    trouble = [sum(o.failures + o.fallbacks_used for o in e.outcomes) for e in episodes]
    mean = fmean(trouble)
    if mean < p.hard_type_trouble_per_run:
        return []
    text = (
        f"{qt} runs average {mean:.1f} failed or fallback calls over {len(episodes)} runs; "
        "allow a larger call budget."
    )
    facts: dict[str, float | int | str] = {
        "mean_trouble_calls": round(mean, 2),
        "runs": len(episodes),
    }
    return [_make("raise_budget", None, qt, text, facts, episodes)]


def extract_lessons(
    episodes: Sequence[Episode], query_type: str, events: EventIndex, policy: LessonPolicy
) -> list[Lesson]:
    """Derive the lessons the stored runs of one query type support."""
    runs = [e for e in episodes if e.query_signature.query_type == query_type]
    if not runs:
        return []
    return [
        *_unreliable(runs, query_type, events, policy),
        *_valuable(runs, query_type, policy),
        *_hard(runs, query_type, policy),
    ]


def generalise(lessons: Sequence[Lesson], policy: CompactionPolicy) -> list[Lesson]:
    """Merge the same rule on the same tool across query types into derived lessons.

    Only per-type (non-derived) lessons are merged. Support is summed; the episode ids are the
    union; the facts list the types merged. Returned lessons have ``derived=True`` and
    ``query_type='*'``; the caller flags the originals as compacted.
    """
    groups: dict[tuple[LessonAction, str | None], list[Lesson]] = defaultdict(list)
    for lesson in lessons:
        if not lesson.derived:
            groups[(lesson.rule, lesson.tool)].append(lesson)
    out: list[Lesson] = []
    for (rule, tool), members in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
        types = sorted({m.query_type for m in members})
        if len(types) < policy.min_types:
            continue
        ids = tuple(sorted({i for m in members for i in m.episode_ids}))
        support = sum(m.support_count for m in members)
        subject = tool or "the call budget"
        text = (
            f"Across {len(types)} query types ({', '.join(types)}) the {rule.replace('_', ' ')} "
            f"pattern for {subject} held in {support} runs: " + members[0].text
        )
        out.append(
            Lesson(
                lesson_id=lesson_id(rule, tool, ANY_TYPE),
                rule=rule,
                tool=tool,
                query_type=ANY_TYPE,
                text=text[:500],
                facts={"types": ",".join(types), "merged_lessons": len(members)},
                support_count=support,
                episode_ids=ids,
                derived=True,
                last_episode_at=max(m.last_episode_at for m in members),
            )
        )
    return out
