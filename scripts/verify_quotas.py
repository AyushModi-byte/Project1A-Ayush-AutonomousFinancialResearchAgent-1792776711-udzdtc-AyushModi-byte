"""Check API keys and report remaining free-tier quota (Blueprint §15 R10).

Run this at the start of every live session. Free tiers drift, and a run that dies halfway through
Challenge 4 because Tavily is out of credits wastes more quota than the check costs.

Offline (the default) it only reports which keys are present — it opens no socket, so it is safe in
CI::

    python scripts/verify_quotas.py

Live, it asks each provider what it will admit to::

    ARA_LIVE=1 python scripts/verify_quotas.py

What each provider exposes was verified on 2026-10-01 (docs/API_VIABILITY.md):

==============  =========================================================================
Provider        Live check
==============  =========================================================================
groq            ``POST /chat/completions`` (1 token) → ``x-ratelimit-remaining-*`` headers
tavily          ``GET /usage`` → exact remaining credits, costs no credit
gemini          ``GET /v1beta/models`` → key validity only; quota is not exposed by the API
fmp             ``GET /stable/profile`` → key validity only; no quota headers (costs 1 of 250)
openrouter      ``GET /api/v1/key`` → ``free_model_daily_requests.remaining``
alphavantage    ``GET /query?function=GLOBAL_QUOTE`` → key validity; quota not exposed
sec             no key; verifies ``SEC_CONTACT_EMAIL`` is set for the mandatory User-Agent
==============  =========================================================================

Exit codes: ``0`` every configured dependency answered · ``1`` at least one failed · ``2`` the
configuration itself is unusable.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Final

import httpx

from ara.config import Settings, get_settings, live_mode_enabled
from ara.errors import AraError, ConfigError

__all__ = ["QuotaReport", "check_all", "main", "render_table"]

_TIMEOUT_S: Final[float] = 30.0

#: provider -> (environment variable, verdict from docs/API_VIABILITY.md).
_DEPENDENCIES: Final[tuple[tuple[str, str, str], ...]] = (
    ("gemini", "GOOGLE_API_KEY", "REQUIRED (one LLM of)"),
    ("groq", "GROQ_API_KEY", "REQUIRED (one LLM of)"),
    ("openrouter", "OPENROUTER_API_KEY", "OPTIONAL"),
    ("mistral", "MISTRAL_API_KEY", "OPTIONAL"),
    ("fmp", "FMP_API_KEY", "RECOMMENDED"),
    ("tavily", "TAVILY_API_KEY", "RECOMMENDED"),
    ("alphavantage", "ALPHAVANTAGE_API_KEY", "OPTIONAL"),
    ("newsapi", "NEWSAPI_KEY", "OPTIONAL (not adopted)"),
    ("sec", "SEC_CONTACT_EMAIL", "REQUIRED (no key)"),
)

#: Settings attribute holding each dependency's credential.
_CREDENTIAL_ATTR: Final[dict[str, str]] = {
    "gemini": "google_api_key",
    "groq": "groq_api_key",
    "openrouter": "openrouter_api_key",
    "mistral": "mistral_api_key",
    "fmp": "fmp_api_key",
    "tavily": "tavily_api_key",
    "alphavantage": "alphavantage_api_key",
    "newsapi": "newsapi_key",
}


@dataclass(slots=True)
class QuotaReport:
    """One dependency's verdict.

    Attributes:
        provider: Dependency identifier.
        env_var: Environment variable that supplies its credential.
        classification: Verdict from ``docs/API_VIABILITY.md``.
        configured: Whether a credential is present.
        status: ``ok``, ``failed``, ``skipped`` (not configured) or ``not-checked`` (offline).
        quota: Provider-reported quota figures; empty when the provider exposes none.
        detail: Human-readable note, including the reason for a failure.
    """

    provider: str
    env_var: str
    classification: str
    configured: bool
    status: str
    quota: dict[str, str] = field(default_factory=dict)
    detail: str = ""

    @property
    def failed(self) -> bool:
        """Return True when a configured dependency did not answer."""
        return self.status == "failed"


async def check_all(settings: Settings, *, live: bool) -> list[QuotaReport]:
    """Check every known dependency and return one report per dependency.

    Args:
        settings: Loaded settings.
        live: Perform real network calls. False reports key presence only.
    """
    reports = [
        _offline_report(settings, provider, env_var, verdict)
        for provider, env_var, verdict in _DEPENDENCIES
    ]
    if not live:
        return reports
    checks: dict[
        str, Callable[[httpx.AsyncClient, Settings], Awaitable[tuple[dict[str, str], str]]]
    ] = {
        "gemini": _check_gemini,
        "groq": _check_groq,
        "tavily": _check_tavily,
        "fmp": _check_fmp,
        "openrouter": _check_openrouter,
        "alphavantage": _check_alphavantage,
    }
    async with httpx.AsyncClient(timeout=_TIMEOUT_S) as client:
        for report in reports:
            if not report.configured or report.provider not in checks:
                continue
            try:
                quota, detail = await checks[report.provider](client, settings)
            except (httpx.HTTPError, AraError, ValueError) as exc:
                report.status = "failed"
                report.detail = f"{type(exc).__name__}: {exc}"
            else:
                report.status = "ok"
                report.quota = quota
                report.detail = detail
    return reports


def _offline_report(
    settings: Settings, provider: str, env_var: str, classification: str
) -> QuotaReport:
    """Build the key-presence report for one dependency."""
    if provider == "sec":
        configured = bool(settings.sec_contact_email)
        detail = (
            f"User-Agent: {settings.sec_user_agent()}"
            if configured
            else "required for EDGAR: the SEC mandates a contact address in the User-Agent"
        )
        return QuotaReport(
            provider=provider,
            env_var=env_var,
            classification=classification,
            configured=configured,
            status="ok" if configured else "skipped",
            detail=detail,
        )
    secret = getattr(settings, _CREDENTIAL_ATTR[provider], None)
    configured = secret is not None
    return QuotaReport(
        provider=provider,
        env_var=env_var,
        classification=classification,
        configured=configured,
        status="not-checked" if configured else "skipped",
        detail="" if configured else "no key configured",
    )


# --------------------------------------------------------------------------- live checks
async def _check_gemini(
    client: httpx.AsyncClient, settings: Settings
) -> tuple[dict[str, str], str]:
    """Verify the Gemini key. The API exposes no quota figures (docs/API_VIABILITY.md §3)."""
    response = await client.get(
        "https://generativelanguage.googleapis.com/v1beta/models",
        params={"key": settings.llm_api_key("gemini").get_secret_value(), "pageSize": "200"},
    )
    _raise_for_status(response, "gemini")
    payload = response.json()
    models = payload.get("models", []) if isinstance(payload, dict) else []
    callable_models = [
        str(entry.get("name", "")).removeprefix("models/")
        for entry in models
        if isinstance(entry, dict)
        and "generateContent" in entry.get("supportedGenerationMethods", [])
    ]
    return (
        {"models_with_generateContent": str(len(callable_models))},
        "key valid; quota is per project and visible only in AI Studio",
    )


async def _check_groq(client: httpx.AsyncClient, settings: Settings) -> tuple[dict[str, str], str]:
    """Read Groq's rate-limit headers, which every response carries."""
    response = await client.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {settings.llm_api_key('groq').get_secret_value()}"},
        json={
            "model": "qwen/qwen3.8-27b",
            "messages": [{"role": "user", "content": "ok"}],
            "max_completion_tokens": 1,
            "temperature": 0,
        },
    )
    quota = {
        name.lower().removeprefix("x-ratelimit-"): value
        for name, value in response.headers.items()
        if name.lower().startswith("x-ratelimit")
    }
    # A 429 still carries the headers, which is exactly the information we came for.
    if response.status_code == 429:
        return quota, "quota exhausted right now (HTTP 429); headers still report the limits"
    _raise_for_status(response, "groq")
    return quota, "limit-requests is RPD, limit-tokens is TPM (costs 1 request of 1000)"


async def _check_tavily(
    client: httpx.AsyncClient, settings: Settings
) -> tuple[dict[str, str], str]:
    """Read Tavily's exact remaining credits, which costs no credit."""
    secret = settings.require_secret("tavily_api_key", "TAVILY_API_KEY", "Tavily web search")
    response = await client.get(
        "https://api.tavily.com/usage",
        headers={"Authorization": f"Bearer {secret.get_secret_value()}"},
    )
    _raise_for_status(response, "tavily")
    payload = response.json()
    account = payload.get("account", {}) if isinstance(payload, dict) else {}
    used = _as_int(account.get("plan_usage"))
    limit = _as_int(account.get("plan_limit"))
    quota = {
        "plan": str(account.get("current_plan", "unknown")),
        "used": str(used),
        "limit": str(limit),
        "remaining": str(max(limit - used, 0)),
    }
    return quota, "credits reset monthly"


async def _check_fmp(client: httpx.AsyncClient, settings: Settings) -> tuple[dict[str, str], str]:
    """Verify the FMP key. No quota headers exist, so the 250/day budget is counted locally."""
    secret = settings.require_secret("fmp_api_key", "FMP_API_KEY", "Financial Modeling Prep")
    response = await client.get(
        "https://financialmodelingprep.com/stable/profile",
        params={"symbol": "MSFT", "apikey": secret.get_secret_value()},
    )
    _raise_for_status(response, "fmp")
    return (
        {"documented_requests_per_day": "250"},
        "key valid; no quota headers, so the governor counts locally (cost 1 of 250)",
    )


async def _check_openrouter(
    client: httpx.AsyncClient, settings: Settings
) -> tuple[dict[str, str], str]:
    """Read OpenRouter's free-model daily counter from ``GET /api/v1/key``."""
    response = await client.get(
        "https://openrouter.ai/api/v1/key",
        headers={
            "Authorization": f"Bearer {settings.llm_api_key('openrouter').get_secret_value()}"
        },
    )
    _raise_for_status(response, "openrouter")
    payload = response.json()
    data = payload.get("data", {}) if isinstance(payload, dict) else {}
    free = data.get("free_model_daily_requests", {})
    quota = {
        key: str(free.get(key)) for key in ("used", "limit", "remaining") if isinstance(free, dict)
    }
    return quota, "free-model requests per UTC day"


async def _check_alphavantage(
    client: httpx.AsyncClient, settings: Settings
) -> tuple[dict[str, str], str]:
    """Verify the Alpha Vantage key. A rejected call returns 200 with an explanatory body."""
    secret = settings.require_secret(
        "alphavantage_api_key", "ALPHAVANTAGE_API_KEY", "Alpha Vantage"
    )
    response = await client.get(
        "https://www.alphavantage.co/query",
        params={
            "function": "GLOBAL_QUOTE",
            "symbol": "MSFT",
            "apikey": secret.get_secret_value(),
        },
    )
    _raise_for_status(response, "alphavantage")
    payload = response.json()
    if isinstance(payload, dict) and ("Note" in payload or "Information" in payload):
        raise ValueError(str(payload.get("Note") or payload.get("Information"))[:200])
    return {"documented_requests_per_day": "25"}, "key valid (cost 1 of 25)"


def _raise_for_status(response: httpx.Response, provider: str) -> None:
    """Raise a readable error for a non-2xx response, without echoing credentials.

    Raises:
        ValueError: With the provider's own message, truncated.
    """
    if response.status_code < 400:
        return
    body = " ".join(response.text.split())[:200]
    raise ValueError(f"{provider} returned HTTP {response.status_code}: {body}")


def _as_int(value: object) -> int:
    """Coerce a provider-reported count to an int, defaulting to 0."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return int(value)


# --------------------------------------------------------------------------- rendering
def render_table(reports: list[QuotaReport], *, live: bool) -> str:
    """Render the reports as a fixed-width table."""
    header = f"ARA-1 quota check ({'LIVE' if live else 'offline: key presence only'})"
    lines = [header, "=" * len(header), ""]
    widths = (14, 22, 12, 11)
    lines.append(
        f"{'PROVIDER':<{widths[0]}}{'ENV VAR':<{widths[1]}}"
        f"{'CLASS':<{widths[2]}}{'STATUS':<{widths[3]}}DETAIL"
    )
    lines.append("-" * 100)
    for report in reports:
        quota = " ".join(f"{key}={value}" for key, value in report.quota.items())
        detail = " | ".join(part for part in (quota, report.detail) if part)
        lines.append(
            f"{report.provider:<{widths[0]}}{report.env_var:<{widths[1]}}"
            f"{report.classification.split(' ')[0]:<{widths[2]}}"
            f"{report.status:<{widths[3]}}{detail}"
        )
    lines.append("")
    if not live:
        lines.append(
            "Re-run with ARA_LIVE=1 to read real remaining quota where a provider exposes it."
        )
    failures = [report.provider for report in reports if report.failed]
    if failures:
        lines.append(f"FAILED: {', '.join(failures)}")
    lines.append("Limits and evidence: docs/API_VIABILITY.md (verified 2026-10-01).")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns the process exit code."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--json", action="store_true", help="emit machine-readable JSON instead of a table"
    )
    parser.add_argument(
        "--require-llm",
        action="store_true",
        help="exit non-zero unless at least one LLM provider key is configured",
    )
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
    except ValueError as exc:  # pydantic validation of the environment itself
        print(f"Configuration is invalid: {exc}", file=sys.stderr)
        return 2

    live = live_mode_enabled()
    if args.require_llm:
        try:
            settings.require_llm_provider()
        except ConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2

    reports = asyncio.run(check_all(settings, live=live))
    if args.json:
        print(json.dumps([_report_as_dict(report) for report in reports], indent=2))
    else:
        print(render_table(reports, live=live))
    return 1 if any(report.failed for report in reports) else 0


def _report_as_dict(report: QuotaReport) -> dict[str, object]:
    """Serialise one report for ``--json``."""
    return {
        "provider": report.provider,
        "env_var": report.env_var,
        "classification": report.classification,
        "configured": report.configured,
        "status": report.status,
        "quota": report.quota,
        "detail": report.detail,
    }


if __name__ == "__main__":  # pragma: no cover - exercised through main() in tests
    raise SystemExit(main())
