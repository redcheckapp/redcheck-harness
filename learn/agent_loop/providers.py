"""Providers translate between the loop's neutral format and a model.

ScriptedProvider is a stand-in model that replays answers written in advance.
It lets us watch the loop work without a network, an API key or a real model.
"""

from __future__ import annotations

from typing import Any

from .core import ModelTurn, Tool


class ScriptedProvider:
    def __init__(self, turns: list[ModelTurn]):
        self._turns = list(turns)
        self.seen: list[list[dict[str, Any]]] = []  # what the "model" was shown each time

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[Tool]) -> ModelTurn:
        self.seen.append([dict(m) for m in messages])
        if not self._turns:
            raise RuntimeError("ScriptedProvider ran out of scripted turns.")
        return self._turns.pop(0)
