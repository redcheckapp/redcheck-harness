# Claude Code adapter

Two hooks:

- `hook.py` is a `PreToolUse` hook: Claude Code runs it before every tool call, and it asks the gate (`harness/gate.py`) whether the call fits the active contract. It answers `deny` with the gate's reason, or nothing, so Claude Code's own permissions still apply. The exceptions are what the gate marks unattended, which it answers `allow` so you aren't asked: a commit on the agent's own branch (never main), and `python3 -m harness deactivate` once the contract's work is finished.
- `session_start.py` is a `SessionStart` hook: when a session starts, resumes, is cleared or compacted, it adds a summary of the active contract (`harness/brief.py`) to what the model reads first. It only informs; if the contract changes mid-session, the gate's answers win.

## Connect it to a project

The easy way, from the redcheck-harness folder:

```bash
python3 -m harness connect /path/to/project      # adds both hooks to its .claude/settings.local.json
python3 -m harness disconnect /path/to/project   # removes it
```

Or by hand, in the project's `.claude/settings.json` (shared) or `.claude/settings.local.json` (only you):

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
    ],
    "SessionStart": [
      {
        "hooks": [
          { "type": "command", "command": "python3 -I /absolute/path/to/redcheck-harness/adapters/claude_code/session_start.py" }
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
python3 -m harness check                         # run its postconditions, print the closing report
python3 -m harness deactivate                    # stop: back to read-only
```

Without an active contract, an agent can still write contract drafts as `~/.redcheck-harness/drafts/<id>.json`. List them with `python3 -m harness drafts`, read them, and activate the one you agree with.

Set `REDCHECK_HARNESS_HOME` to use another state folder.

## Night sprints

`python3 -m harness night <plan.json>` runs each task with `claude -p` (headless), one fresh session per task. Before bed:

```bash
python3 -m harness connect /path/to/project       # the gate must be connected, or it won't start
python3 -m harness activate night-contract.json   # mode "night", starting e.g. at 23:00
echo "cd $PWD && python3 -m harness night plan.json" | at 23:05   # or cron / systemd-run
```

The machine has to stay awake. In the morning, read `~/.redcheck-harness/nights/<contract>-v<n>-<date>/report.md`, review each `agent/night-*` branch and merge the ones you want. Each agent's full output is in the `.log` next to it.

Two locks, in case one fails. The gate runs as the hook. On top of that, the agent starts with `--permission-mode dontAsk` and an `--allowedTools` list built from the contract, so Claude Code itself denies anything outside it, even if the hook didn't load.

## Opus plans, Sonnet types

Sessions under the harness run on Opus (night: `--model opus`; day: `connect` sets `"model": "opus"` in the repo's local settings unless you chose one). Opus may hand code that is already decided to a cheaper Sonnet subagent (`implementer` at night, the `Agent` tool with `model: sonnet` by day). It decides case by case whether that saves money: the subagent starts cold, so small changes are cheaper to write directly. The criteria are in `delegation.py`; the night report shows the cost per model so you can check them. The gate holds the subagent to the same contract.

## Tool mapping

| Claude Code tool | Effect for the gate |
|---|---|
| `Read`, `Glob`, `Grep`, `LS`, `NotebookRead` | `read` (with its path) |
| `Write`, `Edit`, `MultiEdit`, `NotebookEdit` | `write` (with its path) |
| `Bash` | `run` (with its command and cwd) |
| `WebFetch`, `WebSearch`, any `mcp__*` tool | `network` |
| `TodoWrite`, `AskUserQuestion`, plan mode, `Skill`, `Agent`/`Task` | no effect |
| anything else | unknown: denied |
