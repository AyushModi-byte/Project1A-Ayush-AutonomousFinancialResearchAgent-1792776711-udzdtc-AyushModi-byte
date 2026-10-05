"""Typed configuration for ARA-1 (PRD §78, Blueprint §4).

Two layers:

* :class:`Settings` — secrets and environment-specific values, read from the process environment
  and ``.env`` by ``pydantic-settings``. Secrets are :class:`~pydantic.SecretStr`, so neither
  ``repr`` nor a structured log line can leak them (SEC-001).
* YAML files under ``config/`` — operational policy that must be changeable without touching
  code: model routing (``models.yaml``), free-tier budgets (``budgets.yaml``) and cache TTLs
  (``ttl.yaml``). Each file is validated by a Pydantic model, so a typo fails loudly at load
  time instead of silently disabling a limit.

Every number in ``budgets.yaml`` traces back to ``docs/API_VIABILITY.md``, which records the URL
and the date it was verified. Nothing here is copied from the source document (CLAUDE.md §0.4).
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Final, Literal, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from ara.errors import ConfigError

__all__ = [
    "BudgetsConfig",
    "LLMProvider",
    "ModelCandidate",
    "ModelsConfig",
    "ProviderBudget",
    "Settings",
    "TaskClass",
    "TtlConfig",
    "get_settings",
    "load_budgets_config",
    "load_models_config",
    "load_ttl_config",
    "project_root",
]

#: Task classes the router dispatches on (P02 requirement 3).
TaskClass = Literal["classify", "extract", "reason", "judge"]

#: LLM providers ARA-1 knows about. Only ``gemini`` and ``groq`` have adapters in P02; the other
#: two are accepted by configuration so a key can be added without a code change
#: (``docs/API_VIABILITY.md`` §10 and §11).
LLMProvider = Literal["gemini", "groq", "openrouter", "mistral"]

#: provider -> (environment variable, :class:`Settings` attribute holding the secret).
_PROVIDER_KEY_FIELDS: Final[dict[str, tuple[str, str]]] = {
    "gemini": ("GOOGLE_API_KEY", "google_api_key"),
    "groq": ("GROQ_API_KEY", "groq_api_key"),
    "openrouter": ("OPENROUTER_API_KEY", "openrouter_api_key"),
    "mistral": ("MISTRAL_API_KEY", "mistral_api_key"),
}


def project_root() -> Path:
    """Return the repository root, derived from this file's location.

    ``ara/config.py`` always sits one directory below the root, so this works for an editable
    install, a test run from any working directory and a packaged script alike.
    """
    return Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Environment-backed settings.

    Provider keys are individually optional: ARA-1 runs offline from cassettes with no key at
    all. :meth:`require_llm_provider` enforces "at least one for live use" at the point of use,
    which keeps test collection and ``--help`` working on a machine with an empty environment.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        # Secrets must not reappear in a validation error message.
        hide_input_in_errors=True,
    )

    # --- LLM providers (at least one required for live runs) ---
    google_api_key: SecretStr | None = Field(
        default=None, description="Gemini API key from Google AI Studio."
    )
    groq_api_key: SecretStr | None = Field(default=None, description="Groq Cloud API key.")
    openrouter_api_key: SecretStr | None = Field(
        default=None, description="OpenRouter key; no adapter ships in P02."
    )
    mistral_api_key: SecretStr | None = Field(
        default=None, description="Mistral key; no adapter ships in P02."
    )

    # --- Data providers ---
    fmp_api_key: SecretStr | None = Field(
        default=None, description="Financial Modeling Prep key (free plan: 250 requests/day)."
    )
    tavily_api_key: SecretStr | None = Field(
        default=None, description="Tavily key (free plan: 1000 credits/month)."
    )
    alphavantage_api_key: SecretStr | None = Field(
        default=None, description="Alpha Vantage key (free plan: 25 requests/day)."
    )
    newsapi_key: SecretStr | None = Field(
        default=None, description="NewsAPI.org key; not adopted, see docs/API_VIABILITY.md §9."
    )

    #: SEC requires a descriptive User-Agent carrying a contact address on every EDGAR request.
    sec_contact_email: str | None = Field(
        default=None, description="Contact address embedded in the EDGAR User-Agent header."
    )
    sec_app_name: str = Field(
        default="ARA-1 Autonomous Financial Research Agent",
        description="Application name embedded in the EDGAR User-Agent header.",
    )

    # --- Paths (relative paths resolve against the repository root) ---
    config_dir: Path = Field(
        default=Path("config"), description="Directory holding the YAML policy files."
    )
    data_dir: Path = Field(
        default=Path("data"), description="Local stores: cache, budget, episodic."
    )
    results_dir: Path = Field(default=Path("results"), description="Run artefacts and reports.")
    chroma_dir: Path = Field(default=Path(".chroma"), description="Chroma persistence directory.")

    # --- Behaviour ---
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    ara_live: bool = Field(
        default=False,
        description="True enables real external calls. Tests and CI leave it false.",
    )
    embedding_model: str = Field(
        default="sentence-transformers/all-MiniLM-L6-v2",
        description="Local sentence-transformers model; final choice benchmarked in P15 (ADR-004).",
    )

    sentiment_backend: Literal["finbert", "vader"] = Field(
        default="finbert",
        description="Preferred local sentiment model for news_sentiment. 'finbert' loads lazily "
        "and falls back to VADER, disclosed, if it cannot; 'vader' skips FinBERT entirely.",
    )

    @field_validator("sec_contact_email")
    @classmethod
    def _validate_email(cls, value: str | None) -> str | None:
        """Reject an address that would make the EDGAR User-Agent header useless."""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if "@" not in cleaned or cleaned.startswith("@") or cleaned.endswith("@"):
            raise ValueError("SEC_CONTACT_EMAIL must be a contact email address")
        return cleaned

    @field_validator("config_dir", "data_dir", "results_dir", "chroma_dir")
    @classmethod
    def _resolve_path(cls, value: Path) -> Path:
        """Resolve a relative path against the repository root."""
        return value if value.is_absolute() else project_root() / value

    # ----------------------------------------------------------------- accessors
    def _secret(self, attribute: str) -> SecretStr | None:
        """Return a secret field by attribute name, typed for mypy."""
        value = getattr(self, attribute)
        return value if isinstance(value, SecretStr) else None

    def configured_llm_providers(self) -> tuple[str, ...]:
        """Return the providers that have a key, in declaration order."""
        return tuple(
            provider
            for provider, (_, attribute) in _PROVIDER_KEY_FIELDS.items()
            if self._secret(attribute) is not None
        )

    def llm_api_key(self, provider: str) -> SecretStr:
        """Return the key for ``provider``.

        Raises:
            ConfigError: If the provider is unknown, or its key is absent.
        """
        entry = _PROVIDER_KEY_FIELDS.get(provider)
        if entry is None:
            known = ", ".join(sorted(_PROVIDER_KEY_FIELDS))
            raise ConfigError(
                f"Unknown LLM provider {provider!r}. Known providers: {known}.",
                context={"provider": provider},
            )
        env_var, attribute = entry
        secret = self._secret(attribute)
        if secret is None:
            raise ConfigError(
                f"LLM provider {provider!r} is not configured. "
                f"Set {env_var} in your .env (see .env.example).",
                context={"provider": provider, "env_var": env_var},
            )
        return secret

    def require_llm_provider(self) -> tuple[str, ...]:
        """Return the configured providers, requiring at least one.

        Raises:
            ConfigError: If no LLM provider key is present.
        """
        providers = self.configured_llm_providers()
        if not providers:
            wanted = ", ".join(env_var for env_var, _ in _PROVIDER_KEY_FIELDS.values())
            raise ConfigError(
                f"No LLM provider is configured. Set at least one of: {wanted} "
                "in your .env (see .env.example).",
                context={"env_vars": wanted},
            )
        return providers

    def require_secret(self, attribute: str, env_var: str, purpose: str) -> SecretStr:
        """Return a required secret field, or explain how to supply it.

        Args:
            attribute: Attribute name on this object.
            env_var: Environment variable the operator must set.
            purpose: What breaks without it, used in the error message.

        Raises:
            ConfigError: If the field is unset.
        """
        secret = self._secret(attribute)
        if secret is None:
            raise ConfigError(
                f"{env_var} is required for {purpose}. Add it to your .env (see .env.example).",
                context={"env_var": env_var},
            )
        return secret

    def sec_user_agent(self) -> str:
        """Build the EDGAR ``User-Agent`` header value SEC's access policy mandates.

        The SEC asks for a declared user agent naming the application and a contact address
        (``docs/API_VIABILITY.md`` §2).

        Raises:
            ConfigError: If ``SEC_CONTACT_EMAIL`` is unset.
        """
        if not self.sec_contact_email:
            raise ConfigError(
                "SEC_CONTACT_EMAIL is required for SEC EDGAR access: the SEC mandates a "
                "descriptive User-Agent with a contact address. Add it to your .env.",
                context={"env_var": "SEC_CONTACT_EMAIL"},
            )
        return f"{self.sec_app_name} {self.sec_contact_email}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide :class:`Settings`, loaded once.

    Tests that need a different environment construct ``Settings(...)`` directly or call
    ``get_settings.cache_clear()``; nothing in ARA-1 reads the environment except this function.
    """
    return Settings()


# --------------------------------------------------------------------------- YAML policy files


_ConfigModelT = TypeVar("_ConfigModelT", bound=BaseModel)


class _StrictModel(BaseModel):
    """Base for YAML-backed models: unknown keys are an error, not a silent no-op."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ModelCandidate(_StrictModel):
    """One (provider, model) option for a task class, tried in list order."""

    provider: LLMProvider
    model: str
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    max_output_tokens: int = Field(default=1024, gt=0)
    timeout_s: float = Field(default=60.0, gt=0.0)
    #: Free-form note, normally the evidence for choosing this model.
    note: str | None = None


class ModelsConfig(_StrictModel):
    """``config/models.yaml`` — model routing by task class (P02 requirement 3)."""

    version: int = 1
    #: Ordered candidates per task class. The first whose provider has a key and answers wins.
    routes: dict[TaskClass, list[ModelCandidate]]

    @model_validator(mode="after")
    def _check_routes(self) -> ModelsConfig:
        """Every task class needs at least one candidate, or routing silently dead-ends."""
        required: tuple[TaskClass, ...] = ("classify", "extract", "reason", "judge")
        missing = [task for task in required if not self.routes.get(task)]
        if missing:
            raise ValueError(f"models.yaml: no candidates for task class(es) {missing}")
        return self

    def candidates(self, task: TaskClass) -> tuple[ModelCandidate, ...]:
        """Return the ordered candidates for ``task``."""
        return tuple(self.routes[task])


class ProviderBudget(_StrictModel):
    """Verified free-tier limits for one provider.

    ``None`` means "not published by the provider", never "unlimited". ``docs/API_VIABILITY.md``
    §13 explains how the governor treats an unknown limit.
    """

    requests_per_minute: float | None = Field(default=None, gt=0)
    requests_per_day: int | None = Field(default=None, gt=0)
    tokens_per_minute: int | None = Field(default=None, gt=0)
    tokens_per_day: int | None = Field(default=None, gt=0)
    credits_per_month: int | None = Field(default=None, gt=0)
    requests_per_second: float | None = Field(default=None, gt=0)
    #: False keeps a documented-but-unusable dependency switched off (e.g. GDELT).
    enabled: bool = True
    #: Where the numbers came from: a section of docs/API_VIABILITY.md.
    evidence: str


class BudgetsConfig(_StrictModel):
    """``config/budgets.yaml`` — per-provider quotas and per-report call caps (ADR-006/ADR-007)."""

    version: int = 1
    verified_on: str
    providers: dict[str, ProviderBudget]
    #: Logical tool-call cap per report type (ADR-007: retries are budgeted separately).
    logical_call_caps: dict[str, int]
    #: Separate allowance for retry and fallback attempts.
    attempt_multiplier: float = Field(default=2.0, ge=1.0)
    #: Wall-clock SLA per urgency level, in seconds (PRD §7; source B4.1, ledger B-16).
    urgency_sla_seconds: dict[str, int] = Field(default_factory=dict)
    #: LLM token allowance for one research task (ADR-007).
    task_token_budget: int = Field(default=25_000, gt=0)
    #: Ceiling on physical attempts within one logical call, so one flaky tool cannot spend the
    #: whole attempt allowance (ERR-001 allows at most 5).
    max_attempts_per_call: int = Field(default=5, ge=1)

    @model_validator(mode="after")
    def _check_caps(self) -> BudgetsConfig:
        """Reject non-positive caps: a zero cap would silently forbid every call."""
        bad = sorted(name for name, cap in self.logical_call_caps.items() if cap < 1)
        if bad:
            raise ValueError(
                f"budgets.yaml: logical_call_caps must be >= 1, got 0 or less for {bad}"
            )
        bad_sla = sorted(name for name, sla in self.urgency_sla_seconds.items() if sla < 1)
        if bad_sla:
            raise ValueError(f"budgets.yaml: urgency_sla_seconds must be >= 1 for {bad_sla}")
        return self

    def logical_call_cap(self, report_type: str) -> int:
        """Return the logical-call cap for ``report_type``.

        Raises:
            ConfigError: If the report type has no cap. Defaulting here would let a new report type
                run with an unintended allowance, which is the opposite of what a budget is for.
        """
        try:
            return self.logical_call_caps[report_type]
        except KeyError as exc:
            known = ", ".join(sorted(self.logical_call_caps))
            raise ConfigError(
                f"No logical-call cap configured for report type {report_type!r}. "
                f"Add it to config/budgets.yaml. Known types: {known}.",
                context={"report_type": report_type},
            ) from exc

    def sla_seconds(self, urgency: str) -> int:
        """Return the SLA for ``urgency`` in seconds.

        Raises:
            ConfigError: If the urgency level has no SLA.
        """
        try:
            return self.urgency_sla_seconds[urgency]
        except KeyError as exc:
            known = ", ".join(sorted(self.urgency_sla_seconds))
            raise ConfigError(
                f"No SLA configured for urgency {urgency!r}. Add it to config/budgets.yaml. "
                f"Known levels: {known}.",
                context={"urgency": urgency},
            ) from exc

    def provider(self, name: str) -> ProviderBudget:
        """Return the budget for ``name``.

        Raises:
            ConfigError: If the provider has no budget entry, which would mean an unmetered
                external call.
        """
        try:
            return self.providers[name]
        except KeyError as exc:
            known = ", ".join(sorted(self.providers))
            raise ConfigError(
                f"No budget configured for provider {name!r}; every external call must be "
                f"metered. Add it to config/budgets.yaml. Known providers: {known}.",
                context={"provider": name},
            ) from exc


class TtlConfig(_StrictModel):
    """``config/ttl.yaml`` — cache lifetimes in seconds, keyed by cache class."""

    version: int = 1
    #: ``None`` means "never cache"; a positive number is a lifetime in seconds.
    ttl_seconds: dict[str, int | None]
    default_ttl_seconds: int = Field(default=86_400, gt=0)

    def for_class(self, cache_class: str) -> int | None:
        """Return the TTL for ``cache_class``, falling back to the default."""
        if cache_class in self.ttl_seconds:
            return self.ttl_seconds[cache_class]
        return self.default_ttl_seconds


def _load_yaml_mapping(path: Path) -> dict[str, Any]:
    """Read a YAML file that must contain a mapping at the top level.

    Raises:
        ConfigError: If the file is missing, unparsable, or not a mapping.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(
            f"Configuration file {path} is missing. Restore it from git or copy the template "
            "documented in ARCHITECTURE_BLUEPRINT.md §13.",
            context={"path": str(path)},
        ) from exc
    except OSError as exc:
        raise ConfigError(
            f"Configuration file {path} could not be read: {exc.strerror}.",
            context={"path": str(path)},
        ) from exc
    try:
        parsed = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(
            f"Configuration file {path} is not valid YAML: {exc}.", context={"path": str(path)}
        ) from exc
    if not isinstance(parsed, dict):
        raise ConfigError(
            f"Configuration file {path} must contain a mapping at the top level, "
            f"found {type(parsed).__name__}.",
            context={"path": str(path)},
        )
    return parsed


def _load_config_file(model: type[_ConfigModelT], path: Path) -> _ConfigModelT:
    """Load and validate one YAML policy file.

    Raises:
        ConfigError: If the file is missing, unparsable or fails validation.
    """
    data = _load_yaml_mapping(path)
    try:
        return model.model_validate(data)
    except ValueError as exc:
        raise ConfigError(
            f"Configuration file {path} is invalid: {exc}", context={"path": str(path)}
        ) from exc


def _config_path(filename: str, config_dir: Path | None) -> Path:
    directory = config_dir if config_dir is not None else get_settings().config_dir
    return directory / filename


def load_models_config(config_dir: Path | None = None) -> ModelsConfig:
    """Load ``config/models.yaml``."""
    return _load_config_file(ModelsConfig, _config_path("models.yaml", config_dir))


def load_budgets_config(config_dir: Path | None = None) -> BudgetsConfig:
    """Load ``config/budgets.yaml``."""
    return _load_config_file(BudgetsConfig, _config_path("budgets.yaml", config_dir))


def load_ttl_config(config_dir: Path | None = None) -> TtlConfig:
    """Load ``config/ttl.yaml``."""
    return _load_config_file(TtlConfig, _config_path("ttl.yaml", config_dir))


def live_mode_enabled() -> bool:
    """Return True when real external calls are allowed.

    Reads the environment directly rather than cached settings, so a test that sets
    ``ARA_LIVE`` sees the change immediately.
    """
    return os.environ.get("ARA_LIVE", "").strip().lower() in {"1", "true", "yes", "on"}
