# Codex adapter

Plugs the gate into [Codex](https://github.com/openai/codex) as a `PreToolUse` hook. Same gate, same contracts and evidence as the Claude Code adapter; only the translation in `hook.py` is Codex-specific.

Status: tested against the payloads in Codex's hook documentation, not yet against a live Codex session.

## Connect it to a project

In the project, `.codex/hooks.json`:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": ".*",
        "hooks": [{ "type": "command", "command": "python3 -I /absolute/path/to/redcheck-harness/adapters/codex/hook.py" }]
      }
    ]
  }
}
```

Codex only loads project hooks from trusted projects, and asks you to review new or changed hooks with `/hooks` before they run. Until you do, the gate is not active. Contracts are activated the same way as for Claude Code (`python3 -m harness activate`).

## Tool mapping

| Codex tool | Gate effect | Notes |
|---|---|---|
| `Bash` (shell, `exec_command`) | `run` | An argv like `["bash", "-lc", "npm run test"]` is unwrapped to the script |
| `apply_patch` (also matched as `Edit`, `Write`) | `write`, once per file | Paths come from the patch headers (`*** Add/Update/Delete File:`, `*** Move to:`). The call passes only if every file passes. No paths found: denied |
| `mcp__*` | `network` | |
| `update_plan` | none | |
| anything else | unknown, denied | |

## Limits

- Hosted tools such as web search never reach hooks, so the gate can't see them. Turn them off in Codex for unattended work.
- Codex's own docs call hooks a guardrail, not a complete enforcement boundary. Pair the gate with Codex's sandbox (`--sandbox workspace-write` or `read-only`) as a second lock.
- Night sprints don't drive Codex yet (`codex exec`): that needs a live session to get the flags right.
- Memory notes are denied for now: Codex writes files with patches, and the gate can't yet count a new note's lines from one.
