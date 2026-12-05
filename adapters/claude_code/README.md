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

A person, never the agent, activates contracts. Run these from the redcheck-harness folder:

```bash
python3 -m harness validate my-contract.json     # check it
python3 -m harness activate my-contract.json     # asks you to type the contract id
python3 -m harness status                        # what is active now
python3 -m harness deactivate                    # stop: back to read-only
```

Without an active contract, an agent can still write contract drafts as `~/.redcheck-harness/drafts/<id>.json`. List them with `python3 -m harness drafts`, read them, and activate the one you agree with.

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
