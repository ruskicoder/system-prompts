"""Just enough shell syntax for the blast radius table: substitutions, tokens, simple commands, flags."""
from __future__ import annotations

import re
import shlex

HEREDOC_RE = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_]\w*)\1([^\n]*)\n(.*?)^[ \t]*\2[ \t]*$", re.S | re.M)
SEPARATORS = set(";&|()\n")


def closing_paren(text: str, start: int) -> int:
    """The index past the parenthesis that closes a group opened just before `start`."""
    depth, end = 1, start
    while end < len(text) and depth:
        depth += {"(": 1, ")": -1}.get(text[end], 0)
        end += 1
    return end


def substitutions(text: str) -> tuple[list[str], str]:
    """The commands inside `$(...)`, `<(...)`, `>(...)` and backticks, and the text with each one
    replaced by a plain word. Single quotes and comments keep text literal."""
    found, kept, i, single, double = [], [], 0, False, False
    while i < len(text):
        char, end = text[i], i + 1
        if char == "\\" and not single:
            end = i + 2
        elif char == "'" and not double:
            single = not single
        elif char == '"' and not single:
            double = not double
        elif char == "#" and not (single or double) and (i == 0 or text[i - 1] in " \t\n;&|("):
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
            i = end
            continue
        elif not single and (text.startswith("$(", i) or (not double and text.startswith(("<(", ">("), i))):
            end = closing_paren(text, i + 2)
            if not text.startswith("$((", i):
                found.append(text[i + 2:end - 1])
            kept.append("SUB")
            i = end
            continue
        elif not single and char == "`" and text.find("`", i + 1) > i:
            end = text.find("`", i + 1) + 1
            found.append(text[i + 1:end - 1])
            kept.append("SUB")
            i = end
            continue
        kept.append(text[i:end])
        i = end
    return found, "".join(kept)


def tokenize(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def split_segments(tokens: list[str]):
    """Yield (words, redirects, piped) per simple command."""
    parts, redirects, piped = [], [], False
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token and set(token) <= SEPARATORS:
            if parts or redirects:
                yield parts, redirects, piped
            parts, redirects, piped = [], [], token == "|"
        elif token and set(token) <= set("<>&|") and ("<" in token or ">" in token):
            following = tokens[i + 1] if i + 1 < len(tokens) else ""
            if parts and parts[-1].isdigit():
                parts.pop()
            if ">" in token and not (token.endswith("&") and (following.isdigit() or following == "-")):
                redirects.append((">>" in token, following))
            i += 1
        else:
            parts.append(token)
        i += 1
    if parts or redirects:
        yield parts, redirects, piped


def plain(args: list[str]) -> list[str]:
    return [a for a in args if not a.startswith("-")]


def has_flag(args: list[str], *names: str) -> bool:
    for arg in args:
        for name in names:
            if arg == name or arg.startswith(name + "="):
                return True
            if len(name) == 2 and name[0] == "-" and re.fullmatch(r"-[A-Za-z]+", arg) and name[1] in arg:
                return True
    return False


def without_values(args: list[str], *flags: str) -> list[str]:
    """Drop the named options together with their values."""
    out, skip = [], False
    for arg in args:
        if skip or arg.split("=", 1)[0] in flags:
            skip = not skip and "=" not in arg
            continue
        out.append(arg)
    return out
