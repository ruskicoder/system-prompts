"""The calls the gate approves without a permission prompt: the harness's own files and commands.

Claude Code refuses files outside the project, so a rotation would stall on the lineage folder.
Approval is narrow on purpose, and the other calls keep the user's permission rules:

- Read of a file in this session's lineage folder, and Write or Edit of its charter, handover and
  receipt by the holder. Hook-owned state stays out, because it holds grants and confirmations.
- Read of the handover's `Read first` files during the verify stage, except private files.
- One plain `harnessctl.py rotate|intent|decide|park|parked` command for this session.
- The calls of a due rotation in exactly the printed form (get_session self, the waker's create and run,
  clear_session self), and the waker run's send of a recorded wake message.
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
import wake

# group -> (actions, or None for one free text, or () for none; options besides --session)
COMMANDS = {
    "rotate": (("snapshot", "check", "verify", "status", "wake", "due"), ("--app-session",)),
    "intent": (("propose", "show"), ("--restate", "--path", "--target", "--class")),
    "decide": (None, ("--undo",)),
    "park": ((), ("--question", "--action")),
    "parked": ((), ()),
}
INTERPRETERS = ("python3", "python", "py")
PRIVATE_NAME_RE = re.compile(r"\A\.env|\.(?:pem|key|p12|pfx|kdbx)\Z|\Aid_|credential|secret|token|passw", re.I)
SYSTEM_ROOTS = ("/proc", "/sys", "/dev", "/etc", "/run", "/root")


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
    if rest[1] == "rotate" and free[:1] == ["sent"]:
        return len(free) == 2 and bool(re.fullmatch(r"[0-9a-f]{16}", free[1]))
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


def private(path: Path) -> bool:
    """A file the harness never approves by itself, whatever a charter lists."""
    text = path.as_posix()
    if any(text == root or text.startswith(root + "/") for root in SYSTEM_ROOTS) or PRIVATE_NAME_RE.search(path.name):
        return True
    home = Path(os.path.realpath(Path.home()))
    if home not in path.parents:
        return False
    rel = path.relative_to(home).as_posix()
    if re.match(r"\.claude/projects/[^/]+/memory/|\.config/Claude/side-session-notes/", rel):
        return False
    return any(part.startswith(".") for part in rel.split("/"))


def read_first(ctx: ledger.Ctx, path: Path) -> bool:
    """A `Read first` file of the charter as it was handed over, while the successor verifies."""
    if ctx.rot.get("stage") != "verifying" or not ctx.ldir:
        return False
    handed = ctx.rot.get("predecessor") or {}
    charter = rotation.read_text(ctx.ldir / "charter.md")
    if rotation.digest(charter) != handed.get("charter_sha"):
        return False
    listed = rotation.read_first(charter, handed.get("cwd") or ".")
    return path in listed and path.is_file() and not private(path)


def rotation_step(ctx: ledger.Ctx, tool: str, tool_input: dict) -> str | None:
    """Which rotation call this is, when its input is exactly the printed one."""
    if tool == wake.SELF_TOOL and tool_input == {"session_id": "self"}:
        return "self"
    if tool == wake.CLEAR_TOOL and tool_input.get("session_id") == "self" \
            and not set(tool_input) - {"session_id", "session"}:
        return "clear"
    task = wake.waker_task(rotation.ctl())
    if tool == wake.CREATE_TOOL and tool_input == task:
        return "create"
    if tool == wake.RUN_TOOL and tool_input == {"taskId": task["taskId"]}:
        return "run"
    return None


def approves(ctx: ledger.Ctx, tool: str, tool_input: dict) -> bool:
    """Whether the main session's call is housekeeping the gate may approve."""
    if tool == "Bash":
        return own_command(str(tool_input.get("command", "")), ctx.sid)
    if tool == wake.SEND_TOOL:
        return bool(ctx.session.get("waker_run")) and wake.is_wake_send(tool_input)
    if tool not in ("Read", "Write", "Edit"):
        return False
    path = real_target(str(tool_input.get("file_path", "")))
    if not path:
        return False
    return lineage_file(ctx, path, tool != "Read") or (tool == "Read" and read_first(ctx, path))
