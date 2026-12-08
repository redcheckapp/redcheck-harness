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

from collections import Counter

# (first, last, what it is, what to write instead)
BANNED_RANGES = (
    (0x2013, 0x2014, "a long dash", "use ':', ',', parentheses or a plain '-'"),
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
              "long dashes '—' or '–', emojis, or quotes like '«»' or '“”': use plain double quotes \".")
