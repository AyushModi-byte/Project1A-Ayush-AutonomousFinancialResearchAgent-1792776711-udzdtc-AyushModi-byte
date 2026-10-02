"""Provider envelopes for a tool definition (PRD §18; Blueprint §6).

One Pydantic model per tool, four ways of showing it to a model. The envelopes differ, the JSON
Schema inside them does not — which is the whole reason this module is small: it wraps
:func:`~ara.schema.strict_json_schema` and never rewrites the schema itself.

**The source's claim about these envelopes is wrong, and that is why they are verified here.**
Source A2.4 describes the OpenAI function-calling specification as "also used by Anthropic's Claude
tool use" (ERROR_LOG R4). Independently re-verified on 2026-10-02 against the providers' own
documentation, there are three distinct envelopes, not one:

* **OpenAI Chat Completions** — and therefore Groq, which is OpenAI-compatible and is the provider
  ARA-1 actually calls — nests the definition: ``{"type": "function", "function": {"name",
  "description", "parameters", "strict"}}``.
* **OpenAI Responses** flattens the same fields onto the tool object: ``{"type": "function",
  "name", "description", "parameters", "strict"}``.
* **Anthropic Messages** uses ``{"name", "description", "input_schema"}`` — ``input_schema``, not
  ``parameters``, and no ``type`` for a custom tool.

The inner JSON Schema really is shared, so the source's underlying advice holds; the envelope claim
does not. Both OpenAI-family envelopes are emitted because the nesting is the single most common
cause of a ``400`` when porting a tool definition between the two, and a project that publishes
only one of them has to guess which API its next provider speaks.

Every envelope's schema is validated against the JSON-Schema meta-schema in the test suite, so a
malformed publication is a test failure rather than a provider ``400`` on the first live run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from ara.errors import ConfigError
from tools.base import BaseTool

if TYPE_CHECKING:  # pragma: no cover - import only for type checking
    from langchain_core.tools import StructuredTool

__all__ = [
    "ANTHROPIC_FORMAT",
    "OPENAI_CHAT_FORMAT",
    "OPENAI_RESPONSES_FORMAT",
    "anthropic_tool",
    "langchain_structured_tool",
    "openai_chat_tool",
    "openai_responses_tool",
    "publish",
]

#: Format identifiers accepted by :func:`publish`. Spelled out rather than inferred from a provider
#: name, because "openai" alone does not say which of its two envelopes is wanted.
OPENAI_CHAT_FORMAT: Final[str] = "openai_chat"
OPENAI_RESPONSES_FORMAT: Final[str] = "openai_responses"
ANTHROPIC_FORMAT: Final[str] = "anthropic"


def openai_chat_tool(tool: type[BaseTool], *, strict: bool = True) -> dict[str, Any]:
    """Return the OpenAI **Chat Completions** envelope, which Groq also accepts.

    Args:
        tool: Tool class to publish.
        strict: Whether to request strict schema adherence. Kept switchable because a provider that
            does not implement ``strict`` rejects the *key*, not the value.

    Returns:
        ``{"type": "function", "function": {...}}`` — the nested form.
    """
    function: dict[str, Any] = {
        "name": tool.name,
        "description": tool.description,
        "parameters": tool.published_schema(),
    }
    if strict:
        function["strict"] = True
    return {"type": "function", "function": function}


def openai_responses_tool(tool: type[BaseTool], *, strict: bool = True) -> dict[str, Any]:
    """Return the OpenAI **Responses** envelope: the same fields, flattened.

    Args:
        tool: Tool class to publish.
        strict: Whether to request strict schema adherence.

    Returns:
        ``{"type": "function", "name": ..., "parameters": {...}}`` — no nested ``function`` key.
    """
    envelope: dict[str, Any] = {
        "type": "function",
        "name": tool.name,
        "description": tool.description,
        "parameters": tool.published_schema(),
    }
    if strict:
        envelope["strict"] = True
    return envelope


def anthropic_tool(tool: type[BaseTool], *, strict: bool = False) -> dict[str, Any]:
    """Return the Anthropic Messages envelope.

    The field is ``input_schema``; there is no ``parameters`` key and no ``type`` for a custom
    tool. This is precisely the distinction source A2.4 collapses (ERROR_LOG R4).

    Args:
        tool: Tool class to publish.
        strict: Whether to add ``strict: true``. Defaults to False: Anthropic's strict tool use is
            an opt-in feature, and sending the key to an endpoint that predates it is an error,
            whereas omitting it is always valid.

    Returns:
        ``{"name": ..., "description": ..., "input_schema": {...}}``.
    """
    envelope: dict[str, Any] = {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.published_schema(),
    }
    if strict:
        envelope["strict"] = True
    return envelope


def langchain_structured_tool(tool: BaseTool) -> StructuredTool:
    """Wrap a tool *instance* as a LangChain :class:`~langchain_core.tools.StructuredTool`.

    Takes an instance rather than a class because LangChain binds a callable, and that callable has
    to belong to the object holding the injected clients.

    **A bridge is required, not a direct binding.** LangChain invokes a structured tool with the
    validated arguments as *keyword arguments*, while :meth:`~tools.base.BaseTool.run` takes one
    model. Passing ``tool.run`` straight through therefore fails at call time with a
    ``TypeError`` — which every schema assertion would still pass, so the bridge below is what makes
    the adapter actually work. It builds the input model, awaits ``run``, and returns the
    ``ToolResult`` as a JSON-safe mapping, so a LangChain agent keeps the provenance a citation
    needs.

    **What it deliberately bypasses.** The bridge calls the tool, **not**
    :class:`~tools.executor.ToolExecutor`, so a LangChain agent driving it gets no cache, no quota
    governor and no rate limiter — the three things that keep a run inside its free tier. ARA-1's
    own graph always goes through the executor; this adapter exists only to satisfy the
    interoperability requirement in PRD §18, and the gap is recorded as TD-023.

    Args:
        tool: Instantiated tool.

    Returns:
        A ``StructuredTool`` whose ``args_schema`` is the tool's input model.

    Raises:
        ara.errors.ConfigError: If ``langchain_core`` is not installed. Imported lazily so that
            importing :mod:`tools` does not pull LangChain into every process.
    """
    try:
        from langchain_core.tools import StructuredTool as _StructuredTool
    except ImportError as exc:  # pragma: no cover - langchain_core is a declared dependency
        raise ConfigError(
            "langchain_core is not installed, so a LangChain StructuredTool cannot be built. "
            "Install the project dependencies (`pip install -e .`).",
            context={"tool": tool.name},
        ) from exc

    async def call(**kwargs: Any) -> dict[str, Any]:
        """Build the input model from LangChain's keyword arguments and run the tool."""
        result = await tool.run(tool.input_model.model_validate(kwargs))
        return result.model_dump(mode="json")

    return _StructuredTool.from_function(
        coroutine=call,
        name=tool.name,
        description=tool.description,
        args_schema=tool.input_model,
        # The schema is generated from the model, never inferred from the signature: inference
        # would read `**kwargs` and publish an empty object.
        infer_schema=False,
    )


#: Envelope builders by format id. A dispatch table rather than a chain of ``if``s so that
#: :func:`publish` and the test that checks every format against the meta-schema iterate the same
#: source of truth, and a new envelope cannot be added without the test seeing it.
_BUILDERS: Final[dict[str, Any]] = {
    OPENAI_CHAT_FORMAT: openai_chat_tool,
    OPENAI_RESPONSES_FORMAT: openai_responses_tool,
    ANTHROPIC_FORMAT: anthropic_tool,
}


def publish(tool: type[BaseTool], fmt: str, *, strict: bool | None = None) -> dict[str, Any]:
    """Return ``tool``'s definition in the named envelope.

    Args:
        tool: Tool class to publish.
        fmt: One of :data:`OPENAI_CHAT_FORMAT`, :data:`OPENAI_RESPONSES_FORMAT`,
            :data:`ANTHROPIC_FORMAT`.
        strict: Overrides each builder's default handling of ``strict``.

    Raises:
        ara.errors.ConfigError: If ``fmt`` is not a known envelope. Guessing would publish a
            definition in a shape the provider rejects at the first live call.
    """
    try:
        builder = _BUILDERS[fmt]
    except KeyError as exc:
        known = ", ".join(sorted(_BUILDERS))
        raise ConfigError(
            f"unknown tool definition format {fmt!r}; known formats are {known}.",
            context={"format": fmt},
        ) from exc
    if strict is None:
        result: dict[str, Any] = builder(tool)
        return result
    overridden: dict[str, Any] = builder(tool, strict=strict)
    return overridden
