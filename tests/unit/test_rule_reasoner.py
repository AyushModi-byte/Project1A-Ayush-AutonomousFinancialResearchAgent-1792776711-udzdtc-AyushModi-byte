"""The rules-only step driver (P25): what it calls, when it stops, and that it never guesses."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import BaseModel

from agent.exec_prompt import build_step_prompt
from agent.parser import ReActTurn
from agent.rule_reasoner import RuleReasoner, load_rule_reasoner_config
from ara.config import project_root
from ara.errors import ConfigError, LLMUnavailableError
from tests.unit.exec_support import CFG
from tests.unit.plan_support import step
from tools.company_profile import CompanyProfileTool
from tools.financial_api import FinancialDataApiTool
from tools.news_sentiment import NewsSentimentTool
from tools.peer_comparison import PeerComparisonTool
from tools.sec_edgar import SecFilingSearchTool
from tools.web_search import WebSearchTool

REASONER = RuleReasoner()


def prompt(
    tools: tuple[str, ...],
    *,
    observations: tuple[str, ...] = (),
    tickers: tuple[str, ...] = ("MSFT",),
) -> str:
    return build_step_prompt(
        step(
            "s1", tools, subject_tickers=tickers, objective="Profile the company's business model"
        ),
        today="2026-10-09",
        iteration=1 + len(observations),
        config=CFG,
        observations=list(observations),
    )


async def turn(text: str) -> dict[str, Any]:
    result = await REASONER.generate_model("reason", text, ReActTurn)
    assert result.provider == "rules"
    assert result.usage.total_tokens == 0  # no model was consulted
    reply: dict[str, Any] = json.loads(result.raw_text)
    return reply


# ---------------------------------------------------------------------------- calling
async def test_the_first_templated_candidate_is_called_with_the_steps_own_ticker() -> None:
    reply = await turn(prompt(("company_profile", "web_search")))
    assert reply["action"] == "call_tool"
    assert reply["tool"] == "company_profile"
    assert json.loads(reply["tool_args_json"]) == {"ticker": "MSFT"}
    assert reply["alternatives_rejected"] == ["web_search"]


async def test_a_candidate_with_no_template_is_skipped_not_guessed() -> None:
    reply = await turn(prompt(("calculation_engine", "company_profile")))
    assert reply["tool"] == "company_profile"


async def test_free_text_arguments_use_only_words_the_plan_holds() -> None:
    reply = await turn(prompt(("web_search",)))
    args = json.loads(reply["tool_args_json"])
    assert args["query"].startswith("MSFT Profile the company's business model")
    assert args["num_results"] == 5


async def test_a_step_with_no_named_company_is_abandoned_with_the_reason() -> None:
    reply = await turn(prompt(("company_profile",), tickers=()))
    assert reply["action"] == "abandon"
    assert "names no company" in reply["reason"]


async def test_a_step_whose_candidates_all_lack_templates_says_a_model_is_needed() -> None:
    reply = await turn(prompt(("calculation_engine", "fact_checker")))
    assert reply["action"] == "abandon"
    assert "calculation_engine, fact_checker" in reply["reason"]
    assert "a model is needed" in reply["reason"]


# ---------------------------------------------------------------------------- observing
OK = "[company_profile] status=ok\ndigest line\nevidence: E1, E2"
ERROR = "[company_profile] status=error error: HTTP 503"


async def test_a_usable_observation_finishes_the_step_citing_its_evidence() -> None:
    reply = await turn(prompt(("company_profile", "web_search"), observations=(OK,)))
    assert reply["action"] == "finish"
    assert reply["finding"].endswith("[E1, E2].")
    assert "company_profile" in reply["finding"]
    assert "without interpretation" in reply["finding"]


async def test_a_finish_without_evidence_ids_cites_nothing() -> None:
    plain = "[company_profile] status=ok\nsome text"
    reply = await turn(prompt(("company_profile",), observations=(plain,)))
    assert reply["action"] == "finish"
    assert "[E" not in reply["finding"]


async def test_an_error_observation_moves_to_the_next_candidate() -> None:
    reply = await turn(prompt(("company_profile", "web_search"), observations=(ERROR,)))
    assert reply["action"] == "call_tool"
    assert reply["tool"] == "web_search"


async def test_when_every_candidate_has_failed_the_step_is_abandoned_naming_them() -> None:
    reply = await turn(prompt(("company_profile",), observations=(ERROR,)))
    assert reply["action"] == "abandon"
    assert "company_profile returned no usable result" in reply["reason"]


async def test_a_memory_answer_counts_as_a_usable_observation() -> None:
    memory = (
        "[memory:earnings_transcript] answered from memory (3 records; no call made)\nevidence: E4"
    )
    reply = await turn(prompt(("earnings_transcript", "web_search"), observations=(memory,)))
    assert reply["action"] == "finish"


async def test_an_unreadable_prompt_is_abandoned_not_crashed() -> None:
    reply = await turn("this is not a step prompt")
    assert reply["action"] == "abandon"
    assert "could not be read" in reply["reason"]


# ---------------------------------------------------------------------------- scope
async def test_it_serves_executor_turns_only() -> None:
    class Other(BaseModel):
        x: int

    with pytest.raises(LLMUnavailableError, match="executor turns only"):
        await REASONER.generate_model("classify", "p", Other)


# ---------------------------------------------------------------------------- templates
TOOL_MODELS: dict[str, type[BaseModel]] = {
    "company_profile": CompanyProfileTool.input_model,
    "financial_data_api": FinancialDataApiTool.input_model,
    "sec_filing_search": SecFilingSearchTool.input_model,
    "peer_comparison": PeerComparisonTool.input_model,
    "web_search": WebSearchTool.input_model,
    "news_sentiment": NewsSentimentTool.input_model,
}


def test_every_template_satisfies_its_real_tools_input_model() -> None:
    config = load_rule_reasoner_config()
    assert set(config.tools) == set(TOOL_MODELS)  # a new template needs a model here
    for name, template in config.tools.items():
        args = {
            k: v.format(ticker="MSFT", topic="the profile") if isinstance(v, str) else v
            for k, v in template.items()
        }
        TOOL_MODELS[name].model_validate(args)


RAW = yaml.safe_load((project_root() / "config" / "rule_reasoner.yaml").read_text("utf-8"))


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda r: r.update(topic_words=0), "invalid"),
        (lambda r: r.pop("tools"), "invalid"),
        (lambda r: r.update(surprise=1), "invalid"),
    ],
)
def test_an_invalid_rule_config_is_a_configuration_error(
    tmp_path: Path, mutate: Any, message: str
) -> None:
    raw = yaml.safe_load(yaml.safe_dump(RAW))
    mutate(raw)
    (tmp_path / "rule_reasoner.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load_rule_reasoner_config(tmp_path)


def test_a_missing_rule_config_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_rule_reasoner_config(tmp_path)


async def test_a_prompt_missing_either_the_step_or_its_candidates_is_abandoned() -> None:
    full = prompt(("company_profile",))
    no_candidates = "\n".join(
        ln for ln in full.splitlines() if not ln.startswith("Candidate tools")
    )
    no_step = "\n".join(ln for ln in full.splitlines() if not ln.startswith("STEP "))
    for broken in (no_candidates, no_step):
        reply = await turn(broken)
        assert reply["action"] == "abandon"
        assert "could not be read" in reply["reason"]
