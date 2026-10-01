"""Tests for ara.config: environment loading, secret hygiene and YAML policy validation."""

from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import SecretStr

from ara.config import (
    BudgetsConfig,
    ModelsConfig,
    Settings,
    TtlConfig,
    get_settings,
    live_mode_enabled,
    load_budgets_config,
    load_models_config,
    load_ttl_config,
    project_root,
)
from ara.errors import ConfigError

DUMMY_CREDENTIAL = "sk-test-not-a-real-key-7f3a9d"


# --------------------------------------------------------------------------- environment
def test_defaults_require_no_environment(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings()
    assert settings.configured_llm_providers() == ()
    assert settings.ara_live is False
    assert settings.log_level == "INFO"


def test_env_var_overrides_field(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", DUMMY_CREDENTIAL)
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("ARA_LIVE", "1")
    settings = make_settings()
    assert settings.configured_llm_providers() == ("groq",)
    assert settings.log_level == "DEBUG"
    assert settings.ara_live is True
    assert settings.llm_api_key("groq").get_secret_value() == DUMMY_CREDENTIAL


def test_env_var_names_are_case_insensitive(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("google_api_key", DUMMY_CREDENTIAL)
    assert make_settings().configured_llm_providers() == ("gemini",)


def test_provider_order_is_declaration_order(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", DUMMY_CREDENTIAL)
    monkeypatch.setenv("GOOGLE_API_KEY", DUMMY_CREDENTIAL)
    assert make_settings().configured_llm_providers() == ("gemini", "groq")


def test_unknown_env_vars_are_ignored(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("TOTALLY_UNRELATED_SETTING", "x")
    make_settings()  # extra="ignore": must not raise


def test_dotenv_on_disk_is_not_read_by_tests(make_settings: Callable[..., Settings]) -> None:
    """The isolation contract itself: a developer's real .env must never leak into a test."""
    assert make_settings().configured_llm_providers() == ()


# --------------------------------------------------------------------------- secret hygiene
def test_secret_never_appears_in_repr_or_str(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("GOOGLE_API_KEY", DUMMY_CREDENTIAL)
    monkeypatch.setenv("FMP_API_KEY", DUMMY_CREDENTIAL)
    monkeypatch.setenv("TAVILY_API_KEY", DUMMY_CREDENTIAL)
    settings = make_settings()
    for rendering in (repr(settings), str(settings), settings.model_dump_json()):
        assert DUMMY_CREDENTIAL not in rendering
    assert "**********" in repr(settings)


def test_secret_requires_explicit_unwrap(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", DUMMY_CREDENTIAL)
    secret = make_settings().llm_api_key("groq")
    assert isinstance(secret, SecretStr)
    assert DUMMY_CREDENTIAL not in repr(secret)
    assert secret.get_secret_value() == DUMMY_CREDENTIAL


# --------------------------------------------------------------------------- required values
def test_missing_provider_key_raises_actionable_config_error(
    make_settings: Callable[..., Settings],
) -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings().llm_api_key("gemini")
    message = str(excinfo.value)
    assert "GOOGLE_API_KEY" in message
    assert ".env" in message
    assert excinfo.value.transient is False


def test_unknown_provider_lists_known_providers(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(ConfigError, match="Unknown LLM provider"):
        make_settings().llm_api_key("palantir-llm")


def test_require_llm_provider_names_every_accepted_variable(
    make_settings: Callable[..., Settings],
) -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings().require_llm_provider()
    message = str(excinfo.value)
    for env_var in ("GOOGLE_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "MISTRAL_API_KEY"):
        assert env_var in message


def test_require_llm_provider_accepts_a_single_key(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("MISTRAL_API_KEY", DUMMY_CREDENTIAL)
    assert make_settings().require_llm_provider() == ("mistral",)


def test_require_secret_explains_the_purpose(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings().require_secret("tavily_api_key", "TAVILY_API_KEY", "Tavily web search")
    assert "Tavily web search" in str(excinfo.value)


# --------------------------------------------------------------------------- SEC user agent
def test_sec_user_agent_combines_app_name_and_contact(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "research@example.com")
    monkeypatch.setenv("SEC_APP_NAME", "ARA-1 Test")
    assert make_settings().sec_user_agent() == "ARA-1 Test research@example.com"


def test_sec_user_agent_without_contact_is_a_config_error(
    make_settings: Callable[..., Settings],
) -> None:
    with pytest.raises(ConfigError) as excinfo:
        make_settings().sec_user_agent()
    assert "SEC_CONTACT_EMAIL" in str(excinfo.value)


@pytest.mark.parametrize("bad", ["not-an-email", "@example.com", "user@"])
def test_sec_contact_email_must_look_like_an_address(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings], bad: str
) -> None:
    monkeypatch.setenv("SEC_CONTACT_EMAIL", bad)
    with pytest.raises(ValueError, match="SEC_CONTACT_EMAIL"):
        make_settings()


def test_blank_sec_contact_email_is_treated_as_absent(
    monkeypatch: pytest.MonkeyPatch, make_settings: Callable[..., Settings]
) -> None:
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "   ")
    assert make_settings().sec_contact_email is None


# --------------------------------------------------------------------------- paths & caching
def test_relative_paths_resolve_against_the_repository_root(
    make_settings: Callable[..., Settings],
) -> None:
    settings = make_settings()
    assert settings.config_dir == project_root() / "config"
    assert settings.config_dir.is_absolute()


def test_absolute_paths_are_left_alone(
    tmp_path: Path, make_settings: Callable[..., Settings]
) -> None:
    assert make_settings(config_dir=tmp_path).config_dir == tmp_path


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "WARNING")
    first = get_settings()
    monkeypatch.setenv("LOG_LEVEL", "ERROR")
    assert get_settings() is first
    get_settings.cache_clear()
    assert get_settings().log_level == "ERROR"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1", True),
        ("true", True),
        ("TRUE", True),
        ("yes", True),
        ("on", True),
        ("0", False),
        ("false", False),
        ("", False),
        ("maybe", False),
    ],
)
def test_live_mode_reads_the_environment_directly(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: bool
) -> None:
    monkeypatch.setenv("ARA_LIVE", value)
    assert live_mode_enabled() is expected


def test_live_mode_is_off_when_unset() -> None:
    assert live_mode_enabled() is False


# --------------------------------------------------------------------------- shipped YAML
def test_repository_models_yaml_is_valid(repo_config_dir: Path) -> None:
    config = load_models_config(repo_config_dir)
    for task in ("classify", "extract", "reason", "judge"):
        candidates = config.candidates(task)
        assert candidates, f"no candidates for {task}"
        assert all(candidate.provider in {"gemini", "groq"} for candidate in candidates), (
            "P02 ships adapters for gemini and groq only"
        )


def test_judge_leads_with_a_different_provider_than_reason(repo_config_dir: Path) -> None:
    """Blueprint §11 asks the judge to use a different model family from the generator."""
    config = load_models_config(repo_config_dir)
    assert config.candidates("judge")[0].provider != config.candidates("reason")[0].provider


def test_judge_candidates_are_deterministic(repo_config_dir: Path) -> None:
    config = load_models_config(repo_config_dir)
    assert all(candidate.temperature == 0.0 for candidate in config.candidates("judge"))


def test_repository_budgets_yaml_is_valid_and_cites_evidence(repo_config_dir: Path) -> None:
    budgets = load_budgets_config(repo_config_dir)
    assert budgets.verified_on == "2026-10-01"
    assert budgets.provider("groq").tokens_per_minute == 8000
    assert budgets.provider("groq").requests_per_day == 1000
    assert budgets.provider("sec").requests_per_second == 5
    assert budgets.provider("tavily").credits_per_month == 1000
    assert budgets.provider("fmp").requests_per_day == 250
    # Gemini publishes no per-model free-tier quota, so it must stay null rather than invented.
    assert budgets.provider("gemini").requests_per_day is None
    # GDELT returned 429 from this host, so it ships disabled.
    assert budgets.provider("gdelt").enabled is False
    for name, entry in budgets.providers.items():
        assert entry.evidence.startswith("API_VIABILITY.md"), f"{name} cites no evidence"


def test_unbudgeted_provider_is_a_config_error(repo_config_dir: Path) -> None:
    budgets = load_budgets_config(repo_config_dir)
    with pytest.raises(ConfigError, match="every external call must be metered"):
        budgets.provider("some-new-api")


def test_repository_ttl_yaml_is_valid(repo_config_dir: Path) -> None:
    ttl = load_ttl_config(repo_config_dir)
    assert ttl.for_class("sec_filing") == 2_592_000
    assert ttl.for_class("news_sentiment") == 21_600
    assert ttl.for_class("calculation") is None
    assert ttl.for_class("an_unknown_class") == ttl.default_ttl_seconds


def test_logical_call_caps_cover_the_report_types(repo_config_dir: Path) -> None:
    budgets = load_budgets_config(repo_config_dir)
    assert budgets.logical_call_caps["single_company_brief"] == 20
    assert budgets.attempt_multiplier >= 1.0


# --------------------------------------------------------------------------- YAML failure paths
def test_missing_config_file_is_an_actionable_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as excinfo:
        load_models_config(tmp_path)
    assert "models.yaml" in str(excinfo.value)
    assert "missing" in str(excinfo.value)


def test_malformed_yaml_is_reported_as_config_error(tmp_path: Path) -> None:
    (tmp_path / "ttl.yaml").write_text("ttl_seconds: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_ttl_config(tmp_path)


def test_non_mapping_yaml_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "budgets.yaml").write_text("- just\n- a\n- list\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapping at the top level"):
        load_budgets_config(tmp_path)


def test_unknown_key_in_yaml_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "ttl.yaml").write_text(
        "ttl_seconds: {sec_filing: 100}\nunexpected_key: 1\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="invalid"):
        load_ttl_config(tmp_path)


def test_models_yaml_missing_a_task_class_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "models.yaml").write_text(
        "routes:\n  classify:\n    - {provider: groq, model: m}\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="no candidates for task class"):
        load_models_config(tmp_path)


def test_models_yaml_rejects_an_unknown_provider(tmp_path: Path) -> None:
    routes = "\n".join(
        f"  {task}:\n    - {{provider: {'acme' if task == 'classify' else 'groq'}, model: m}}"
        for task in ("classify", "extract", "reason", "judge")
    )
    (tmp_path / "models.yaml").write_text(f"routes:\n{routes}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid"):
        load_models_config(tmp_path)


def test_budget_rejects_a_zero_limit(tmp_path: Path) -> None:
    (tmp_path / "budgets.yaml").write_text(
        'verified_on: "2026-10-01"\nproviders:\n  groq:\n    requests_per_day: 0\n'
        '    evidence: "API_VIABILITY.md §4"\nlogical_call_caps: {brief: 20}\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="invalid"):
        load_budgets_config(tmp_path)


def test_config_models_are_frozen(repo_config_dir: Path) -> None:
    """Policy objects are immutable, so a node cannot quietly raise its own budget."""
    budgets = load_budgets_config(repo_config_dir)
    with pytest.raises(ValueError, match="frozen"):
        budgets.attempt_multiplier = 99.0


def test_loaders_use_settings_config_dir_by_default(
    monkeypatch: pytest.MonkeyPatch, repo_config_dir: Path
) -> None:
    monkeypatch.setenv("CONFIG_DIR", str(repo_config_dir))
    get_settings.cache_clear()
    assert isinstance(load_models_config(), ModelsConfig)
    assert isinstance(load_budgets_config(), BudgetsConfig)
    assert isinstance(load_ttl_config(), TtlConfig)
