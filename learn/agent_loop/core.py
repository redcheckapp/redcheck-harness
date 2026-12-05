"""A minimal agent loop: the smallest thing that deserves to be called a harness.

The loop knows nothing about any model provider. It speaks its own neutral
message format, and a Provider translates that format to and from a real model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


@dataclass
class ToolCall:
    """The model asking us to run a tool."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ModelTurn:
    """One answer from the model: some text and, maybe, tool requests."""

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass
class Tool:
    """Something the model may ask the harness to do on its behalf."""

    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema describing the arguments
    run: Callable[..., str]


class Provider(Protocol):
    """Anything that can turn a conversation into the model's next turn."""

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[Tool]) -> ModelTurn: ...


class StepLimitExceeded(RuntimeError):
    """The model kept asking for tools and never gave a final answer."""


Event = Callable[[str, Any], None]


def execute(call: ToolCall, tools_by_name: dict[str, Tool]) -> str:
    """Run one tool call. Failures become text for the model, never exceptions."""
    tool = tools_by_name.get(call.name)
    if tool is None:
        return f"Error: unknown tool '{call.name}'. Available: {', '.join(sorted(tools_by_name))}."
    try:
        return tool.run(**call.arguments)
    except Exception as exc:  # the model should see the failure and adapt
        return f"Error: {type(exc).__name__}: {exc}"


def run_loop(
    provider: Provider,
    system: str,
    user_message: str,
    tools: list[Tool],
    max_steps: int = 10,
    on_event: Event | None = None,
) -> str:
    """Ask, run the requested tools, feed the results back, repeat until a final answer."""
    tools_by_name = {tool.name: tool for tool in tools}
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_message}]
    emit = on_event or (lambda kind, data: None)

    for _ in range(max_steps):
        turn = provider.complete(system, messages, tools)
        messages.append({"role": "assistant", "content": turn.text, "tool_calls": turn.tool_calls})
        emit("model", turn)

        if not turn.tool_calls:
            return turn.text

        for call in turn.tool_calls:
            result = execute(call, tools_by_name)
            emit("tool", (call, result))
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})

    raise StepLimitExceeded(f"No final answer after {max_steps} steps.")
