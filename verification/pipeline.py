"""The verification pipeline (P31; PRD §43, Blueprint §10): eleven stages, deterministic first.

claim extraction -> classification -> source mapping -> numerical -> citation -> temporal -> entity
-> contradiction -> confidence -> correct or remove -> final assembly. Policy runs before all of
them: a recommendation or a price prediction is removed whatever it cites.

**Stateless passes.** :meth:`VerificationPipeline.verify` re-reads the registered claims and the
draft every time and applies the repairs accumulated so far, so a pass depends on nothing but its
inputs; the graph's verifier and corrector nodes only carry the accumulated repairs between passes.
A pass either *needs correction* (some claims have an unambiguous repair and the loop bound has not
been reached: it returns the repairs and stops) or is *final* (it returns verdicts, the surviving
claims, the corrected document and the appendix).

**The bound.** Corrections are bounded (Blueprint §10: two). Once the bound is reached, a claim
that still has an unresolved failure is removed - never shipped.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import datetime

from ara.models.evidence import Evidence
from ara.models.report import Claim, ReportDoc
from ara.models.synthesis import CalcRecord
from ara.origins import OriginMap
from verification.assemble import PassOutcome, assemble
from verification.assessment import Assessment, Decision
from verification.citations import check_citations
from verification.claims import Built, Rejected, Subject, build_subjects, prepare
from verification.config import VerificationConfig
from verification.context import VerificationContext
from verification.contradiction import Standing, check_contradictions, check_direction
from verification.correct import apply_fixes, merge_fixes
from verification.entity import check_entity
from verification.gaps import check_gap_section
from verification.mapping import Mapped, map_sources
from verification.models import (
    ClaimFix,
    Fix,
    IssueCode,
    PendingFix,
    Severity,
)
from verification.numeric import check_numeric
from verification.policy import check_policy
from verification.ports import Entailer, LinkChecker, Recomputer, RunEntityDirectory
from verification.principles import check_principles
from verification.sources import check_single_source
from verification.support import check_support
from verification.temporal import check_temporal

__all__ = ["Assessment", "PassOutcome", "VerificationPipeline"]

_EMPTY = Mapped((), (), (), ())


class VerificationPipeline:
    """Verify a draft's claims against the run's evidence and calculations.

    Args:
        config: ``config/verification.yaml``.
        origins: The source-origin map (independence groups).
        recomputer: Reruns stored calculations through the calculation engine, if available.
        entailer: Judges qualitative claims against cited text, if a model is available.
        links: Optional cached HEAD check.
        registry: Optional predicate over the SEC ticker table, for entities the run never saw.
    """

    def __init__(
        self,
        config: VerificationConfig,
        origins: OriginMap,
        *,
        recomputer: Recomputer | None = None,
        entailer: Entailer | None = None,
        links: LinkChecker | None = None,
        registry: Callable[[str], bool] | None = None,
    ) -> None:
        self._config = config
        self._origins = origins
        self._recomputer = recomputer
        self._entailer = entailer
        self._links = links
        self._registry = registry

    @property
    def config(self) -> VerificationConfig:
        """Return the pipeline's configuration."""
        return self._config

    def context(
        self,
        evidence: Sequence[Evidence],
        calcs: Sequence[CalcRecord],
        confidence: Mapping[str, float],
        now: datetime,
        names: Mapping[str, tuple[str, ...]] | None = None,
        gap_sections: frozenset[str] = frozenset(),
    ) -> VerificationContext:
        """Build the context for one pass from the run's records."""
        ids = {e.entity_id for e in evidence if e.entity_id} | {
            c.entity_id for c in calcs if c.entity_id
        }
        return VerificationContext(
            evidence={e.evidence_id: e for e in evidence},
            calcs={c.calc_id: c for c in calcs},
            config=self._config,
            origins=self._origins,
            directory=RunEntityDirectory(ids, names, self._registry),
            now=now,
            confidence=dict(confidence),
            gap_sections=gap_sections,
            recomputer=self._recomputer,
            entailer=self._entailer,
            links=self._links,
        )

    async def _assess_one(self, subject: Subject, ctx: VerificationContext) -> Assessment:
        issues = check_gap_section(subject.claim, ctx)
        if issues:
            return Assessment(subject, _EMPTY, tuple(issues))
        issues = check_policy(subject.claim, ctx.config.policy, ctx.config.severity)
        blocked = any(i.severity is Severity.BLOCK for i in issues)
        if blocked:
            return Assessment(subject, _EMPTY, tuple(issues))
        mapped = map_sources(subject, ctx)
        issues.extend(mapped.issues)
        if any(i.severity is Severity.BLOCK for i in mapped.issues):
            return Assessment(subject, mapped, tuple(issues))
        numeric = await check_numeric(subject, mapped, ctx)
        issues.extend(numeric.issues)
        issues.extend(await check_citations(subject, mapped, numeric.supporting, ctx))
        issues.extend(check_temporal(subject, mapped, ctx))
        issues.extend(check_entity(subject, mapped, ctx))
        issues.extend(check_principles(subject, mapped, ctx))
        issues.extend(check_single_source(subject, numeric.supporting, ctx))
        direction, confirmed = check_direction(subject, ctx)
        if direction is not None:
            issues.append(direction)
        consulted = False
        settled = any(i.severity in {Severity.BLOCK, Severity.FIX} for i in issues)
        if not (settled or confirmed):
            support, consulted = await check_support(subject, mapped, ctx)
            issues.extend(support)
        return Assessment(subject, mapped, tuple(issues), numeric.supporting, consulted)

    async def assess(
        self, subjects: Sequence[Subject], ctx: VerificationContext
    ) -> list[Assessment]:
        """Run every per-claim stage, then the contradiction stage across the claims left."""
        assessed = [await self._assess_one(s, ctx) for s in subjects]
        standing = [
            Standing(a.subject, a.supporting) for a in assessed if not a.has(Severity.BLOCK)
        ]
        found = check_contradictions(standing, ctx)
        return [a.with_issues(found.get(a.subject.claim.claim_id, ())) for a in assessed]

    def _decide(self, assessment: Assessment, can_correct: bool) -> tuple[str, Fix | None]:
        """Return what to do with a claim: a verdict word and, for ``fix``, the repair."""
        if assessment.has(Severity.BLOCK):
            return "remove", None
        if assessment.has(Severity.FIX):
            fix = merge_fixes(assessment.issues)
            if fix is not None and can_correct:
                return "fix", fix
            return "remove", None
        if assessment.has(Severity.DOWNGRADE):
            codes = {i.code for i in assessment.issues if i.severity is Severity.DOWNGRADE}
            return ("unverifiable" if codes == {IssueCode.NOT_CHECKED} else "downgraded"), None
        return "verified", None

    async def verify(
        self,
        claims: Sequence[Claim],
        doc: ReportDoc | None,
        ctx: VerificationContext,
        *,
        applied: Mapping[str, ClaimFix],
        corrections_done: int,
        max_corrections: int,
    ) -> PassOutcome:
        """Run one pass over ``claims`` and ``doc``.

        Args:
            claims: The drafter's registered claims, as drafted.
            doc: The draft; its unregistered statements and tables are checked too.
            ctx: The run's records and services.
            applied: Repairs applied in earlier passes, by claim id.
            corrections_done: How many correction rounds have run.
            max_corrections: The bound on correction rounds.
        """
        floor = ctx.config.numeric.bare_number_floor
        built = build_subjects(claims, doc, floor)
        subjects, unrepairable = self._repaired(built, applied, floor)
        assessments = await self.assess(subjects, ctx)
        can_correct = corrections_done < max_corrections
        decisions = [Decision(a, *self._decide(a, can_correct)) for a in assessments]
        pending = {
            a.subject.claim.claim_id: PendingFix(
                fix=fix,
                codes=tuple(i.code for i in a.issues if i.severity is Severity.FIX),
                text=a.subject.claim.text,
            )
            for a, verdict, fix in ((d.assessment, d.verdict, d.fix) for d in decisions)
            if verdict == "fix" and fix is not None
        }
        if pending:
            return PassOutcome(final=False, pending=pending)
        return assemble(
            decisions,
            [*built.rejected, *unrepairable],
            doc,
            ctx,
            applied,
            corrections_done,
            max_corrections,
        )

    def _repaired(
        self, built: Built, applied: Mapping[str, ClaimFix], floor: int
    ) -> tuple[list[Subject], list[Rejected]]:
        subjects: list[Subject] = []
        failed: list[Rejected] = []
        for subject in built.subjects:
            record = applied.get(subject.claim.claim_id)
            if record is None:
                subjects.append(subject)
                continue
            repaired = apply_fixes(subject.claim, record.fixes)
            if repaired is None:
                failed.append(
                    Rejected(
                        subject.claim.claim_id,
                        subject.claim.text,
                        "the correction could not be applied to the sentence",
                        subject.location or (0, 0, 0),
                        subject.claim.kind,
                    )
                )
            else:
                subjects.append(prepare(repaired, floor, subject.location))
        return subjects, failed
