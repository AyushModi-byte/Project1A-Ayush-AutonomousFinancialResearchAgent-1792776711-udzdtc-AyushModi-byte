"""Doubles for the fallback-chain tests (P34): a scripted runner and a validating registry.

The walker's collaborators are a runner (what performs one logical call) and a registry (what
validates a variant's arguments). The registry here validates against the REAL argument models of
the four tools whose chains have variants, so a variant that the real tool would reject is rejected
here too; only the tool execution is scripted.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, cast

from pydantic import BaseModel, ValidationError

from ara.errors import SchemaValidationError
from ara.models.enums import AttemptOutcome, DocType, ToolStatus
from ara.models.evidence import AttemptRecord, ToolResult
from ara.models.primitives import Provenance
from tests.unit.query_support import FixedClock
from tools.earnings_transcript import EarningsTranscriptTool
from tools.financial_api import FinancialDataApiTool
from tools.sec_edgar import SecFilingSearchTool
from tools.tool_registry import ToolRegistry
from tools.web_search import WebSearchTool

MODELS: dict[str, type[BaseModel]] = {
    "financial_data_api": FinancialDataApiTool.input_model,
    "web_search": WebSearchTool.input_model,
    "earnings_transcript": EarningsTranscriptTool.input_model,
    "sec_filing_search": SecFilingSearchTool.input_model,
}
NOW = FixedClock().now()

FDA = {
    "ticker": "MSFT",
    "statement_type": "income",
    "period": "annual",
    "years": 3,
    "providers": ["fmp"],
}

Responder = Callable[[str, dict[str, Any]], ToolResult | BaseException]


class _NoArgs(BaseModel):
    """Arguments of a tool the chain tests do not vary."""


class ShimRegistry:
    """Validates arguments against the real input models; nothing else of a registry."""

    def validate_args(self, name: str, args: Mapping[str, Any]) -> BaseModel:
        if name not in MODELS:
            return _NoArgs()  # a tool whose arguments the chain tests do not vary
        try:
            return MODELS[name].model_validate(dict(args))
        except ValidationError as exc:
            raise SchemaValidationError(
                f"{name}: {exc.errors()[0]['msg']}", context={"tool": name}
            ) from exc


def registry() -> ToolRegistry:
    """The shim, typed as the registry the walker asks for."""
    return cast(ToolRegistry, ShimRegistry())


def ok(tool: str, *, penalty: float = 0.0, cache_hit: bool = False) -> ToolResult:
    """A successful result with the one real attempt a network call records."""
    return ToolResult(
        tool=tool,
        status=ToolStatus.OK,
        data={"rows": 3},
        provenance=(
            Provenance(
                tool=tool,
                doc_type=DocType.CALCULATION,
                tier=1,
                retrieved_at=NOW,
                url="https://x.test/a",
            ),
        ),
        attempts=()
        if cache_hit
        else (AttemptRecord(attempt=1, tool=tool, outcome=AttemptOutcome.SUCCESS, latency_ms=5),),
        cache_hit=cache_hit,
        confidence_penalty=penalty,
    )


def failed(tool: str, kind: str = "outage", *, tries: int = 1, message: str = "503") -> ToolResult:
    """A failed result whose trail records ``tries`` failed attempts of ``kind``."""
    outcome, cls = {
        "outage": (AttemptOutcome.SERVER_ERROR, "transient"),
        "timeout": (AttemptOutcome.TIMEOUT, "transient"),
        "missing": (AttemptOutcome.DATA_QUALITY, "quality"),
        "stale": (AttemptOutcome.DATA_QUALITY, "quality"),
        "auth": (AttemptOutcome.AUTH_ERROR, "permanent"),
        "malformed": (AttemptOutcome.MALFORMED, "permanent"),
        "circuit_open": (AttemptOutcome.CIRCUIT_OPEN, "transient"),
        "budget_exhausted": (AttemptOutcome.BUDGET_EXHAUSTED, "quota"),
        "quota_exhausted": (AttemptOutcome.BUDGET_EXHAUSTED, "quota"),
    }[kind]
    return ToolResult(
        tool=tool,
        status=ToolStatus.ERROR,
        error=message,
        attempts=tuple(
            AttemptRecord(
                attempt=i,
                tool=tool,
                outcome=outcome,
                error_class=cls,
                error_kind=kind,
                message=message,
                delay_ms=0,
            )
            for i in range(1, tries + 1)
        ),
    )


class ScriptedRunner:
    """A :class:`~tools.executor.ToolRunner` answering from a function and recording each call."""

    def __init__(self, responder: Responder) -> None:
        self._responder = responder
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def execute(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        cache_class: str | None = None,
        bypass_cache: bool = False,
    ) -> ToolResult:
        del cache_class, bypass_cache
        self.calls.append((name, dict(args)))
        answer = self._responder(name, dict(args))
        if isinstance(answer, BaseException):
            raise answer
        return answer

    @property
    def providers(self) -> list[Any]:
        """The ``providers`` argument of each call, in order."""
        return [a.get("providers") for _, a in self.calls]
