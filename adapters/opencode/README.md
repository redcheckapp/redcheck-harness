# OpenCode adapter

Plugs the gate into [OpenCode](https://opencode.ai) (plugin API v1, checked against OpenCode 1.19). Same gate, contracts and evidence as the other adapters.

Status: the plugin is tested by loading it under Node and calling its hook the way OpenCode does. Tool and argument names were read from the published OpenCode 1.19 code. Not yet tried in a live OpenCode session.

## How it works

OpenCode has no command hooks like Claude Code or Codex. Its plugins are JavaScript running inside OpenCode, so the adapter has two halves:

- `redcheck-gate.js`: the plugin. Its `tool.execute.before` hook sends each tool call to `hook.py` and throws if the gate denies it. A throw stops the tool, and the model reads the message. If `python3` or the hook can't run, it denies.
- `hook.py`: translates OpenCode's tool call into gate actions. All decisions stay in the Python gate.

## Connect it to a project

```bash
mkdir -p /path/to/project/.opencode/plugins
ln -s /absolute/path/to/redcheck-harness/adapters/opencode/redcheck-gate.js /path/to/project/.opencode/plugins/
```

Through the symlink, the plugin finds `hook.py` next to its real location. If you copy the file instead, set `REDCHECK_HARNESS_HOOK` to the absolute path of `hook.py`. Add `.opencode/plugins/redcheck-gate.js` to the project's `.gitignore`: it points at your machine.

## Tool mapping

| OpenCode tool | Gate effect | Argument used |
|---|---|---|
| `read`, `lsp` | `read` | `filePath` |
| `list`, `glob`, `grep` | `read` | `path` (default: the session directory) |
| `write`, `edit` | `write` | `filePath` |
| `apply_patch`, `patch` | `write`, once per file | file headers in `patchText`; the call passes only if every file passes |
| `bash` | `run` | `command`, run in `workdir` |
| `webfetch`, `websearch`, `codesearch` | `network` | |
| `todowrite`, `question`, `skill`, `task`, plan tools | none | |
| anything else | unknown, denied | includes `batch` and MCP tools (named `<server>_<tool>`) |

## To check in a live session

- That a subagent's tool calls (`task`) also go through the plugin.
- That OpenCode 2's plugin API (`ctx.tool.hook("execute.before")`) gets its own small plugin when it ships; `hook.py` wouldn't change.
