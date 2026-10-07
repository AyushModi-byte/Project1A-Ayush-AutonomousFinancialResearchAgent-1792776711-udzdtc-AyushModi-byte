"""Tool T11 ``fact_checker``: verify one claim against independent sources (PRD §43, Blueprint §10).

The tool shell over the verification primitives. The full pipeline - extraction from a draft,
citation, temporal, entity and contradiction passes, the correction loop - arrives in P31 and will
call this tool's pieces; here a caller hands over one claim and gets a verdict it can act on.

Order of work, deterministic first (PRD §43):

1. **Parse.** A model proposes a structured reading; :mod:`tools.fc_parse` validates it (the figure
   must be in the sentence, the metric must be one ARA-1 serves, a period must be stated). A claim
   that fails is ``unparseable_claim`` with the reason, never a guess.
2. **Gather.** Figures from the evidence store and ``financial_data_api``, or passages from the
   evidence store and ``web_search`` (:mod:`tools.fc_resolve`).
3. **Compare.** Units, scale, sign, period and currency are normalised and named when they are the
   cause of a mismatch (:mod:`tools.fc_compare`). Qualitative claims alone use a model, and only
   with a verbatim quote (:mod:`tools.fc_entail`).
4. **Judge.** Independent *origins* are counted (``config/source_origins.yaml``); ``verified`` needs
   two and none against; one origin is ``unverifiable_single_source`` with a capped confidence.

The tool reaches the network only through T04 and T02, each metering its own provider, so it
declares none itself and is never cached (a verdict is only as fresh as its evidence).
"""

from __future__ import annotations

from datetime import date, datetime

from ara.clock import Clock, SystemClock
from ara.models.enums import DocType, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from tools.base import BaseTool
from tools.fc_compare import Judgement, compare_value, judge
from tools.fc_config import (
    FactCheckConfig,
    OriginMap,
    load_fact_check_config,
    load_origin_map,
)
from tools.fc_entail import Entailer, entail_passages
from tools.fc_models import EvidenceItem, FactCheckArgs, FactCheckData
from tools.fc_parse import (
    METRIC_CATALOG,
    CheckableClaim,
    ClaimParser,
    ClaimRejectedError,
    NumericClaim,
    QualitativeClaim,
    validate_claim,
)
from tools.fc_resolve import (
    EvidenceStoreAPI,
    Runner,
    gather_numeric,
    gather_passages,
    providers_for,
)

__all__ = ["FactCheckerTool"]

TOOL_NAME = "fact_checker"


class FactCheckerTool(BaseTool):
    """T11: is this claim supported by at least two independent origins?

    Args:
        parser: Proposes a structured reading of a claim (:class:`~tools.fc_parse.LlmClaimParser`).
        financial: ``financial_data_api`` (T04), the numeric source.
        search: ``web_search`` (T02) for qualitative claims; optional.
        entailer: Judges passages for qualitative claims; optional. Without it, or without
            ``search``/``store``, a qualitative claim is reported ``unverifiable_no_evidence``.
        store: The run's evidence store, read-only; optional.
        clock: Injected time source.
        config: Thresholds; defaults to ``config/fact_check.yaml``.
        origins: Independence groups; defaults to ``config/source_origins.yaml``.
    """

    name = TOOL_NAME
    description = (
        "Verify ONE claim against independent sources. Give the claim as a sentence (for a number "
        "state the company, metric, fiscal period and figure, e.g. 'Microsoft FY2025 revenue was "
        "$281.7 billion'), optionally `sources` to restrict the check (sec_edgar, fmp, yahoo, or a "
        "host such as reuters.com) and `ticker`. Returns verdict - verified (>=2 independent "
        "origins agree, none against), contradicted, sources_disagree, unverifiable_single_source "
        "(one origin only: never verified), unverifiable_no_evidence or unparseable_claim - with "
        "evidence[] per origin, confidence, discrepancy_pct, independent_source_count and notes. A "
        "wrong period, a thousand-fold scale error and a sign flip are named as such. Sources "
        "that merely mirror one another count once."
    )
    input_model = FactCheckArgs
    output_model = FactCheckData
    provider = None
    cache_class = None
    timeout_s = 60.0
    cost_requests = 0

    def __init__(
        self,
        parser: ClaimParser,
        financial: Runner,
        *,
        search: Runner | None = None,
        entailer: Entailer | None = None,
        store: EvidenceStoreAPI | None = None,
        clock: Clock | None = None,
        config: FactCheckConfig | None = None,
        origins: OriginMap | None = None,
    ) -> None:
        self._parser = parser
        self._financial = financial
        self._search = search
        self._entailer = entailer
        self._store = store
        self._clock = clock or SystemClock()
        self._cfg = config or load_fact_check_config()
        self._origins = origins or load_origin_map()

    async def run(self, args: FactCheckArgs) -> ToolResult:  # type: ignore[override]
        """Check the claim. A claim that cannot be checked is a verdict, not an exception.

        Raises:
            ara.errors.LLMError: Every model route failed while reading the claim.
        """
        now = self._clock.now()
        providers, allowed, unresolved = providers_for(args.sources, self._origins, self._cfg)
        notes = [
            f"source {n!r} is not a known origin, provider or host and was ignored"
            for n in unresolved
        ]
        wire = await self._parser.parse(args.claim, tuple(METRIC_CATALOG))
        try:
            claim = validate_claim(args.claim, wire, today=now.date(), ticker_hint=args.ticker)
        except ClaimRejectedError as exc:
            data = FactCheckData(
                claim=args.claim,
                verdict="unparseable_claim",
                confidence=0.0,
                independent_source_count=0,
                notes=(*notes, f"the claim cannot be checked as written: {exc.message}"),
                unresolved_sources=tuple(unresolved),
            )
            return self._result(data, now, ToolStatus.PARTIAL)
        if isinstance(claim, NumericClaim):
            items, found = await self._numeric(claim, providers, allowed, now.date())
        else:
            items, found = await self._qualitative(args.claim, claim, allowed)
        notes.extend(found)
        verdict = judge(items, self._cfg, qualitative=not isinstance(claim, NumericClaim))
        data = self._data(args.claim, claim, items, verdict, [*notes, *verdict.notes], unresolved)
        status = (
            ToolStatus.PARTIAL if verdict.verdict == "unverifiable_no_evidence" else ToolStatus.OK
        )
        return self._result(data, now, status, items)

    async def _numeric(
        self, claim: NumericClaim, providers: list[str], allowed: set[str] | None, today: date
    ) -> tuple[list[EvidenceItem], list[str]]:
        gathered = await gather_numeric(
            claim,
            financial=self._financial,
            store=self._store,
            origins=self._origins,
            providers=providers,
            allowed=allowed,
            today=today,
        )
        items = [
            compare_value(claim, cand, gathered.others.get(cand.origin.id, []), self._cfg)
            for cand in gathered.targets
        ]
        return items, gathered.notes

    async def _qualitative(
        self, text: str, claim: QualitativeClaim, allowed: set[str] | None
    ) -> tuple[list[EvidenceItem], list[str]]:
        if self._entailer is None:
            return [], [
                "no entailment model is configured, so a qualitative claim cannot be judged"
            ]
        passages, notes = await gather_passages(
            text, claim, search=self._search, store=self._store, origins=self._origins,
            allowed=allowed, cfg=self._cfg,
        )  # fmt: skip
        items, judged = await entail_passages(text, passages, self._entailer)
        return items, [*notes, *judged]

    @staticmethod
    def _data(
        text: str,
        claim: CheckableClaim,
        items: list[EvidenceItem],
        verdict: Judgement,
        notes: list[str],
        unresolved: list[str],
    ) -> FactCheckData:
        return FactCheckData(
            claim=text,
            assertion=claim.assertion(),
            verdict=verdict.verdict,
            evidence=tuple(items),
            confidence=verdict.confidence,
            discrepancy_pct=verdict.discrepancy_pct,
            independent_source_count=verdict.independent_support,
            notes=tuple(notes),
            flag_for_review=verdict.flag_for_review,
            unresolved_sources=tuple(unresolved),
        )

    @staticmethod
    def _result(
        data: FactCheckData,
        now: datetime,
        status: ToolStatus,
        items: list[EvidenceItem] | None = None,
    ) -> ToolResult:
        """Wrap the verdict; provenance lists what was consulted (or the tool itself if nothing)."""
        provenance = tuple(
            Provenance(
                tool=TOOL_NAME,
                doc_type=DocType.FINANCIAL_STATEMENT if i.value is not None else DocType.WEB_PAGE,
                tier=i.tier,
                url=i.url,
                accession=i.accession,
                retrieved_at=i.retrieved_at or now,
                as_of=i.period_end,
                snippet=(i.quote or i.detail)[:300],
            )
            for i in (items or [])
            if i.url or i.accession
        ) or (
            Provenance(
                tool=TOOL_NAME,
                doc_type=DocType.CALCULATION,
                tier=5,
                retrieved_at=now,
                snippet=(data.notes[-1] if data.notes else data.verdict)[:300],
            ),
        )
        return ToolResult(
            tool=TOOL_NAME, status=status, data=data.model_dump(mode="json"), provenance=provenance
        )
