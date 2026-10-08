"""Ask-or-assume decision with disclosed assumptions (P22; PRD §15, FR-003, FR-009).

PRD §15: *ask iff ambiguity >= 0.75 AND the plausible readings diverge in the tools or entities
they need; otherwise assume*, recording every assumption. This module applies that rule with one
added guard (ADR-073): if a single reading is probable enough to be a sensible default
(``dominance``, 0.5), the system assumes it and discloses the alternatives rather than interrupting.
That guard is what makes the PRD's own worked example, "What's happening with the banks?", resolve
to *assume* on the US large-cap default set, as §15 describes.

Four things are never done here:

* a question is asked at most once - an answered or non-interactive run always assumes, so there
  is no clarification loop to deadlock (Challenge 6);
* a company is never identified by guesswork (identifiers come from the SEC table; the packs hold
  company *names*);
* no reading is invented when no pack matches - the decision is then to assume, and the record says
  that no alternatives could be enumerated;
* a number is not presented as measured: the pack probabilities are priors (TD-115).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from itertools import combinations

from agent.disambig_assumptions import (
    build_question,
    generic_assumptions,
    number_assumptions,
    parse_answer,
    reading_assumption,
    spec_assumptions,
)
from agent.disambig_config import (
    DecisionConfig,
    DefaultsConfig,
    DisambiguationConfig,
    EntityPack,
    Pack,
    ReadingSpec,
    ReferenceFacts,
)
from agent.disambig_models import DecisionRecord, Divergence
from agent.edge_models import CompanyHistory, DataGap
from agent.edge_policy import apply_edge_policies, combined_confidence_cap
from agent.entity_resolver import TickerTable, core_tokens, validate_proposal
from agent.historical_context import historical_context
from agent.query_models import AnalysisResult, ProposedEntity
from agent.text_norm import straighten_apostrophes
from ara.clock import Clock, SystemClock
from ara.models.enums import EntityKind, QueryType
from ara.models.planning import (
    AmbiguityReport,
    Assumption,
    Clarification,
    Interpretation,
    Request,
)
from ara.models.primitives import EntityRef

__all__ = ["Disambiguator"]

_KINDS = (
    ("segments", EntityKind.SEGMENT),
    ("sectors", EntityKind.SECTOR),
    ("indices", EntityKind.INDEX),
)


def _jaccard_distance(a: frozenset[str], b: frozenset[str]) -> float:
    """Return 1 - |a & b| / |a | b|, with two empty sets identical."""
    union = a | b
    return 0.0 if not union else 1.0 - len(a & b) / len(union)


class Disambiguator:
    """Decides whether to ask or assume, and builds the assumptions either way.

    Args:
        config: Thresholds, confidence caps and edge-case lists.
        defaults: The default assumption packs.
        facts: Verified historical facts.
        table: The SEC table, which resolves the company names in the packs.
        clock: Injected time source.
    """

    def __init__(
        self,
        *,
        config: DisambiguationConfig,
        defaults: DefaultsConfig,
        facts: ReferenceFacts,
        table: TickerTable,
        clock: Clock | None = None,
    ) -> None:
        self._cfg = config
        self._defaults = defaults
        self._facts = facts
        self._table = table
        self._clock = clock or SystemClock()

    # ------------------------------------------------------------------ public
    def decide(
        self,
        request: Request,
        analysis: AnalysisResult,
        *,
        prior: Clarification | None = None,
        histories: Sequence[CompanyHistory] = (),
        gaps: Sequence[DataGap] = (),
    ) -> DecisionRecord:
        """Decide ask or assume for an analysed request.

        Args:
            request: The request (its ``interactive`` flag allows a question).
            analysis: The query analysis.
            prior: A question already asked for this request; if present, the run assumes.
            histories: Filed history per company, once the profile tool has run.
            gaps: Incomplete tool results seen so far.
        """
        profile = analysis.profile
        now = self._clock.now()
        notes = apply_edge_policies(analysis, self._cfg, histories=histories, gaps=gaps)
        hist = historical_context(request.query, self._facts)
        match = self._match_pack(analysis, request.query)
        specs = match.interpretations if match else ()
        readings = [self._interpretation(s) for s in specs]
        div = self._divergence(readings)
        cfg: DecisionConfig = self._cfg.decision
        trace: list[str] = []

        ranked = sorted(specs, key=lambda s: -s.probability)
        top = ranked[0] if ranked else None
        dominant = top if top and top.probability >= cfg.dominance else None
        high = profile.ambiguity >= cfg.ask_ambiguity
        trace.append(
            f"ambiguity {profile.ambiguity:.2f} {'>=' if high else '<'} ask threshold "
            f"{cfg.ask_ambiguity:.2f}"
        )
        can_ask = high and dominant is None and div.diverge
        if match:
            trace.append(
                f"matched pack '{match.id if isinstance(match, Pack) else match.key}' "
                f"with {len(specs)} readings"
            )
            trace.append(
                f"leading reading '{top.label}' has probability {top.probability:.2f} "  # type: ignore[union-attr]
                f"({'>=' if dominant else '<'} dominance {cfg.dominance:.2f})"
            )
            trace.append(
                f"readings diverge: {'yes' if div.diverge else 'no'} (tool distance "
                f"{div.tool_distance:.2f} vs {cfg.divergence.tool_distance:.2f}, entity distance "
                f"{div.entity_distance:.2f} vs {cfg.divergence.entity_distance:.2f})"
            )
        else:
            trace.append("no pack matched, so no alternative readings could be enumerated")

        if not profile.missing_dimensions:
            trace.append("no missing dimensions: unambiguous")
            return self._record(
                request,
                analysis,
                "unambiguous",
                readings,
                div,
                trace,
                notes,
                hist,
                now,
                match=match,
                dominant=dominant,
                assumptions=[],
                plan_diverges=div.diverge,
            )

        if can_ask and request.interactive and prior is None:
            question, options = build_question(readings, cfg.max_options)
            trace.append("rule satisfied and a question is allowed: ask once")
            return self._record(
                request,
                analysis,
                "ask",
                readings,
                div,
                trace,
                notes,
                hist,
                now,
                match=match,
                dominant=None,
                assumptions=[],
                clarification=Clarification(question=question, asked_at=now),
                options=options,
                plan_diverges=True,
            )

        suppressed = can_ask
        if suppressed:
            trace.append(
                "rule satisfied but no question is allowed "
                f"({'already asked' if prior else 'non-interactive'}): assume the likeliest reading"
            )
        chosen = dominant or (top if suppressed else (top if match else None))
        trace.append(
            f"assume: {chosen.label!r}"
            if chosen
            else "assume: generic defaults per missing dimension"
        )
        assumptions = self._assumptions(request, analysis, match)
        return self._record(
            request,
            analysis,
            "assume",
            readings,
            div,
            trace,
            notes,
            hist,
            now,
            match=match,
            dominant=dominant,
            assumptions=assumptions,
            chosen=chosen,
            would_have_asked=suppressed,
            clarification=prior,
            plan_diverges=div.diverge,
        )

    def apply_answer(
        self, record: DecisionRecord, request: Request, analysis: AnalysisResult, answer: str
    ) -> DecisionRecord:
        """Resume after the user answered the question.

        The answer is matched to an option by number or label. An answer that picks none leaves
        the run on option 1 and says so; it never asks again.
        """
        if record.clarification is None or not record.options:
            raise ValueError("this decision has no pending question")
        now = self._clock.now()
        index = parse_answer(answer, record.options)
        answered = Clarification(
            question=record.clarification.question,
            asked_at=record.clarification.asked_at,
            answer=answer,
            answered_at=max(now, record.clarification.asked_at),
        )
        match = self._match_pack(analysis, request.query)
        specs = match.interpretations if match else ()
        by_label = {s.label: s for s in specs}
        picked = by_label[record.options[index if index is not None else 0]]
        outcome = self.decide(request, analysis, prior=answered)
        note = (
            f"the user chose option {index + 1}"
            if index is not None
            else "the answer matched no option, so option 1 was used"
        )
        others = [s for s in specs if s is not picked]
        own = number_assumptions(
            [reading_assumption(picked, others, dimension="entity_set")]
            + [a for a in outcome.assumptions if a.dimension != "entity_set"]
        )
        return outcome.model_copy(
            update={
                "chosen": picked.label,
                "assumptions": own,
                "clarification": answered,
                "rule_trace": (*record.rule_trace, note, f"proceeding on {picked.label!r}"),
                "would_have_asked": False,
            }
        )

    # ------------------------------------------------------------------ internals
    def _match_pack(self, analysis: AnalysisResult, query: str) -> Pack | EntityPack | None:
        """Find the pack that applies: a sector/index/phrase pack, else a bare-name pack."""
        profile = analysis.profile
        text = straighten_apostrophes(query.lower())
        if profile.query_type is QueryType.AMBIGUOUS_MARKET:
            names = {
                e.name.lower()
                for e in profile.entities
                if e.kind in (EntityKind.SECTOR, EntityKind.INDEX)
            }
            for pack in self._defaults.packs:
                t = pack.triggers
                if names & {n.lower() for n in (*t.sectors, *t.indices)} or any(
                    p in text for p in t.phrases
                ):
                    return pack
        if "entity_interpretation" in profile.missing_dimensions:
            keys = {i.surface.lower() for i in analysis.resolutions} | {
                " ".join(core_tokens(i.entity.name, self._table.suffixes))
                for i in analysis.resolutions
            }
            for entity_pack in self._defaults.entity_packs:
                if entity_pack.key in keys:
                    return entity_pack
        return None

    def _entity(self, kind: EntityKind, name: str) -> EntityRef:
        """Resolve a company name through the SEC table, or build a non-company entity."""
        if kind is EntityKind.COMPANY:
            resolved, _ = validate_proposal(ProposedEntity(name=name, kind=kind), self._table)
            return resolved.entity
        return EntityRef(name=name, kind=kind)

    def _interpretation(self, spec: ReadingSpec) -> Interpretation:
        """Turn a pack reading into an :class:`Interpretation` with resolved entities."""
        refs: list[EntityRef] = [self._entity(EntityKind.COMPANY, n) for n in spec.companies]
        for attr, kind in _KINDS:
            refs += [self._entity(kind, n) for n in getattr(spec, attr)]
        unresolved = [r.name for r in refs if r.kind is EntityKind.COMPANY and r.cik is None]
        note = spec.note + (
            f" Not found in the SEC table: {', '.join(unresolved)}." if unresolved else ""
        )
        return Interpretation(
            label=spec.label,
            probability=spec.probability,
            entities=tuple(refs),
            implied_tools=spec.tools,
            note=note[:500],
        )

    def _divergence(self, readings: Sequence[Interpretation]) -> Divergence:
        """Measure how far apart the readings are, among those probable enough to be forks."""
        cfg = self._cfg.decision.divergence
        forks = [r for r in readings if r.probability >= cfg.min_probability]
        worst_t = worst_e = 0.0
        between: tuple[str, str] | None = None
        diverge = False
        for a, b in combinations(forks, 2):
            td = _jaccard_distance(frozenset(a.implied_tools), frozenset(b.implied_tools))
            ed = _jaccard_distance(self._keys(a), self._keys(b))
            worst_t, worst_e = max(worst_t, td), max(worst_e, ed)
            if td >= cfg.tool_distance or ed >= cfg.entity_distance:
                if not diverge:
                    between = (a.label, b.label)
                diverge = True
        return Divergence(
            tool_distance=round(worst_t, 2),
            entity_distance=round(worst_e, 2),
            diverge=diverge,
            between=between,
        )

    @staticmethod
    def _keys(reading: Interpretation) -> frozenset[str]:
        """Identity keys of a reading's entities: CIK for a company, kind and name otherwise."""
        return frozenset(e.cik or f"{e.kind.value}:{e.name.lower()}" for e in reading.entities)

    def _assumptions(
        self,
        request: Request,
        analysis: AnalysisResult,
        match: Pack | EntityPack | None,
    ) -> tuple[Assumption, ...]:
        """The pack's assumptions (for its primary reading), plus generic defaults for the rest.

        A reading other than the primary is only ever chosen by an answer, and
        :meth:`apply_answer` builds that reading's assumption itself.
        """
        profile = analysis.profile
        built: list[Assumption] = []
        if match is not None:
            built += spec_assumptions(match.assumptions)
        elif "entity_set" in profile.missing_dimensions:
            spec = self._defaults.no_subject
            built.append(
                Assumption(
                    assumption_id="A0",
                    dimension="entity_set",
                    chosen=spec.chosen,
                    alternatives=spec.alternatives,
                    rationale=spec.rationale,
                    confidence=spec.confidence,
                )
            )
        elif "entity_interpretation" in profile.missing_dimensions and profile.entities:
            name = profile.entities[0].name
            built.append(
                Assumption(
                    assumption_id="A0",
                    dimension="entity_interpretation",
                    chosen=f"{name}, the SEC registrant",
                    alternatives=("another sense of the name",),
                    rationale="Only an SEC registrant can be researched with the tools available.",
                    confidence=0.5,
                )
            )
        covered = {a.dimension for a in built}
        built += generic_assumptions(profile.missing_dimensions, covered, self._defaults, request)
        return number_assumptions(built)

    def _record(
        self,
        request: Request,
        analysis: AnalysisResult,
        decision: str,
        readings: Sequence[Interpretation],
        div: Divergence,
        trace: list[str],
        notes: Sequence[object],
        hist: object,
        now: datetime,
        *,
        match: Pack | EntityPack | None,
        dominant: ReadingSpec | None,
        assumptions: Sequence[Assumption],
        plan_diverges: bool,
        chosen: ReadingSpec | None = None,
        would_have_asked: bool = False,
        clarification: Clarification | None = None,
        options: tuple[str, ...] = (),
    ) -> DecisionRecord:
        """Assemble the record and its :class:`AmbiguityReport`."""
        from agent.edge_models import PolicyNote
        from agent.historical_context import HistoricalContext

        profile = analysis.profile
        policy = tuple(n for n in notes if isinstance(n, PolicyNote))
        policy_assumptions = [n.assumption for n in policy if n.assumption is not None]
        all_assumptions = (
            number_assumptions([*assumptions, *policy_assumptions]) if decision == "assume" else ()
        )
        report = AmbiguityReport(
            ambiguity=profile.ambiguity,
            interpretations=tuple(readings),
            missing_dimensions=profile.missing_dimensions if decision != "unambiguous" else (),
            decision=decision,
            plans_diverge=plan_diverges,
            rationale="; ".join(trace)[:1000],
        )
        history = hist if isinstance(hist, HistoricalContext) else None
        return DecisionRecord(
            query=request.query,
            query_type=profile.query_type.value,
            analysis_ambiguity=profile.ambiguity,
            missing_dimensions=profile.missing_dimensions,
            pack_id=(match.id if isinstance(match, Pack) else match.key) if match else None,
            report=report,
            divergence=div,
            dominant=dominant.label if dominant else None,
            would_have_asked=would_have_asked,
            chosen=chosen.label if chosen else None,
            rule_trace=tuple(trace),
            assumptions=all_assumptions,
            clarification=clarification,
            options=options,
            policy_notes=policy,
            confidence_cap=combined_confidence_cap(policy),
            history=history.statements if history else (),
            history_unverified=history.unverified if history else None,
            interactive=request.interactive,
            decided_at=now,
        )
