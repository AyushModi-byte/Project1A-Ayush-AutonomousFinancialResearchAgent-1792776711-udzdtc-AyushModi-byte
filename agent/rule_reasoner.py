"""A rules-only step driver: the executor's "model" when no language model is available (P25).

The ReAct executor (P24) asks a model for each Thought-Action-Observation turn. With no model - the
``--offline-replay`` mode, or a run with no API key - the same loop can still be driven by rules, at
reduced capability and *said so*: the run summary and the trace record the mode, and nothing here is
presented as model reasoning.

**What the rules do.** For a step they call the first candidate tool that has an argument template
in ``config/rule_reasoner.yaml``, using only values the plan already holds (the step's first named
company, the first words of its objective) and constants from the file. After a usable observation
they finish, citing the evidence ids the observation listed. After an error observation they move
to the next candidate. When nothing is left, or no candidate has a template, they abandon the step
and give the reason - they never guess an argument.

**What they cannot do.** Choose arguments from reading an observation, notice that a result is
off-topic, or write a finding beyond restating what was retrieved. Those are model capabilities, and
the summary says the run lacked them.

It satisfies :class:`~agent.query_analyzer.StructuredLLM` for the one schema it serves
(:class:`~agent.parser.ReActTurn`) and refuses any other, so it can never be mistaken for a general
model by the analyzer or planner.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import Field, ValidationError

from agent.llm.base import ModelResult
from agent.parser import ReActTurn
from ara.config import project_root
from ara.errors import ConfigError, LLMUnavailableError
from ara.models.base import AraModel
from ara.usage import TokenUsage

__all__ = ["RuleReasoner", "RuleReasonerConfig", "load_rule_reasoner_config"]

_STEP: Final = re.compile(r"^STEP (\S+) ", re.MULTILINE)
_CANDIDATES: Final = re.compile(r"^Candidate tools in order of preference: (.+)$", re.MULTILINE)
_SUBJECTS: Final = re.compile(r"^Companies: (.+)$", re.MULTILINE)
_OBJECTIVE: Final = re.compile(r"^Objective: (.+)$", re.MULTILINE)
_OBSERVATIONS: Final = re.compile(r"<observations>\n(.*?)\n</observations>", re.DOTALL)
_OBSERVED: Final = re.compile(
    r"^\[(?:memory:)?([a-z_0-9]+)\] (?:status=(\w+)|answered from memory)", re.M
)
_EVIDENCE: Final = re.compile(r"^evidence: (.+)$", re.MULTILINE)
_NONE_NAMED: Final = "none named"


class RuleReasonerConfig(AraModel):
    """``rule_reasoner.yaml``."""

    version: int
    topic_words: int = Field(ge=1, le=30)
    tools: dict[str, dict[str, Any]]


def load_rule_reasoner_config(config_dir: Path | None = None) -> RuleReasonerConfig:
    """Load and validate ``rule_reasoner.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / "rule_reasoner.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path.name}: {exc}", context={"path": str(path)}) from exc
    try:
        return RuleReasonerConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(
            f"{path.name} is invalid: {exc.error_count()} error(s)", context={"path": str(path)}
        ) from exc


def _fill(template: dict[str, Any], values: dict[str, str]) -> dict[str, Any]:
    """Substitute ``{placeholder}`` fields in string values; other values pass through."""
    return {
        key: value.format(**values) if isinstance(value, str) else value
        for key, value in template.items()
    }


def _turn(action: str, **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "need": "follow the plan step with fixed rules (no model is available)",
        "action": action,
        "tool": None,
        "tool_args_json": None,
        "alternatives_rejected": [],
        "expected_output": "the step's expected output",
        "finding": None,
        "reason": None,
    }
    base.update(fields)
    return base


class RuleReasoner:
    """Drives the executor from fixed rules. See the module docstring for what that means.

    Args:
        config: Argument templates; defaults to ``config/rule_reasoner.yaml``.
    """

    provider = "rules"
    model = "rule-reasoner-v1"

    def __init__(self, config: RuleReasonerConfig | None = None) -> None:
        self._config = config or load_rule_reasoner_config()

    async def generate_model(
        self,
        task: Any,
        prompt: str,
        schema: type[Any],
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
    ) -> ModelResult[Any]:
        """Return the next turn for the step in ``prompt``.

        Raises:
            ara.errors.LLMUnavailableError: ``schema`` is not the executor's turn schema.
        """
        if schema is not ReActTurn:
            raise LLMUnavailableError(
                "the rule-based driver serves executor turns only; no language model is configured "
                f"for {getattr(schema, '__name__', schema)}",
                provider=self.provider,
            )
        reply = self._decide(prompt)
        return ModelResult(
            value=ReActTurn.model_validate(reply),
            provider=self.provider,
            model=self.model,
            usage=TokenUsage(),
            raw_text=json.dumps(reply),
        )

    # ------------------------------------------------------------------ decision
    def _decide(self, prompt: str) -> dict[str, Any]:
        step = _STEP.search(prompt)
        listed = _CANDIDATES.search(prompt)
        if step is None or listed is None:
            return _turn("abandon", reason="the step prompt could not be read by the rule driver")
        step_id = step.group(1)
        candidates = [c.strip() for c in listed.group(1).split(",") if c.strip()]
        observed = _OBSERVATIONS.search(prompt)
        seen = _OBSERVED.findall(observed.group(1)) if observed else []
        tried = {tool for tool, _ in seen}
        usable = [(tool, status) for tool, status in seen if status != "error"]
        if usable:
            return self._finish(step_id, usable[-1][0], observed.group(1) if observed else "")
        subject = self._ticker(prompt)
        for tool in candidates:
            if tool in tried:
                continue
            template = self._config.tools.get(tool)
            if template is None or (subject is None and "{ticker}" in json.dumps(template)):
                continue
            args = _fill(template, {"ticker": subject or "", "topic": self._topic(prompt)})
            return _turn(
                "call_tool",
                tool=tool,
                tool_args_json=json.dumps(args),
                alternatives_rejected=[c for c in candidates if c != tool][:3],
            )
        return _turn("abandon", reason=self._why_stuck(candidates, tried, subject))

    def _ticker(self, prompt: str) -> str | None:
        found = _SUBJECTS.search(prompt)
        if found is None or found.group(1).strip() == _NONE_NAMED:
            return None
        first = found.group(1).split(",")[0].strip()
        return first or None

    def _topic(self, prompt: str) -> str:
        found = _OBJECTIVE.search(prompt)
        words = (found.group(1) if found else "").split()
        return " ".join(words[: self._config.topic_words])

    def _finish(self, step_id: str, tool: str, observations: str) -> dict[str, Any]:
        ids = _EVIDENCE.findall(observations)
        cite = f" [{ids[-1]}]" if ids else ""
        return _turn(
            "finish",
            finding=f"{tool} returned data for step {step_id}; kept without interpretation{cite}.",
        )

    def _why_stuck(self, candidates: list[str], tried: set[str], subject: str | None) -> str:
        untemplated = [c for c in candidates if c not in self._config.tools]
        parts = []
        if tried:
            parts.append(f"{', '.join(sorted(tried))} returned no usable result")
        if untemplated:
            parts.append(
                f"no fixed arguments exist for {', '.join(untemplated)} (a model is needed)"
            )
        if subject is None:
            parts.append("the step names no company, so the rules cannot form arguments")
        return "; ".join(parts) or "no candidate tool could be driven by rules"
