"""The gate: decides, outside the model, whether one action fits the active contract.

The gate only knows neutral Actions (an effect plus a path or a command). Each
harness adapter translates its own tool calls into Actions, so the same gate
works for Claude Code, Codex or anything else.

Rules:
- Without a valid, current contract, only reading is allowed, plus writing
  contract drafts in the drafts folder (a person reviews and activates them).
- With one, every effect must be granted, writes must stay inside scope.write,
  and commands must be listed in the contract.
- scope.forbidden and well-known secret paths can never be touched, not even
  read, and not even as an argument of an allowed command.
- Protected paths can never be written, whatever the contract says: the harness
  state, the harness's own code and the agent's configuration (hooks, MCP).
- Each contract version has a budget of effects; reads don't spend it.
- Memory notes are append-only: an agent with a contract may create a new
  note in its repo's inbox, never change one, and never touch the reviewed
  notes in the repo (see memory.py).
- Pushes follow push.py: own branches only; the main line only for a
  hotfix contract, on a commit the harness checked.
- An allowed commit on the agent's own branch (never the main line) is marked
  unattended: the person approved it with the contract, so the adapter may run
  it without asking again.
- When a day contract's work is finished (everything committed, every
  postcondition passed on that commit), the agent may end it with
  `python3 -m harness deactivate`, also unattended: it only takes power away.
  These two are the only things the gate lets skip the agent's own permission
  prompts; everything else it can only take away.
- Agents never add arrows, long dashes, emojis or typographic quotes to any
  text, file or command, nor 'label: explanation' colons to prose (see style.py). A write whose text the adapter can't
  show is denied.
- Unknown tools are denied. The adapter denies too if the gate itself fails.
- Every decision is recorded as evidence. If it can't be recorded, the
  adapter denies the action, because nothing should happen unrecorded.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from datetime import datetime, timezone
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath

from . import evidence
from .contract import AGENT_INSTRUCTION_FILES, EFFECTS, Contract, ContractError, load_contract
from .memory import MAX_NOTE_LINES, NOTES_FOLDER, is_note_path, memory_dir
from .push import check_pr, check_push, on_own_branch, unfinished
from .state import HARNESS_CODE, active_contract_path, drafts_dir, state_dir
from .style import PROSE_SUFFIXES, colon_problem, style_problem

NO_EFFECT = "none"  # tools that only talk to the person or plan (no effect on the world)

EXAMPLE_CONTRACT = HARNESS_CODE / "examples" / "contract-day.json"

SECRET_PATTERNS = (
    "*/.ssh/*", "*/.gnupg/*", "*/.aws/*", "*/.azure/*", "*/.config/gh/*",
    "*/.env", "*/.env.*", "*.pem", "*.key", "*id_rsa*", "*id_ed25519*",
)
# The agent's own configuration: editing it could switch the gate off.
AGENT_CONFIG_PATTERNS = (
    "*/.claude/settings.json", "*/.claude/settings.local.json", "*/.claude.json", "*/.mcp.json",
)
# Shell wildcards expand into file names the gate never sees.


@dataclass(frozen=True)
class Action:
    """One thing the agent wants to do, in harness-neutral terms."""

    effect: str  # one of contract.EFFECTS, NO_EFFECT, or anything else (= unknown)
    tool: str = ""  # the harness's own tool name, only for messages
    path: str | None = None  # absolute path, for read/write
    command: str | None = None  # for run
    cwd: str | None = None  # where a command would run
    lines: int | None = None  # for write, when the adapter knows the whole new content
    text: str | None = None  # for write: the text the call adds (None: the adapter can't tell)
    replaced: str | None = None  # for write: the text it replaces (None: the whole file as it is now)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    unattended: bool = False  # allowed, and the adapter may run it without asking the person (see _unattended)


def load_active_contract(now: datetime) -> tuple[Contract | None, str]:
    """Return the active contract, or None plus the reason there isn't a usable one."""
    path = active_contract_path()
    if not path.exists():
        return None, "there is no active contract"
    try:
        return load_contract(path, now), ""
    except ContractError as exc:
        more = f" (and {len(exc.errors) - 1} more problems)" if len(exc.errors) > 1 else ""
        return None, f"the active contract is not valid: {exc.errors[0]}{more}"


def _inside(path: Path, root: Path) -> bool:
    return path == root or path.is_relative_to(root)


def _matches(text: str, patterns: tuple[str, ...]) -> str | None:
    return next((p for p in patterns if fnmatch(text, p)), None)


def _is_draft(path: Path) -> bool:
    return path.parent == drafts_dir() and path.suffix == ".json"


def _secret(path: Path) -> str | None:
    pattern = _matches(str(path), SECRET_PATTERNS)
    return f"'{path}' looks like a secret ({pattern}); the harness never lets an agent touch it." if pattern else None


def _protected(path: Path) -> str | None:
    """Paths no contract can open for writing."""
    if _inside(path, state_dir()):
        return ("The harness state (contracts, evidence) can never be written by the agent; "
                f"only contract drafts, as {drafts_dir()}/<id>.json.")
    if _inside(path, HARNESS_CODE):
        return "The harness's own code can never be changed by the agent it governs."
    pattern = _matches(str(path), AGENT_CONFIG_PATTERNS)
    if pattern:
        return f"'{path.name}' configures the agent itself (hooks, MCP servers); the agent can never change it."
    return None


def _forbidden(path: Path, contract: Contract | None) -> str | None:
    if contract is None:
        return None
    root = Path(contract.scope.root).resolve()
    if not _inside(path, root):
        return None
    pattern = _matches(path.relative_to(root).as_posix(), contract.scope.forbidden)
    return f"'{path}' is forbidden by {contract.id} ({pattern})." if pattern else None


def _is_agent_instructions(relative: str) -> bool:
    parts = PurePosixPath(relative).parts
    return parts[-1] in AGENT_INSTRUCTION_FILES or ".claude" in parts[:-1]


# A session opened at the workspace root runs commands from there. These two forms let it act in a
# repo without opening the door to compound commands: a bare `cd <dir>`, which has no effect, and
# exactly `cd <dir> && <one command>`, judged as that command run inside <dir>. Plain path only.
CD_ALONE = re.compile(r"^cd\s+([A-Za-z0-9._/-]+)\s*$")
CD_THEN = re.compile(r"^cd\s+([A-Za-z0-9._/-]+)\s*&&\s*(\S.*)$")
# What a person plans with, by talking to the agent. None of these grants anything: `activate`
# is not here, and it refuses without an interactive terminal anyway. `check` runs the
# postconditions the person approved and records the commit they passed on (see push.py).
DEACTIVATE = "python3 -m harness deactivate"
HARNESS_PLANNING = re.compile(r"^python3 -m harness (spec|draft|validate|drafts|status|evidence|check)( .*)?$")


def normalize(action: Action) -> Action:
    """Undo the `cd` prefix a root session needs, so the rest of the gate judges the real command."""
    if action.effect != "run" or not action.command:
        return action
    command, cwd = action.command.strip(), Path(action.cwd or ".")
    alone = CD_ALONE.match(command)
    if alone:
        return Action(NO_EFFECT, action.tool)
    then = CD_THEN.match(command)
    if then:
        return Action("run", action.tool, command=then.group(2).strip(), cwd=str(cwd / then.group(1)))
    return action


def _harness_planning(action: Action) -> Decision | None:
    """The harness's own planning commands, from its folder, with or without a contract."""
    command = (action.command or "").strip()
    if not HARNESS_PLANNING.match(command) or Path(action.cwd or ".").resolve() != HARNESS_CODE:
        return None
    hazard = _shell_hazard(command)
    if hazard:
        return deny(hazard)
    return Decision(True, "a harness planning command (spec, draft, validate...): it grants nothing")


def _closing(action: Action, contract: Contract | None) -> Decision | None:
    """Ending a finished day contract, from the harness folder. Deactivating only takes power away,
    but the person should find the work done when it happens, so the gate asks for the proof."""
    if (action.command or "").strip() != DEACTIVATE or Path(action.cwd or ".").resolve() != HARNESS_CODE:
        return None
    if contract is None:
        return None  # nothing to end: judged like any other command without a contract
    if contract.mode == "night":
        return deny("At night the night loop ends the contract, not the agent.")
    problem = unfinished(contract)
    if problem:
        return deny(f"{contract.id} can only be ended once its work is finished. {problem}")
    return Decision(True, f"{contract.id} is finished: everything committed and every check passed", unattended=True)


def _is_spec_draft(path: Path, contract: Contract | None) -> bool:
    """A person plans specs by talking to the agent: it may draft one, by day, never the active contract's own."""
    if path.parent.name != "specs" or path.suffix != ".md" or not (path.parent.parent / ".git").exists():
        return False  # only <repo>/specs/<name>.md, at the top of a git repo
    if contract is None:
        return True
    own = (Path(contract.scope.root) / contract.spec).resolve()
    return contract.mode == "day" and path != own


def _allowed_command(command: str, allowed: tuple[str, ...]) -> bool:
    """A listed command, exactly or followed by arguments ('git add' allows 'git add src/a.ts')."""
    return any(command == a or command.startswith(a + " ") for a in allowed)


UNQUOTED_OPERATORS = set(";&|<>()\n")
WILDCARD_CHARACTERS = set("*?[]{}")
EXPANSIONS = set("$`")


def _shell_hazard(command: str) -> str | None:
    """Read the command the way the shell would and report anything that could run more than
    the gate sees. Quotes matter: inside single quotes nothing is special; inside double quotes
    only $ and ` still expand; outside quotes operators, expansions and wildcards are all live."""
    quote = None
    escaped = False
    for char in command:
        if escaped:
            escaped = False
            continue
        if quote == "'":
            if char == "'":
                quote = None
            continue
        if char == "\\":
            escaped = True
        elif char in EXPANSIONS:
            return (f"'{char}' makes the shell run or expand something the gate never sees, even inside double quotes. "
                    "Write the value out, or use single quotes.")
        elif quote == '"':
            if char == '"':
                quote = None
        elif char in "'\"":
            quote = char
        elif char in UNQUOTED_OPERATORS:
            return ("Commands with shell operators (; & | < > ( ) or a line break) outside quotes are never run: "
                    "they can hide extra actions. Run each command on its own.")
        elif char in WILDCARD_CHARACTERS:
            return (f"'{char}' outside quotes is a wildcard, which the shell turns into file names the gate never sees. "
                    "Name each file explicitly.")
    if quote or escaped:
        return "The command has an unclosed quote or a trailing backslash, so the gate can't tell what it would run."
    return None


# git subcommands that print file contents. Run without naming files, they could show
# files the agent may not read (`git log -p` prints the whole history of every file).
GIT_CONTENT_COMMANDS = {"show", "diff", "grep", "blame", "cat-file", "archive"}
GIT_PATCH_FLAGS = {"-p", "-u", "--patch", "--patch-with-stat", "--patch-with-raw", "--cc", "-c", "--full-diff"}
GIT_NAMES_ONLY_FLAGS = {"--stat", "--name-only", "--name-status", "--numstat", "--shortstat", "--no-patch", "-s", "--quiet"}


def _git_shows_content(words: list[str]) -> bool:
    sub_command, flags = words[1], [w for w in words[2:] if w.startswith("-")]
    patch = any(f in GIT_PATCH_FLAGS or f.startswith(("-U", "-L", "--word-diff", "--unified")) for f in flags)
    if sub_command in ("log", "whatchanged"):
        return patch
    if sub_command in ("show", "diff"):
        return patch or not any(f.split("=")[0] in GIT_NAMES_ONLY_FLAGS for f in flags)
    return sub_command in GIT_CONTENT_COMMANDS


def _check_git_content(words: list[str], cwd: Path, contract: Contract) -> str | None:
    """A git command that prints file contents must name those files after `--`, and each must be readable."""
    if len(words) < 2 or words[0] != "git" or not _git_shows_content(words):
        return None
    named = words[words.index("--") + 1:] if "--" in words else []
    if words[1] in ("show", "cat-file") and not named:
        # `git show HEAD:src/a.ts` names its file too
        named = [w.split(":", 1)[1] for w in words[2:] if not w.startswith("-") and ":" in w]
        if len(named) != len([w for w in words[2:] if not w.startswith("-")]):
            named = []
    hint = (f"'git {words[1]}' like this can print the contents of files {contract.id} doesn't let you read. "
            f"Name the files after '--' (for example 'git {words[1]} -- src/a.ts'), or list names first with --name-only.")
    if not named:
        return hint
    root = Path(contract.scope.root).resolve()
    for name in named:
        path = (cwd / name).resolve()
        if name.startswith(":") or path.is_dir() or not _inside(path, root):
            return f"'{name}' is not a single file inside {contract.id}'s root. {hint}"
        problem = _secret(path) or _forbidden(path, contract)
        if problem:
            return problem
    return None


COMMIT_TYPES = ("feat", "fix", "docs", "test", "refactor", "perf", "style", "build", "ci", "chore", "revert")
COMMIT_PREFIX = rf"^({'|'.join(COMMIT_TYPES)})(\([a-z0-9._/-]+\))?!?: "
COMMIT_SUBJECT = re.compile(COMMIT_PREFIX + r"\S")
COMMIT_FORMAT = (f"Commit messages follow 'type: what changed', with type one of {', '.join(COMMIT_TYPES)} "
                 "(e.g. 'test: cover sortTasksByPriority'), passed with -m.")


def _commit_message(words: list[str]) -> str | None:
    """The first -m/--message of a git commit, or None if the message would come from elsewhere."""
    for i, word in enumerate(words):
        if word in ("-m", "--message") and i + 1 < len(words):
            return words[i + 1]
        if word.startswith("--message="):
            return word.split("=", 1)[1]
        if word.startswith("-") and not word.startswith("--") and "m" in word[1:]:
            # short flags, maybe combined: -m, -am, -mText, -amText
            after = word[word.index("m", 1) + 1:]
            if after:
                return after
            if i + 1 < len(words):
                return words[i + 1]
    return None


def _check_commit(words: list[str]) -> str | None:
    """Every commit an agent makes follows the conventional format, checked here rather than trusted."""
    if words[:2] != ["git", "commit"]:
        return None
    message = _commit_message(words)
    if message is None:
        return f"Pass the commit message with -m (an editor can't open here). {COMMIT_FORMAT}"
    subject = message.splitlines()[0] if message else ""
    if not COMMIT_SUBJECT.match(subject):
        return f"'{subject}' is not a valid commit subject. {COMMIT_FORMAT}"
    return None


def _check_arguments(command: str, cwd: Path, contract: Contract) -> str | None:
    """An allowed command must not point at secrets, forbidden or protected paths."""
    try:
        words = shlex.split(command)
    except ValueError as exc:
        return f"The command's quoting can't be parsed ({exc}), so it is not run."
    for word in words[1:]:
        value = word.split("=", 1)[1] if word.startswith("-") and "=" in word else word
        if not value or value.startswith("-"):
            continue
        path = (cwd / Path(value).expanduser()).resolve()
        problem = _secret(path) or _forbidden(path, contract) or _protected(path)
        if problem:
            return f"The argument '{word}' points at a path the agent can't touch. {problem}"
    if words[:2] == ["git", "push"]:
        return check_push(words, cwd, contract)
    if words[:3] == ["gh", "pr", "create"]:
        return check_pr(words)
    return _check_commit(words) or _check_git_content(words, cwd, contract)


def deny(reason: str) -> Decision:
    return Decision(False, reason)


def _no_contract_hint(why: str, effect: str) -> str:
    return (f"Only reading is allowed because {why}. To {effect}, write a contract draft as "
            f"{drafts_dir()}/<id>.json (same format as {EXAMPLE_CONTRACT}) and ask the person "
            "to review and activate it.")


def _decide_note(action: Action, path: Path, contract: Contract, now: datetime) -> Decision:
    """Memory notes are append-only: a new file, of bounded length, never a change to an existing one.
    The only rule that looks at the disk (does the note exist?); the rest of decide() is pure."""
    if now < contract.limits.starts_at:
        return deny(f"{contract.id} only starts at {contract.limits.starts_at.isoformat()}. Wait until then.")
    if path.exists():
        return deny(f"'{path.name}' already exists and notes are append-only: nobody may change one. "
                    "Write a new note with another name instead.")
    if action.lines is None:
        return deny(f"The gate can't see how long this note is, so it is denied. Create it whole with a tool that "
                    f"writes the full content (at most {MAX_NOTE_LINES} lines).")
    if action.lines > MAX_NOTE_LINES:
        return deny(f"The note has {action.lines} lines; the limit is {MAX_NOTE_LINES}. Keep only what the next agent needs.")
    return Decision(True, "a new memory note (append-only, reviewed by the person later)")


def _current_text(path: str | None) -> str:
    """What a file holds now, so an edit is judged only on what it adds."""
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace") if path else ""
    except OSError:
        return ""


def _prose_in_command(command: str) -> str:
    """The prose a command publishes: a commit message without its 'type:' prefix, a pull request's title and body."""
    try:
        words = shlex.split(command)
    except ValueError:
        return ""  # unparseable commands are denied elsewhere
    if words[:2] == ["git", "commit"]:
        flags, prefixes = ("-m", "--message"), ("--message=",)
        first = _commit_message(words)
        texts = [first] if first is not None else []
    elif words[:3] == ["gh", "pr", "create"]:
        flags, prefixes, texts = ("--title", "-t", "--body", "-b"), ("--title=", "--body="), []
    else:
        return ""
    # every value of those flags, not just the first: a second -m is the commit's body
    texts += [words[i + 1] for i, w in enumerate(words[:-1]) if w in flags]
    texts += [w.split("=", 1)[1] for w in words if w.startswith(prefixes)]
    return "\n".join(re.sub(COMMIT_PREFIX, "", t) for t in dict.fromkeys(texts))


def _check_style(action: Action) -> str | None:
    """The text an allowed write or command would add must follow style.py."""
    if action.effect == "run":
        command = action.command or ""
        return style_problem(command) or colon_problem(_prose_in_command(command))
    if action.effect != "write":
        return None
    if action.text is None:
        return ("The gate can't see the text this call writes, so it is denied. "
                "Use a tool that shows the content (Write, Edit, a patch).")
    replaced = action.replaced if action.replaced is not None else _current_text(action.path)
    problem = style_problem(action.text, replaced)
    if not problem and Path(action.path or "").suffix.lower() in PROSE_SUFFIXES:
        problem = colon_problem(action.text, replaced)
    return problem


def decide(action: Action, contract: Contract | None, now: datetime, why_no_contract: str = "",
           effects_used: int = 0) -> Decision:
    """The heart of the gate. Same inputs, same decision. The style check comes last
    and can only take an allowed action away."""
    decision = _decide(action, contract, now, why_no_contract, effects_used)
    if decision.allowed:
        problem = _check_style(action)
        if problem:
            return deny(problem)
    return decision


def _decide(action: Action, contract: Contract | None, now: datetime, why_no_contract: str = "",
            effects_used: int = 0) -> Decision:
    if action.effect == NO_EFFECT:
        return Decision(True, "no effect on the world")
    if action.effect not in EFFECTS:
        return deny(f"Unknown tool '{action.tool}': the gate does not know what it does, so it is denied. "
                    "Use another tool, or ask the person to teach the adapter about it.")

    path = Path(action.path).resolve() if action.path else None
    if path is not None:
        secret = _secret(path)
        if secret:
            return deny(secret)
        if action.effect == "write":
            if _is_draft(path):
                return Decision(True, "contract drafts are a free zone; a person activates them")
            if contract is not None and is_note_path(path, contract.scope.root):
                return _decide_note(action, path, contract, now)
            protected = _protected(path)
            if protected:
                return deny(protected)
            if _is_spec_draft(path, contract) and not _forbidden(path, contract):
                return Decision(True, "a spec draft: it binds nothing until a person activates a contract for it")

    if action.effect == "read":
        forbidden = _forbidden(path, contract) if path is not None else None
        if forbidden:
            return deny(forbidden[:-1] + ", even for reading.")
        return Decision(True, "reading is allowed")

    if action.effect == "run":
        planning = _harness_planning(action) or _closing(action, contract)
        if planning:
            return planning

    if contract is None:
        return deny(_no_contract_hint(why_no_contract, action.effect))
    if now < contract.limits.starts_at:
        return deny(f"{contract.id} only starts at {contract.limits.starts_at.isoformat()}. Wait until then.")
    if action.effect not in contract.authority.effects:
        return deny(f"{contract.id} does not grant the '{action.effect}' effect. If it is needed, stop and "
                    f"write the next version of the contract as a draft in {drafts_dir()}/ for the person "
                    "to review; do not look for a way around it.")

    root = Path(contract.scope.root).resolve()

    if action.effect == "write":
        if path is None or not _inside(path, root):
            return deny(f"'{path}' is outside {contract.id}'s root ({root}).")
        forbidden = _forbidden(path, contract)
        if forbidden:
            return deny(forbidden)
        relative = path.relative_to(root).as_posix()
        if relative == NOTES_FOLDER or relative.startswith(NOTES_FOLDER + "/"):
            return deny(f"'{relative}' holds the notes the person reviewed; they change only through a pull request "
                        f"the person merges. Leave a new note in {memory_dir(contract.scope.root)}/ instead.")
        if contract.mode == "night" and _is_agent_instructions(relative):
            return deny(f"'{relative}' instructs future agents. Night contracts never change agent instructions: "
                        "put the proposed text in your final summary for the person to review in the morning.")
        if not _matches(relative, contract.scope.write):
            return deny(f"'{relative}' is not in {contract.id}'s writable paths: {', '.join(contract.scope.write)}.")

    if action.effect == "run":
        command = (action.command or "").strip()
        hazard = _shell_hazard(command)
        if hazard:
            return deny(hazard)
        cwd = Path(action.cwd or ".").resolve()
        if not _inside(cwd, root):
            return deny(f"Commands may only run inside {contract.id}'s root ({root}), not in '{cwd}'. "
                        f"From elsewhere, use exactly: cd {root} && <command>")
        if not _allowed_command(command, contract.authority.commands):
            return deny(f"'{command}' is not one of {contract.id}'s commands: {', '.join(contract.authority.commands)}.")
        problem = _check_arguments(command, cwd, contract)
        if problem:
            return deny(problem)

    if effects_used >= contract.limits.max_effects:
        return deny(f"{contract.id} has spent its whole budget ({contract.limits.max_effects} effects). Stop here, "
                    f"report what is done, and write the next version as a draft in {drafts_dir()}/ if more is needed.")

    unattended = action.effect == "run" and _unattended(action, contract)
    return Decision(True, f"within {contract.id} ({effects_used + 1}/{contract.limits.max_effects} effects)"
                    + (", a commit on the agent's own branch" if unattended else ""), unattended)


def _unattended(action: Action, contract: Contract) -> bool:
    """An allowed commit on the agent's own branch. Commits stay local and the contract already
    granted them, so asking the person each time adds nothing; on the main line they still decide."""
    try:
        words = shlex.split(action.command or "")
    except ValueError:
        return False
    return words[:2] == ["git", "commit"] and on_own_branch(Path(action.cwd or ".").resolve(), contract)


def evaluate(action: Action, now: datetime | None = None) -> Decision:
    """Load the active contract, decide, and record the decision. What adapters call."""
    return evaluate_all([action], now)


def evaluate_all(actions: list[Action], now: datetime | None = None) -> Decision:
    """Decide one tool call that acts on several things at once (e.g. a patch touching
    three files). It passes only if every part passes. If one part is denied, the call
    doesn't run, so every part is recorded as denied and no budget is spent."""
    now = now or datetime.now(timezone.utc)
    contract, why = load_active_contract(now)
    if not actions:
        return Decision(False, "The tool call names nothing the gate can check, so it is denied.")
    used = evidence.effects_used(contract.id, contract.version) if contract else 0
    decisions = []
    actions = [normalize(action) for action in actions]
    for action in actions:
        decision = decide(action, contract, now, why, used)
        decisions.append(decision)
        if decision.allowed and action.effect in evidence.BUDGETED_EFFECTS:
            used += 1  # later parts of the same call see the budget this one would spend
    denied = next((d for d in decisions if not d.allowed), None)
    for action, decision in zip(actions, decisions):
        if denied and decision.allowed:
            decision = Decision(False, f"part of one call with a denied action: {denied.reason}")
        evidence.record_decision(
            now,
            contract.id if contract else None,
            contract.version if contract else None,
            action.tool,
            action.effect,
            action.path or action.command or "",
            decision.allowed,
            decision.reason,
        )
    if denied:
        return denied
    return decisions[-1] if len(decisions) == 1 else Decision(True, f"all {len(decisions)} parts allowed")
