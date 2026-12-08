"""Typography agents may not add to any text they write: arrows, long dashes, emojis, and
quotes other than the plain ASCII ".

These characters mark text as machine-written and differ from how the person writes. An
instruction to avoid them can be ignored; the gate can't. It checks every text an agent
adds: file contents, commit messages, pull request titles and bodies (they are commands).

Only what the agent adds counts. A file that already holds an arrow can still be edited,
as long as the edit doesn't add another one: the agent is never forced to rewrite text
it didn't write.
"""

from __future__ import annotations

import re
from collections import Counter

# (first, last, what it is, what to write instead)
BANNED_RANGES = (
    (0x2013, 0x2014, "a long dash", "use ';', ',', parentheses or a plain '-'"),
    (0x2190, 0x21FF, "an arrow", "use words or '->'"),
    (0x27F0, 0x27FF, "an arrow", "use words or '->'"),
    (0x2900, 0x297F, "an arrow", "use words or '->'"),
    (0x2B00, 0x2BFF, "an arrow or emoji", "use words or '->'"),
    (0x00AB, 0x00AB, "a typographic quote", "use plain double quotes \""),
    (0x00BB, 0x00BB, "a typographic quote", "use plain double quotes \""),
    (0x2039, 0x203A, "a typographic quote", "use plain double quotes \""),
    (0x201C, 0x201E, "a typographic quote", "use plain double quotes \""),
    (0x231A, 0x231B, "an emoji", "remove it"),
    (0x23E9, 0x23FA, "an emoji", "remove it"),
    (0x2600, 0x27BF, "an emoji", "remove it"),
    (0xFE0F, 0xFE0F, "an emoji", "remove it"),
    (0x1F000, 0x1FAFF, "an emoji", "remove it"),
)


def _banned(char: str) -> tuple[str, str] | None:
    code = ord(char)
    return next(((what, instead) for first, last, what, instead in BANNED_RANGES if first <= code <= last), None)


def added_banned(new: str, old: str = "") -> list[str]:
    """The banned characters that appear more often in new than in old, in order of first use."""
    before = Counter(old)
    counts = Counter(c for c in new if _banned(c))
    return [c for c in dict.fromkeys(new) if c in counts and counts[c] > before[c]]


def style_problem(new: str, old: str = "") -> str | None:
    """Why the text can't be written, or None if it adds nothing banned."""
    chars = added_banned(new, old)
    if not chars:
        return None
    fixes = dict.fromkeys(f"for {what}, {instead}" for what, instead in map(_banned, chars))
    shown = " ".join(f"'{c}' (U+{ord(c):04X})" for c in chars[:5])
    return (f"The text adds characters agents may not write: {shown}. {'; '.join(fixes)}. "
            f"{STYLE_RULE}")


STYLE_RULE = ("In anything you write (files, commit messages, pull requests) never add arrows like '→', "
              "long dashes '—' or '–', emojis, or quotes like '«»' or '“”'; use plain double quotes \".")


# "Label: explanation" is the other tell. The person uses ':' rarely and ';' often, so colons are
# rationed, not banned: a text may add FREE_COLONS of them, plus one more for each ';' it adds.
# Colons are everywhere in code, so this rule only reads prose (text files, commit messages,
# pull request texts), outside code spans and blocks.
PROSE_SUFFIXES = (".md", ".mdx", ".markdown", ".txt", ".rst")
FREE_COLONS = 1
PROSE_COLON = re.compile(r"(?<=\S):(?=[*_]*(?:\s|$))")  # "**Fast:** it caches" too
SEMICOLON = re.compile(r";(?=\s|$)")
CODE_SPAN = re.compile(r"`[^`\n]*`")
# Lines that are data, not prose: YAML keys (front matter) and Markdown link definitions.
DATA_LINE = re.compile(r"^\s*(?:-\s+)?[a-z_][a-z0-9_-]*:(?:\s|$)|^\s*\[[^\]]+\]:\s")

COLON_RULE = ("In prose (Markdown and text files, commit messages, pull requests) use ':' sparingly and prefer ';'; "
              "avoid 'label: explanation' lines. Each text may add one such colon, plus one more for each ';' it adds.")


def _prose_lines(text: str) -> list[str]:
    """The lines of prose in a text, with code spans removed and code blocks and data lines skipped."""
    lines, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif not fenced and not DATA_LINE.match(line):
            lines.append(CODE_SPAN.sub("", line))
    return lines


def prose_colons(text: str) -> int:
    """How many colons in the text introduce an explanation, outside code."""
    return sum(len(PROSE_COLON.findall(line)) for line in _prose_lines(text))


def prose_semicolons(text: str) -> int:
    return sum(len(SEMICOLON.findall(line)) for line in _prose_lines(text))


def colon_problem(new: str, old: str = "") -> str | None:
    """Why the prose can't be written, or None if its colons stay within the ration."""
    colons = prose_colons(new) - prose_colons(old)
    allowed = FREE_COLONS + max(prose_semicolons(new) - prose_semicolons(old), 0)
    if colons <= allowed:
        return None
    return (f"The text adds {colons} colons after a word but may add only {allowed}. "
            f"Turn some into ';', a comma or a new sentence. {COLON_RULE}")
