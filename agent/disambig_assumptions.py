"""Assumptions, the clarifying question, and the "Scope & Assumptions" rendering (P22; PRD §15).

Every assumption carries what was chosen, what was *not* chosen, and why, so the reader sees the
fork and not only the branch taken. Two things are never assumed away: an unidentified company
(its handling is an edge-case policy, not a default) and the audience when the stakeholder is known.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from agent.disambig_config import AssumptionSpec, DefaultsConfig, ReadingSpec
from agent.disambig_models import DecisionRecord
from ara.models.planning import Assumption, Interpretation, Request

__all__ = [
    "build_question",
    "generic_assumptions",
    "number_assumptions",
    "parse_answer",
    "reading_assumption",
    "render_scope_and_assumptions",
    "spec_assumptions",
]

#: Missing dimensions with a generic default; the others have their own mechanism.
_GENERIC = ("time_window", "metric_focus", "geography")


def number_assumptions(items: Sequence[Assumption]) -> tuple[Assumption, ...]:
    """Give each assumption a unique id in order: ``A1-time_window``, ``A2-metric_focus`` ..."""
    return tuple(
        a.model_copy(update={"assumption_id": f"A{i}-{a.dimension}"[:40]})
        for i, a in enumerate(items, start=1)
    )


def spec_assumptions(specs: Sequence[AssumptionSpec]) -> list[Assumption]:
    """Build assumptions from a pack's specs."""
    return [
        Assumption(
            assumption_id="A0",
            dimension=s.dimension,
            chosen=s.chosen,
            alternatives=s.alternatives,
            rationale=s.rationale,
            confidence=s.confidence,
        )
        for s in specs
    ]


def reading_assumption(
    chosen: ReadingSpec, others: Sequence[ReadingSpec], *, dimension: str
) -> Assumption:
    """The assumption "we took this reading" (the user's pick, or the rule's default)."""
    companies = f" ({', '.join(chosen.companies)})" if chosen.companies else ""
    return Assumption(
        assumption_id="A0",
        dimension=dimension,
        chosen=f"{chosen.label}{companies}",
        alternatives=tuple(o.label for o in others),
        rationale=chosen.note,
        confidence=round(chosen.probability, 2),
    )


def generic_assumptions(
    missing: Sequence[str],
    covered: set[str],
    defaults: DefaultsConfig,
    request: Request,
) -> list[Assumption]:
    """Default assumptions for missing dimensions no pack already covered.

    The audience is assumed only when the request names no stakeholder.
    """
    out: list[Assumption] = []
    wanted = [d for d in _GENERIC if d in missing and d not in covered]
    if request.stakeholder is None and "audience" not in covered:
        wanted.append("audience")
    for dimension in wanted:
        spec = defaults.dimension_defaults[dimension]
        out.append(
            Assumption(
                assumption_id="A0",
                dimension=dimension,
                chosen=spec.chosen,
                alternatives=spec.alternatives,
                rationale=spec.rationale,
                confidence=spec.confidence,
            )
        )
    return out


# ---------------------------------------------------------------------------- the question
def build_question(
    readings: Sequence[Interpretation], max_options: int
) -> tuple[str, tuple[str, ...]]:
    """Return the single clarifying question and its option labels (likeliest first).

    One question, a handful of options, a stated default: the user can answer with a number, say
    something else, or ignore it and the run proceeds on option 1.
    """
    ranked = sorted(readings, key=lambda r: -r.probability)[:max_options]
    options = tuple(r.label for r in ranked)
    lines = [f"  {i}. {label}" for i, label in enumerate(options, start=1)]
    question = (
        "Your request could mean several different things. Which did you mean?\n"
        + "\n".join(lines)
        + "\nReply with a number, or describe what you meant. If you would rather not choose, "
        f"I will proceed with option 1 ({options[0]}) and say so in the report."
    )
    return question, options


def parse_answer(answer: str, options: Sequence[str]) -> int | None:
    """Return the zero-based option an answer picks, or None when it picks none.

    Accepts a number ("2", "option 2"), or text that contains exactly one option's label.
    """
    text = answer.strip().lower()
    number = re.fullmatch(r"(?:option\s*)?#?(\d+)\.?", text)
    if number:
        index = int(number.group(1)) - 1
        return index if 0 <= index < len(options) else None
    hits = [i for i, label in enumerate(options) if label.lower() in text]
    return hits[0] if len(hits) == 1 else None


# ---------------------------------------------------------------------------- rendering
def render_scope_and_assumptions(record: DecisionRecord) -> str:
    """Render the report's "Scope & Assumptions" section body (markdown).

    Includes the assumptions with their alternatives, the edge-case disclosures, any verified
    historical context, and the confidence ceiling. Nothing here is a claim about the subject; it
    is a statement of how the request was read.
    """
    out: list[str] = []
    if record.assumptions:
        out.append("**Assumptions.** The request left the following open; these were assumed:")
        for a in record.assumptions:
            alts = "; ".join(a.alternatives) if a.alternatives else "none listed"
            out.append(
                f"- **{a.dimension.replace('_', ' ').capitalize()}:** {a.chosen}. "
                f"_Not chosen:_ {alts}. _Why:_ {a.rationale} _(confidence {a.confidence:.0%})_"
            )
    elif record.report.decision == "unambiguous":
        out.append("The request was specific; no scope assumptions were needed.")
    if record.clarification is not None and record.clarification.answer:
        out.append(
            f"**Clarification.** Asked once; the answer was: {record.clarification.answer!r}."
        )
    elif record.would_have_asked:
        out.append(
            "**Clarification not asked.** The request was ambiguous enough to ask about; it was "
            "answered on the stated assumptions because no question could be put to the user."
        )
    for note in record.policy_notes:
        out.append(f"**{note.kind.value.replace('_', ' ').capitalize()}:** {note.disclosure}")
    if record.history:
        out.append("**Historical context (verified facts only):** " + " ".join(record.history))
    if record.history_unverified:
        out.append(f"**Historical context not verified:** {record.history_unverified}")
    if record.confidence_cap is not None:
        out.append(
            f"**Confidence ceiling:** {record.confidence_cap:.0%}, because of the limits above."
        )
    return "\n".join(out)
