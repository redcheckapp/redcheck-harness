// OpenCode adapter, JavaScript half: a plugin that asks the redcheck-harness gate
// before every tool call. It decides nothing itself: it hands the call to hook.py
// and, if the gate denies it, throws, which stops the tool and shows the model why.
// Anything going wrong here (no python3, a crash, garbage output) also denies.
//
// Only the plugin is exported: OpenCode treats every exported function as a plugin.
//
// Install: symlink this file into <project>/.opencode/plugins/ (it then finds hook.py
// next to its real location), or copy it and set REDCHECK_HARNESS_HOOK. See README.md.

import { spawnSync } from "node:child_process"
import { realpathSync } from "node:fs"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

// When this file is a symlink to the harness repo, hook.py sits next to its target.
const HOOK = process.env.REDCHECK_HARNESS_HOOK ?? join(dirname(realpathSync(fileURLToPath(import.meta.url))), "hook.py")

function askGate(event) {
  const run = spawnSync("python3", ["-I", HOOK], {
    input: JSON.stringify(event),
    encoding: "utf8",
    timeout: 30_000,
  })
  if (run.error || run.status !== 0) {
    return `[redcheck-harness] The gate could not run (${run.error?.message ?? `exit ${run.status}`}), so the action is denied.`
  }
  const out = run.stdout.trim()
  if (!out) return null
  try {
    const answer = JSON.parse(out)
    return answer.decision === "deny" ? answer.reason : `[redcheck-harness] Unexpected gate answer, so the action is denied.`
  } catch {
    return "[redcheck-harness] The gate's answer could not be read, so the action is denied."
  }
}

export const RedcheckGate = async ({ directory }) => ({
  "tool.execute.before": async (input, output) => {
    const reason = askGate({ tool: input.tool, args: output.args, directory, session: input.sessionID })
    if (reason) throw new Error(reason)
  },
})
