"""The long-term memory service: what the planner, executor and graph call (PRD §24; Blueprint §7).

:class:`LongTermMemory` sits over :class:`~memory.semantic.SemanticMemory` (P15's store, write
policy and recall pipeline) and adds the research-run semantics:

* **At planning** - :meth:`~LongTermMemory.recall_for_plan` asks, per company, topic and period,
  what is already known, and returns hits that carry their original source.
* **Before an external call** - :meth:`~LongTermMemory.recall_before_call` returns fresh evidence
  that can replace the call, or ``None`` and a counted reason. Freshness is the tool's own cache
  lifetime (``config/ttl.yaml``), so memory never serves older data than the cache would.
* **During the run** - :meth:`~LongTermMemory.write_incremental` records evidence unverified and
  confidence-tagged; **at the end** - :meth:`~LongTermMemory.finalize_session` upgrades only what
  the verification pass accepted.
* **Always** - every record carries an entity tag, and nothing tagged with another company ever
  answers a question about this one (ADR-067). Calls memory replaces are counted for AB-4.

``researcher_session`` is the identity of the run that wrote a record; a later run recalls it as
any other record and sees which session produced it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import Any, NamedTuple

from pydantic import BaseModel

from ara.clock import Clock, SystemClock
from ara.errors import MemoryStoreError, SchemaValidationError
from ara.models.enums import DocType, EntityKind
from ara.models.evidence import Evidence
from ara.models.memory import MemoryHit, MemoryRecord
from ara.models.planning import QueryProfile
from ara.models.recall import MemoryFilter, RecallHit, scope_of
from memory.brief import HeldCompany, held_companies
from memory.context_models import ContextSnapshot
from memory.evidence_records import Rejected, prepare_write
from memory.recall_convert import to_evidence, to_memory_hit
from memory.recall_counters import SubstitutionLedger
from memory.recall_models import (
    CallLookup,
    FinalizeReport,
    PlanRecallReport,
    Substitution,
    VerifiedClaim,
    WriteItem,
    WriteReport,
)
from memory.recall_policy import RecallPolicy, SubstitutionRule
from memory.rerank import confidence_decay
from memory.semantic import SemanticMemory

__all__ = ["LongTermMemory"]

_STEP_MAX = 40


class _Miss(NamedTuple):
    """Memory cannot answer: a short code that is counted, and the reason in a sentence."""

    code: str
    reason: str


class LongTermMemory:
    """High-level semantic memory for one research session.

    Args:
        memory: The semantic memory (store, embedder, write and recall policy).
        policy: Service policy joined to the cache lifetimes (:func:`load_recall_policy`).
        session_id: This run's identity; written to every record as ``researcher_session``.
        clock: Injected time source.
        ledger: Counters for AB-4; a fresh one when omitted.
        cik_to_ticker: Resolves a CIK entity tag to a ticker (from the SEC company-tickers file).
    """

    def __init__(
        self,
        memory: SemanticMemory,
        policy: RecallPolicy,
        *,
        session_id: str,
        clock: Clock | None = None,
        ledger: SubstitutionLedger | None = None,
        cik_to_ticker: Mapping[str, str] | None = None,
    ) -> None:
        if len(session_id) < 4:
            raise ValueError("session_id must be at least 4 characters (MemoryRecord)")
        self._memory = memory
        self._policy = policy
        self._session = session_id
        self._clock = clock or SystemClock()
        self.ledger = ledger or SubstitutionLedger()
        self._ciks = dict(cik_to_ticker or {})
        self._served = 0
        self._written: dict[str, str] = {}  # evidence_id -> record id, this session only

    @property
    def session_id(self) -> str:
        """The ``researcher_session`` written to this service's records."""
        return self._session

    # ------------------------------------------------------------------ recall at planning
    async def recall_for_plan(
        self, profile: QueryProfile, *, query: str | None = None
    ) -> list[MemoryHit]:
        """Return what memory already holds for the request, per company, topic and period.

        See :meth:`plan_recall` for the version that also reports what could not be recalled.
        """
        return list((await self.plan_recall(profile, query=query)).hits)

    async def plan_recall(
        self, profile: QueryProfile, *, query: str | None = None
    ) -> PlanRecallReport:
        """Recall for a plan, with the skipped entities and the reasons.

        Only companies with a resolved ticker are recalled: memory is keyed by company, and a
        sector, segment or product has no tag a record could be checked against. Each company is
        searched on its own, with its ticker as a hard filter, so a comparison never mixes them.
        """
        plan = self._policy.plan
        now = self._clock.now()
        topics = self._topics(profile, query)
        labels: tuple[str | None, ...] = tuple(p.fiscal_label for p in profile.periods) or (None,)
        found: list[RecallHit] = []
        skipped: list[str] = []
        notes: list[str] = []
        blocked = 0
        for entity in profile.entities:
            if entity.kind is not EntityKind.COMPANY or not entity.ticker:
                skipped.append(entity.name)
                continue
            for topic in topics:
                for label in labels:
                    flt = MemoryFilter(ticker=entity.ticker, fiscal_label=label)
                    try:
                        result = await self._memory.search(
                            f"{entity.name} {topic}", top_k=plan.top_k_per_query, memory_filter=flt
                        )
                    except MemoryStoreError as exc:
                        notes.append(f"memory unavailable for {entity.ticker} ({exc.message})")
                        continue
                    if "fiscal_label" in result.relaxed:
                        notes.append(
                            f"{entity.ticker}: nothing held for {label}; showing other periods"
                        )
                    for hit in result.hits:
                        if hit.record.ticker == entity.ticker:
                            found.append(hit)
                        else:
                            blocked += 1
        if skipped:
            notes.append(
                "no memory recall for " + ", ".join(skipped) + " (not a company with a ticker)"
            )
        self.ledger.record_contamination_blocked(blocked)
        # Best score first (ties keep search order); a passage found by several topics counts once.
        best: dict[str, RecallHit] = {}
        for hit in sorted(found, key=lambda h: -h.rerank_score):
            best.setdefault(hit.record.id, hit)
        return PlanRecallReport(
            hits=tuple(
                to_memory_hit(h).model_copy(
                    update={"held_confidence": self._held_confidence(h.record, now)}
                )
                for h in best.values()
            ),
            skipped_entities=tuple(skipped),
            notes=tuple(dict.fromkeys(notes)),
            contamination_blocked=blocked,
        )

    def _topics(self, profile: QueryProfile, query: str | None) -> list[str]:
        """The user's own words first, then the metrics they focus on, then the generic topics."""
        plan = self._policy.plan
        topics = [query.strip()] if query and query.strip() else []
        topics += [plan.metric_topic.format(metric=m) for m in profile.metric_focus]
        topics += plan.topics_by_query_type.get(profile.query_type.value, ())
        return list(dict.fromkeys(topics))[: plan.max_topics_per_entity]

    # ------------------------------------------------------------------ what memory holds
    async def held_companies(self) -> dict[str, HeldCompany]:
        """Return the tickers memory holds records for (to scope a sector request)."""
        return await held_companies(self._memory)

    # ------------------------------------------------------------------ recall before a call
    async def recall_before_call(
        self,
        tool: str,
        args: Mapping[str, Any] | BaseModel,
        *,
        step_id: str | None = None,
        next_evidence_id: Callable[[], str] | None = None,
    ) -> Substitution | None:
        """Return evidence that can replace this external call, or ``None``.

        Handing out a substitution counts one call avoided for AB-4; call
        :meth:`decline` if the caller then makes the call anyway.
        """
        found = await self.lookup_before_call(
            tool, args, step_id=step_id, next_evidence_id=next_evidence_id
        )
        return found.substitution

    async def lookup_before_call(
        self,
        tool: str,
        args: Mapping[str, Any] | BaseModel,
        *,
        step_id: str | None = None,
        next_evidence_id: Callable[[], str] | None = None,
    ) -> CallLookup:
        """Like :meth:`recall_before_call`, and says why when memory cannot answer."""
        arguments = args.model_dump(mode="json") if isinstance(args, BaseModel) else dict(args)
        outcome = await self._lookup(tool, arguments, step_id, next_evidence_id)
        self.ledger.record_lookup(None if isinstance(outcome, Substitution) else outcome.code)
        if isinstance(outcome, Substitution):
            self.ledger.record_avoided(outcome.substitution_id, tool, outcome.hits)
            return CallLookup(tool=tool, substitution=outcome)
        return CallLookup(tool=tool, reason=outcome.reason)

    def decline(self, substitution: Substitution) -> bool:
        """Take back a substitution that was not used (the real call was made)."""
        return self.ledger.void(substitution.substitution_id)

    def note_external_call(self, tool: str, count: int = 1) -> None:
        """Count external calls actually made (the AB-4 denominator); fed by the executor."""
        self.ledger.record_external_call(tool, count)

    async def _lookup(
        self,
        tool: str,
        arguments: dict[str, Any],
        step_id: str | None,
        next_id: Callable[[], str] | None,
    ) -> Substitution | _Miss:
        rule = self._policy.substitution.tools.get(tool)
        if rule is None:
            return _Miss("tool_not_substitutable", f"memory does not stand in for {tool}")
        absent = [a for a in rule.required_args if arguments.get(a) in (None, "")]
        if absent:
            return _Miss(
                "arguments_not_specific",
                f"memory can only answer {tool} when {', '.join(absent)} is stated",
            )
        ticker = str(arguments.get(rule.ticker_arg) or "").strip().upper()
        if not ticker:
            return _Miss(
                "no_entity", f"{tool} names no {rule.ticker_arg}, so the entity is unknown"
            )
        doc_type = self._doc_type(rule, arguments)
        if isinstance(doc_type, _Miss):
            return doc_type
        section = self._section_key(rule, arguments)
        if isinstance(section, _Miss):
            return section
        label = rule.fiscal_label.format(**arguments) if rule.fiscal_label else None
        flt = MemoryFilter(ticker=ticker, source_type=doc_type, fiscal_label=label)
        sub = self._policy.substitution
        text = rule.query.format(**{**arguments, "ticker": ticker})
        result = await self._memory.search(text, top_k=sub.top_k, memory_filter=flt)
        if result.relaxed:
            return _Miss("only_other_scope", "memory holds only other periods or kinds of record")
        return self._accept(
            tool, rule, ticker, doc_type, label, section, result.hits, step_id, next_id
        )

    def _doc_type(self, rule: SubstitutionRule, arguments: dict[str, Any]) -> DocType | _Miss:
        raw = rule.doc_type or str(arguments.get(rule.doc_type_arg or "", ""))
        if rule.doc_type_arg is not None and raw not in rule.allowed_doc_types:
            return _Miss("doc_type_not_held", f"memory does not stand in for a {raw!r} request")
        return DocType(raw)

    def _section_key(self, rule: SubstitutionRule, arguments: dict[str, Any]) -> str | _Miss | None:
        if not rule.section_keys:
            return None
        section = str(arguments.get("section") or "")
        if section not in rule.section_keys:
            return _Miss("section_not_held", f"memory holds no passages for section {section!r}")
        return rule.section_keys[section]

    def _accept(
        self,
        tool: str,
        rule: SubstitutionRule,
        ticker: str,
        doc_type: DocType,
        label: str | None,
        section: str | None,
        hits: Sequence[RecallHit],
        step_id: str | None,
        next_id: Callable[[], str] | None,
    ) -> Substitution | _Miss:
        """Keep only hits that pass every check again, so the filter is not the only defence."""
        now = self._clock.now()
        good: list[RecallHit] = []
        why_not: dict[str, int] = {}
        blocked = 0
        for hit in hits:
            r = hit.record
            if r.ticker != ticker:
                blocked += 1
                continue
            problem = self._mismatch(hit, doc_type, label, section, now)
            if problem is None:
                good.append(hit)
            else:
                why_not[problem] = why_not.get(problem, 0) + 1
        self.ledger.record_contamination_blocked(blocked)
        if len(good) < rule.min_hits:
            detail = "; ".join(why_not) or f"memory holds {len(good)} matching passage(s)"
            code = "stale" if any("reused for at most" in k for k in why_not) else "too_little"
            return _Miss(code, f"{detail} (needs {rule.min_hits} passage(s) to replace {tool})")
        if rule.must_include_scope and not any(
            scope_of(h.record) == rule.must_include_scope for h in good
        ):
            return _Miss(
                "too_little",
                f"no stored passage is a {rule.must_include_scope} record "
                f"(needed to replace {tool})",
            )
        self._served += 1
        step = (step_id or f"call:{tool}")[:_STEP_MAX]
        held = {h.record.id: self._held_confidence(h.record, now) for h in good}
        memory_hits = tuple(to_memory_hit(h, step, held[h.record.id]) for h in good)
        ages = [self._policy.freshness(h.record, now).age_seconds for h in good]
        ttl = self._policy.cache_ttl_seconds[doc_type.value] or 0
        unverified = sum(1 for h in good if not h.record.verified)
        notes = [
            f"answered from memory: {len(good)} passage(s) written up to "
            f"{max(ages) / 3600.0:.1f} h ago, not a live {tool} call; they are the stored "
            "passages, not necessarily the complete document"
        ]
        if unverified:
            notes.append(
                f"{unverified} of {len(good)} passage(s) are unverified (confidence-tagged)"
            )
        return Substitution(
            substitution_id=f"sub_{self._served:04d}",
            tool=tool,
            ticker=ticker,
            evidence=tuple(to_evidence(h, held[h.record.id], next_id) for h in good),
            hits=memory_hits,
            ttl_seconds=ttl,
            oldest_age_seconds=max(ages),
            disclosures=tuple(notes),
        )

    def _mismatch(
        self,
        hit: RecallHit,
        doc_type: DocType,
        label: str | None,
        section: str | None,
        now: datetime,
    ) -> str | None:
        """Return why a hit cannot stand in for the call, or ``None`` when it can."""
        r = hit.record
        if r.source_type is not doc_type:
            return "a different kind of source"
        if label is not None and not (r.period and r.period.fiscal_label == label):
            return f"not for period {label}"
        if section is not None and f"|{section}|" not in (r.chunk_key or ""):
            return "not from the requested section"
        fresh = self._policy.freshness(r, now)
        if not fresh.ok:
            return fresh.reason
        floor = self._policy.substitution.min_effective_confidence
        held = self._held_confidence(r, now)
        if held < floor:
            return f"confidence {held:.2f} after age decay is below {floor:.2f}"
        return None

    def _held_confidence(self, record: MemoryRecord, now: datetime) -> float:
        """Stored confidence decayed by how long ago the record was *written*.

        A substitute is judged on the age of the reading, not of the document: an immutable 10-K
        filed a year ago and fetched yesterday has not become less certain. (Recall at planning
        decays by document age, PRD §24, because there the question is how current a fact is.)
        """
        memory_policy = self._memory.policy
        half_life = (
            memory_policy.half_life_days(record.source_type.value)
            * memory_policy.confidence_half_life_multiple
        )
        age = max(0.0, (now - record.created_at).total_seconds() / 86400.0)
        return confidence_decay(record.confidence, age, half_life)

    # ------------------------------------------------------------------ write
    async def write_incremental(self, evidence: Sequence[Evidence]) -> WriteReport:
        """Record evidence as it is normalised: unverified, confidence-tagged, entity-tagged.

        Evidence without a ticker tag, evidence that came from memory, and anything the record
        schema refuses is reported as ``rejected`` and counted, never stored loosely.
        """
        items: list[WriteItem] = []
        for ev in evidence:
            prepared = prepare_write(
                ev,
                session=self._session,
                rules=self._policy.write,
                cik_to_ticker=self._ciks,
                supersedes_record_id=self._written.get(ev.supersedes) if ev.supersedes else None,
            )
            if isinstance(prepared, Rejected):
                self.ledger.record_write_rejected(prepared.code)
                items.append(
                    WriteItem(evidence_id=ev.evidence_id, status="rejected", reason=prepared.reason)
                )
                continue
            try:
                outcome = await self._memory.store(prepared.content, prepared.metadata)
            except SchemaValidationError as exc:
                self.ledger.record_write_rejected("schema")
                items.append(
                    WriteItem(evidence_id=ev.evidence_id, status="rejected", reason=exc.message)
                )
                continue
            self._written[ev.evidence_id] = outcome.record_id
            items.append(
                WriteItem(
                    evidence_id=ev.evidence_id,
                    status=outcome.status,
                    record_id=outcome.record_id,
                    reason=outcome.reason,
                )
            )
        return WriteReport(items=tuple(items))

    async def write_back(self, snapshot: ContextSnapshot) -> None:
        """Short-term write-back hook (P18): record the session's evidence incrementally.

        Register with ``ContextManager.add_write_back("semantic", ltm.write_back)``. Rejections are
        normal (memory-derived evidence is refused) and are counted, not raised.
        """
        await self.write_incremental(snapshot.evidence)

    async def finalize_session(self, verified_claims: Sequence[VerifiedClaim]) -> FinalizeReport:
        """Upgrade the records behind verified claims to ``verified=True``.

        Only evidence this session wrote is upgraded; evidence recalled from memory was not
        re-verified by this run, and an id nobody wrote is reported as unmatched. A record
        supporting several claims takes the lowest of their confidences.
        """
        confidence: dict[str, float] = {}
        unmatched: list[str] = []
        for claim in verified_claims:
            for evidence_id in claim.evidence_ids:
                record_id = self._written.get(evidence_id)
                if record_id is None:
                    unmatched.append(evidence_id)
                else:
                    confidence[record_id] = min(claim.confidence, confidence.get(record_id, 1.0))
        outcome = await self._memory.verify_records(confidence)
        return FinalizeReport(
            upgraded=outcome.changed,
            already_verified=outcome.already_verified,
            unmatched_evidence_ids=tuple(dict.fromkeys(unmatched)),
            claims_considered=len(verified_claims),
        )
