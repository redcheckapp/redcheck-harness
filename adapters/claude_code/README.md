# Claude Code adapter

`hook.py` is a `PreToolUse` hook: Claude Code runs it before every tool call, and it asks the gate (`harness/gate.py`) whether the call fits the active contract.

## Connect it to a project

In the project the agent will work on, add to `.claude/settings.json` (shared) or `.claude/settings.local.json` (only you):

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "*",
        "hooks": [
          { "type": "command", "command": "python3 -I /absolute/path/to/redcheck-harness/adapters/claude_code/hook.py" }
        ]
      }
    ]
  }
}
```

`-I` keeps Python from importing modules out of the project folder, which the agent can write to.

## Activate a contract

A person, never the agent, copies a contract into the harness state:

```bash
python3 -m harness.contract my-contract.json        # validate it first
mkdir -p ~/.redcheck-harness
cp my-contract.json ~/.redcheck-harness/active.json  # activate
rm ~/.redcheck-harness/active.json                   # deactivate: back to read-only
```

Set `REDCHECK_HARNESS_HOME` to use another state folder.

## Tool mapping

| Claude Code tool | Effect for the gate |
|---|---|
| `Read`, `Glob`, `Grep`, `LS`, `NotebookRead` | `read` (with its path) |
| `Write`, `Edit`, `MultiEdit`, `NotebookEdit` | `write` (with its path) |
| `Bash` | `run` (with its command and cwd) |
| `WebFetch`, `WebSearch`, any `mcp__*` tool | `network` |
| `TodoWrite`, `AskUserQuestion`, plan mode, `Skill`, `Agent`/`Task` | no effect |
| anything else | unknown: denied |
