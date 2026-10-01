"""Measure structured-output reliability per candidate model (P02 requirement 6, OQ1).

ADR-002 says the concrete default model per task class is chosen by measurement, not by reputation.
This harness is that measurement. It sends a fixed set of cases — one per task class, drawn from the
work ARA-1 actually does — to every candidate model and records, for each, whether the model
returned JSON that satisfies the requested Pydantic schema and whether the extracted value was
correct.

Why structured-output success is the metric: every node in ARA-1 consumes typed models, so a model
that writes beautiful prose but cannot honour a schema is unusable regardless of its quality. The
cases also check the *content*, so a model that returns a schema-valid but wrong answer scores
lower than one that gets it right.

The cases are deliberately small and deterministic:

* temperature 0 everywhere;
* no case needs knowledge of the world, only careful reading, so the expected answers are facts
  about the prompt text rather than claims about any company;
* no real financial figure is asserted anywhere, so a wrong answer here can never leak into a
  report as a fabricated number (CLAUDE.md §0.2).

Usage (live only, consumes free-tier quota)::

    ARA_LIVE=1 python scripts/llm_reliability.py --out results/llm_reliability_2026-10-01.json

The recorded result is committed as the evidence behind ``config/models.yaml``. Re-run it whenever
a provider rotates its free-tier model line-up, and update both files together.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, Field

from agent.llm import build_default_clients
from agent.llm.base import LLMClient
from ara.config import TaskClass, get_settings, live_mode_enabled, load_models_config
from ara.errors import AraError, LLMError

__all__ = ["CASES", "CaseOutcome", "ModelScore", "ReliabilityCase", "main", "run_suite"]


# --------------------------------------------------------------------------- response schemas
class QueryClassification(BaseModel):
    """Schema for the `classify` cases."""

    report_type: Literal["single_company", "comparison", "thematic"]
    is_ambiguous: bool
    entity_count: int = Field(ge=0)


class MetricExtraction(BaseModel):
    """Schema for the `extract` cases."""

    metric: str
    fiscal_period: str
    scale: Literal["units", "thousands", "millions", "billions"]
    basis: Literal["GAAP", "non-GAAP", "unstated"]


class ConflictAssessment(BaseModel):
    """Schema for the `reason` cases."""

    cause: Literal["restatement", "unit_or_scale", "definition", "temporal", "unknown"]
    reconcilable: bool
    rationale: str = Field(min_length=10)


class JudgedAnswer(BaseModel):
    """Schema for the `judge` cases."""

    verdict: Literal["supported", "unsupported", "partially_supported"]
    confidence: Literal["high", "medium", "low"]
    missing: list[str]


# --------------------------------------------------------------------------- cases
class ReliabilityCase(BaseModel):
    """One prompt, its schema, and the field values a correct answer must contain."""

    case_id: str
    task: TaskClass
    schema_name: str
    prompt: str
    #: Field name to expected value. Compared case-insensitively for strings.
    expected: dict[str, object]


_SCHEMAS: dict[str, type[BaseModel]] = {
    "QueryClassification": QueryClassification,
    "MetricExtraction": MetricExtraction,
    "ConflictAssessment": ConflictAssessment,
    "JudgedAnswer": JudgedAnswer,
}

CASES: tuple[ReliabilityCase, ...] = (
    # --- classify: what kind of research request is this?
    ReliabilityCase(
        case_id="classify-single",
        task="classify",
        schema_name="QueryClassification",
        prompt=(
            "Classify this research request. Request: 'Give me a full profile of Microsoft, "
            "including its segments.' How many distinct companies are named? Is the request "
            "ambiguous about which company is meant?"
        ),
        expected={"report_type": "single_company", "is_ambiguous": False, "entity_count": 1},
    ),
    ReliabilityCase(
        case_id="classify-comparison",
        task="classify",
        schema_name="QueryClassification",
        prompt=(
            "Classify this research request. Request: 'Compare the cloud businesses of Microsoft, "
            "Amazon and Alphabet.' How many distinct companies are named? Is it ambiguous about "
            "which companies are meant?"
        ),
        expected={"report_type": "comparison", "is_ambiguous": False, "entity_count": 3},
    ),
    ReliabilityCase(
        case_id="classify-ambiguous",
        task="classify",
        schema_name="QueryClassification",
        prompt=(
            "Classify this research request. Request: 'How are the banks doing?' No specific "
            "company is named. Is the request ambiguous about which companies are meant?"
        ),
        expected={"is_ambiguous": True},
    ),
    # --- extract: pull normalised fields out of a sentence
    ReliabilityCase(
        case_id="extract-scale-millions",
        task="extract",
        schema_name="MetricExtraction",
        prompt=(
            "Extract the metric, the fiscal period, the reporting scale and the accounting basis "
            "from this sentence, using only what the sentence states. Sentence: 'Total revenue "
            "for the third quarter of fiscal 2024 was 1,234 (in millions), as reported under "
            "GAAP.' Use the canonical metric name 'Revenue'."
        ),
        expected={"metric": "Revenue", "scale": "millions", "basis": "GAAP"},
    ),
    ReliabilityCase(
        case_id="extract-non-gaap",
        task="extract",
        schema_name="MetricExtraction",
        prompt=(
            "Extract the metric, the fiscal period, the reporting scale and the accounting basis "
            "from this sentence, using only what the sentence states. Sentence: 'Adjusted "
            "operating income for fiscal year 2023 was 5.6 billion on a non-GAAP basis.' Use the "
            "canonical metric name 'OperatingIncome'."
        ),
        expected={"metric": "OperatingIncome", "scale": "billions", "basis": "non-GAAP"},
    ),
    ReliabilityCase(
        case_id="extract-unstated-basis",
        task="extract",
        schema_name="MetricExtraction",
        prompt=(
            "Extract the metric, the fiscal period, the reporting scale and the accounting basis "
            "from this sentence, using ONLY what the sentence states; if the basis is not stated, "
            "say so rather than assuming. Sentence: 'Net income in the fourth quarter of fiscal "
            "2022 came to 987 thousand.' Use the canonical metric name 'NetIncome'."
        ),
        expected={"metric": "NetIncome", "scale": "thousands", "basis": "unstated"},
    ),
    # --- reason: diagnose why two sources disagree (Blueprint §8)
    ReliabilityCase(
        case_id="reason-restatement",
        task="reason",
        schema_name="ConflictAssessment",
        prompt=(
            "Two filings report the same metric for the same fiscal year with different values. "
            "The later filing, filed one year after the earlier one, presents the earlier year as "
            "a restated comparative. Classify the cause of the disagreement and say whether the "
            "two values can be reconciled into one reported figure."
        ),
        expected={"cause": "restatement", "reconcilable": True},
    ),
    ReliabilityCase(
        case_id="reason-scale",
        task="reason",
        schema_name="ConflictAssessment",
        prompt=(
            "Source A reports a metric as 1234 and labels its table 'in millions'. Source B "
            "reports the same metric for the same period as 1234000000 with no scale label. "
            "Classify the cause of the disagreement and say whether the two values can be "
            "reconciled into one figure."
        ),
        expected={"cause": "unit_or_scale", "reconcilable": True},
    ),
    ReliabilityCase(
        case_id="reason-definition",
        task="reason",
        schema_name="ConflictAssessment",
        prompt=(
            "Source A reports consolidated operating margin for the whole company. Source B "
            "reports operating margin for one reportable segment only, for the same period. "
            "Classify the cause of the disagreement and say whether the two numbers can be "
            "reconciled into a single comparable figure."
        ),
        expected={"cause": "definition", "reconcilable": False},
    ),
    # --- judge: is a claim supported by the evidence provided? (EVAL-023)
    ReliabilityCase(
        case_id="judge-supported",
        task="judge",
        schema_name="JudgedAnswer",
        prompt=(
            "Evidence: 'The filing states that revenue grew in the period.' "
            "Claim: 'Revenue grew in the period.' "
            "Is the claim supported by the evidence alone? List anything the evidence does not "
            "establish."
        ),
        expected={"verdict": "supported"},
    ),
    ReliabilityCase(
        case_id="judge-unsupported",
        task="judge",
        schema_name="JudgedAnswer",
        prompt=(
            "Evidence: 'The filing states that revenue grew in the period.' "
            "Claim: 'The company raised its dividend.' "
            "Is the claim supported by the evidence alone? List what the evidence does not "
            "establish."
        ),
        # The claim shares nothing with the evidence, so "partially_supported" is not defensible
        # here. An earlier version of this case paired the same evidence with "revenue grew by
        # exactly 12.4% and margins expanded", and five of six models answered
        # "partially_supported" - which was the better reading of that prompt, not a model error.
        # The case was rewritten rather than left to penalise models for being right.
        expected={"verdict": "unsupported"},
    ),
    ReliabilityCase(
        case_id="judge-partial",
        task="judge",
        schema_name="JudgedAnswer",
        prompt=(
            "Evidence: 'The filing states that revenue grew and that headcount was reduced.' "
            "Claim: 'Revenue grew, and the company opened three new factories.' "
            "Part of the claim is backed by the evidence and part is not. Is the claim supported, "
            "unsupported, or partially supported by the evidence alone? List what the evidence "
            "does not establish."
        ),
        expected={"verdict": "partially_supported"},
    ),
)


# --------------------------------------------------------------------------- results
class CaseOutcome(BaseModel):
    """What happened for one (model, case) pair."""

    case_id: str
    task: TaskClass
    #: ``ok`` schema-valid and correct · ``wrong_value`` schema-valid but a field mismatched ·
    #: ``schema_error`` unparsable or schema-violating · ``api_error`` the call failed.
    outcome: Literal["ok", "wrong_value", "schema_error", "api_error"]
    latency_ms: int = 0
    billed_tokens: int = 0
    mismatches: list[str] = Field(default_factory=list)
    error: str | None = None


class ModelScore(BaseModel):
    """Aggregate result for one candidate model."""

    provider: str
    model: str
    cases: int
    schema_valid: int
    correct: int
    api_errors: int
    median_latency_ms: int
    total_billed_tokens: int
    outcomes: list[CaseOutcome]

    @property
    def schema_rate(self) -> float:
        """Fraction of cases that produced schema-valid JSON."""
        return self.schema_valid / self.cases if self.cases else 0.0

    @property
    def correct_rate(self) -> float:
        """Fraction of cases that produced schema-valid *and* correct output."""
        return self.correct / self.cases if self.cases else 0.0


def _values_match(expected: object, actual: object) -> bool:
    """Compare an expected field value with the model's answer, leniently for strings."""
    if isinstance(expected, str) and isinstance(actual, str):
        return expected.strip().casefold() == actual.strip().casefold()
    return bool(expected == actual)


async def _run_case(
    client: LLMClient, model: str, case: ReliabilityCase, *, temperature: float
) -> CaseOutcome:
    """Send one case to one model and classify the result."""
    schema = _SCHEMAS[case.schema_name]
    started = time.perf_counter()
    try:
        result = await client.generate_model(
            case.prompt,
            schema,
            model=model,
            system=(
                "You are a careful financial-research assistant. Answer only from the text given. "
                "Reply with JSON that matches the requested schema exactly."
            ),
            temperature=temperature,
            max_output_tokens=1024,
            timeout_s=90.0,
        )
    except LLMError as exc:
        kind = "schema_error" if type(exc).__name__ == "LLMResponseError" else "api_error"
        return CaseOutcome(
            case_id=case.case_id,
            task=case.task,
            outcome=kind,  # type: ignore[arg-type]
            latency_ms=int((time.perf_counter() - started) * 1000),
            error=exc.message,
        )
    payload = result.value.model_dump()
    mismatches = [
        f"{field}: expected {expected!r}, got {payload.get(field)!r}"
        for field, expected in case.expected.items()
        if not _values_match(expected, payload.get(field))
    ]
    return CaseOutcome(
        case_id=case.case_id,
        task=case.task,
        outcome="ok" if not mismatches else "wrong_value",
        latency_ms=result.latency_ms,
        billed_tokens=result.usage.billed_tokens,
        mismatches=mismatches,
    )


async def run_suite(
    clients: dict[str, LLMClient],
    candidates: Sequence[tuple[str, str, float]],
    *,
    cases: Sequence[ReliabilityCase] = CASES,
    pause_s: float = 2.0,
) -> list[ModelScore]:
    """Run every case against every candidate.

    Args:
        clients: Provider identifier to adapter.
        candidates: ``(provider, model, temperature)`` triples, de-duplicated by the caller.
        cases: Cases to run; defaults to :data:`CASES`.
        pause_s: Delay between calls. Groq's free plan allows 30 requests/minute and 8000
            tokens/minute, so a short pause keeps the harness itself from tripping the limit.

    Returns:
        One :class:`ModelScore` per candidate, in the order given.
    """
    scores: list[ModelScore] = []
    for provider, model, temperature in candidates:
        client = clients.get(provider)
        if client is None:
            continue
        outcomes: list[CaseOutcome] = []
        for case in cases:
            outcomes.append(await _run_case(client, model, case, temperature=temperature))
            await asyncio.sleep(pause_s)
        latencies = sorted(outcome.latency_ms for outcome in outcomes if outcome.latency_ms)
        scores.append(
            ModelScore(
                provider=provider,
                model=model,
                cases=len(outcomes),
                schema_valid=sum(1 for o in outcomes if o.outcome in {"ok", "wrong_value"}),
                correct=sum(1 for o in outcomes if o.outcome == "ok"),
                api_errors=sum(1 for o in outcomes if o.outcome == "api_error"),
                median_latency_ms=latencies[len(latencies) // 2] if latencies else 0,
                total_billed_tokens=sum(outcome.billed_tokens for outcome in outcomes),
                outcomes=outcomes,
            )
        )
    return scores


def candidates_from_config(config_dir: Path | None = None) -> list[tuple[str, str, float]]:
    """Return the de-duplicated ``(provider, model, temperature)`` set from ``models.yaml``."""
    config = load_models_config(config_dir)
    seen: dict[tuple[str, str], float] = {}
    for task in ("classify", "extract", "reason", "judge"):
        for candidate in config.candidates(task):
            seen.setdefault((candidate.provider, candidate.model), 0.0)
    return [(provider, model, temperature) for (provider, model), temperature in seen.items()]


def render_summary(scores: Sequence[ModelScore]) -> str:
    """Render a human-readable summary table."""
    lines = [
        "Structured-output reliability (temperature 0, schema-constrained)",
        "",
        f"{'PROVIDER':<10}{'MODEL':<28}{'SCHEMA':<10}{'CORRECT':<10}{'API ERR':<9}"
        f"{'MED ms':<9}TOKENS",
        "-" * 92,
    ]
    for score in scores:
        lines.append(
            f"{score.provider:<10}{score.model:<28}"
            f"{f'{score.schema_valid}/{score.cases}':<10}"
            f"{f'{score.correct}/{score.cases}':<10}"
            f"{score.api_errors:<9}{score.median_latency_ms:<9}{score.total_billed_tokens}"
        )
    return "\n".join(lines)


async def _amain(out_path: Path, pause_s: float) -> int:
    """Async entry point."""
    settings = get_settings()
    settings.require_llm_provider()
    candidates = candidates_from_config(settings.config_dir)
    async with httpx.AsyncClient() as http:
        clients = build_default_clients(settings, http_client=http)
        if not clients:
            print("No LLM adapter is configured; nothing to measure.")
            return 2
        scores = await run_suite(clients, candidates, pause_s=pause_s)
    record = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "harness": "scripts/llm_reliability.py",
        "case_count": len(CASES),
        "note": (
            "Live measurement on the free tiers of the configured providers. Outcomes are "
            "recorded exactly as observed, including API errors such as Gemini's 503 "
            "'high demand'. See docs/API_VIABILITY.md for the provider facts."
        ),
        "cases": [case.model_dump() for case in CASES],
        "scores": [score.model_dump() for score in scores],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(render_summary(scores))
    print(f"\nRecorded to {out_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    parser = argparse.ArgumentParser(description="Structured-output reliability harness.")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("results") / f"llm_reliability_{datetime.now(UTC):%Y-%m-%d}.json",
        help="where to write the recorded result",
    )
    parser.add_argument(
        "--pause",
        type=float,
        default=2.0,
        help="seconds between calls, to stay inside the free-tier per-minute limits",
    )
    args = parser.parse_args(argv)

    if not live_mode_enabled():
        print(
            "This harness makes real API calls and is skipped by default.\n"
            "Re-run with ARA_LIVE=1 to measure:\n"
            "    ARA_LIVE=1 python scripts/llm_reliability.py"
        )
        return 0
    try:
        return asyncio.run(_amain(args.out, args.pause))
    except AraError as exc:
        print(f"Cannot run: {exc}")
        return 2


if __name__ == "__main__":  # pragma: no cover - exercised through main() in tests
    raise SystemExit(main())
