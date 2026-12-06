"""Claude Code adapter: a SessionStart hook that tells the agent the active contract.

Claude Code runs it when a session starts, resumes, is cleared or compacted, and
adds what we print as `additionalContext` to what the model reads first. So the
agent knows the rules before it acts, instead of learning them from denials.

This hook only informs; the gate (hook.py) still decides every tool call. If the
brief can't be built, we say so and tell the agent to assume read-only: never
silence, never a session blocked because of a summary.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from harness import evidence  # noqa: E402
from harness.brief import brief  # noqa: E402
from harness.gate import load_active_contract  # noqa: E402

from adapters.claude_code.delegation import day_guidance  # noqa: E402


def context_output(text: str) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}})


def build(now: datetime) -> str:
    contract, why = load_active_contract(now)
    used = evidence.effects_used(contract.id, contract.version) if contract else 0
    text = brief(contract, why, now, used)
    # Delegation only matters when there is work to do, i.e. under a contract.
    return "\n".join([text, *day_guidance()]) if contract else text


def main() -> int:
    try:
        json.load(sys.stdin)  # the event; we don't need its fields, but it must be what Claude Code sends
        text = build(datetime.now(timezone.utc))
    except Exception as exc:
        text = (f"[redcheck-harness] A gate governs this repo, but its contract summary failed "
                f"({type(exc).__name__}: {exc}). Assume you may only read until the gate says otherwise.")
    print(context_output(text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
