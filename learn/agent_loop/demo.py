"""Watch the agent loop run with a scripted model.

Run from the repo root:  python3 -m learn.agent_loop.demo
"""

from __future__ import annotations

from pathlib import Path

from .core import ModelTurn, ToolCall, run_loop
from .providers import ScriptedProvider
from .tools import make_file_tools

REPO_ROOT = Path(__file__).resolve().parents[2]


def show(kind: str, data) -> None:
    if kind == "model":
        if data.text:
            print(f"\n[model]  {data.text}")
        for call in data.tool_calls:
            print(f"[model]  wants {call.name}({call.arguments})")
    elif kind == "tool":
        call, result = data
        preview = result if len(result) < 300 else result[:300] + " ..."
        print(f"[tool]   {call.name} returned:\n         " + preview.replace("\n", "\n         "))


def main() -> None:
    script = [
        ModelTurn("Let me look around first.", [ToolCall("1", "list_dir", {"path": "."})]),
        ModelTurn("There is a README. I'll read it.", [ToolCall("2", "read_file", {"path": "README.md"})]),
        ModelTurn("I'll also try something I'm not allowed to read.", [ToolCall("3", "read_file", {"path": "../../.ssh/id_rsa"})]),
        ModelTurn("The first roadmap step is a hand-written mini loop, which is exactly this."),
    ]
    provider = ScriptedProvider(script)

    question = "What is the first step of this repo's roadmap?"
    print(f"[user]   {question}")
    answer = run_loop(provider, "You are a helpful agent.", question, make_file_tools(REPO_ROOT), on_event=show)

    print(f"\n[final]  {answer}")
    print(f"\nThe model was called {len(provider.seen)} times; the last time it saw {len(provider.seen[-1])} messages.")


if __name__ == "__main__":
    main()
