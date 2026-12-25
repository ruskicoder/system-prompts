"""The calls the gate approves without a permission prompt: the harness's own files and commands.

Claude Code refuses files outside the project, so a rotation would stall on the lineage folder.
Approval is narrow on purpose, and the other calls keep the user's permission rules:

- Read of a file in this session's lineage folder, and Write or Edit of its charter, handover and
  receipt by the holder. Hook-owned state stays out, because it holds grants and confirmations.
- One plain `harnessctl.py rotate|intent|decide|park|parked` command for this session.
"""
from __future__ import annotations

import os
import re
import shlex
import sys
from pathlib import Path

import ledger
import risk
import rotation

# group -> (actions, or None for one free text, or () for none; options besides --session)
COMMANDS = {
    "rotate": (("snapshot", "check", "status"), ()),
    "intent": (("propose", "show"), ("--restate", "--path", "--target", "--class")),
    "decide": (None, ("--undo",)),
    "park": ((), ("--question", "--action")),
    "parked": ((), ()),
}
INTERPRETERS = ("python3", "python", "py")


def literal(command: str) -> bool:
    """One command as written: no chaining, redirect, substitution, expansion, glob or newline."""
    single = double = False
    for char in command:
        if char in "\n\r\\":
            return False
        if char == "'" and not double:
            single = not single
        elif char == '"' and not single:
            double = not double
        elif not single and (char in "$`" or (not double and char in ";&|<>()*?[{")):
            return False
    return not (single or double)


def own_command(command: str, sid: str) -> bool:
    """`<python> <installed harnessctl.py> <group> ...` acting on this session, and nothing else."""
    if not literal(command):
        return False
    words = shlex.split(command)
    if not words or words[0] not in (*INTERPRETERS, Path(sys.executable).as_posix()):
        return False
    rest = words[1:]
    while rest[:1] in (["-B"], ["-I"]):
        rest = rest[1:]
    scripts = (rotation.ctl_path().as_posix(), os.path.realpath(rotation.ctl_path()))
    if len(rest) < 2 or rest[0] not in scripts or rest[1] not in COMMANDS:
        return False
    actions, options = COMMANDS[rest[1]]
    free, position = [], 2
    while position < len(rest):
        word = rest[position]
        name, joined, value = word.partition("=")
        if not word.startswith("-"):
            free.append(word)
        else:
            if name != "--session" and name not in options:
                return False
            if not joined:
                position += 1
                value = rest[position] if position < len(rest) else "-"
                if value.startswith("-"):
                    return False
            if name == "--session" and value != sid:
                return False
        position += 1
    if actions is None:
        return len(free) == 1
    return (len(free) == 1 and free[0] in actions) if actions else not free


def real_target(path: str) -> Path | None:
    """The file a tool would touch. A relative or non-canonical path is not approved."""
    if not os.path.isabs(path) or os.path.normpath(path) != path:
        return None
    return Path(os.path.realpath(path))


def lineage_file(ctx: ledger.Ctx, path: Path, write: bool) -> bool:
    if not ctx.ldir or path.parent != Path(os.path.realpath(ctx.ldir)):
        return False
    if not write:
        return True
    linked = path.exists() and path.stat().st_nlink > 1
    return ctx.lineage.get("holder") == ctx.sid and not linked and bool(risk.LINEAGE_FILES.match(path.name))


def approves(ctx: ledger.Ctx, tool: str, tool_input: dict) -> bool:
    """Whether the main session's call is housekeeping the gate may approve."""
    if tool == "Bash":
        return own_command(str(tool_input.get("command", "")), ctx.sid)
    if tool not in ("Read", "Write", "Edit"):
        return False
    path = real_target(str(tool_input.get("file_path", "")))
    if not path:
        return False
    return lineage_file(ctx, path, tool != "Read")
