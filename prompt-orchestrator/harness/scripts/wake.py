"""Clear and wake: the records behind a rotation that needs no click.

The session that rotates records a wake entry, starts a scheduled waker and clears itself. A cleared
session runs no hook until a message arrives, so the waker waits for the clear in the app's session
record, sends the entry's message, and the prompt hook of the woken session claims the lineage.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import sys
import time
from pathlib import Path

import harness_lib as h

SELF_TOOL = "mcp__ccd_session_mgmt__get_session"
CLEAR_TOOL = "mcp__ccd_session_mgmt__clear_session"
SEND_TOOL = "mcp__ccd_session_mgmt__send_message"
CREATE_TOOL = "mcp__scheduled-tasks__create_scheduled_task"
RUN_TOOL = "mcp__scheduled-tasks__run_scheduled_task"
APP_ID_RE = re.compile(r"\Alocal_[A-Za-z0-9-]+\Z")
WAKE_RE = re.compile(r"harness wake: ([a-z0-9][a-z0-9-]*) ([0-9a-f]{16})\b")
TTL = 30 * 60    # the waker ignores an older entry
KEEP = 86400
WAIT = 240       # one `rotate due` waits this long, under the 300 second Bash timeout it asks for
CLAIM = 120      # a second waker leaves a claimed entry alone
POLL = 2


# ---------------------------------------------------------------- the app's session record

def app_home() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Claude"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Claude"


def app_record(app_id: str) -> dict | None:
    if not APP_ID_RE.match(app_id or ""):
        return None
    for path in app_home().glob(f"claude-code-sessions/*/*/{app_id}.json"):
        record = h.read_json(path)
        if isinstance(record, dict):
            return record
    return None


def cleared(entry: dict) -> bool:
    """Whether the app cleared the session after the entry was recorded."""
    history = (app_record(entry["app_session"]) or {}).get("clearHistory") or {}
    return ((history.get("current") or {}).get("clearedAt") or 0) >= entry["ts"] * 1000


# ---------------------------------------------------------------- entries

def folder() -> Path:
    return h.state_dir() / "wakes"


def path_of(token: str) -> Path:
    return folder() / f"{token}.json"


def entries() -> list[dict]:
    found = (h.read_json(p) for p in sorted(folder().glob("*.json")))
    return [e for e in found if isinstance(e, dict)]


def add(sid: str, lineage: str, lineage_dir: Path, seq: int, app_session: str) -> dict:
    """One pending entry per lineage. A new one replaces the old."""
    with h.lock("wakes"):
        for old in entries():
            if old.get("lineage_dir") == str(lineage_dir) or time.time() - old.get("ts", 0) > KEEP:
                path_of(old.get("token", "")).unlink(missing_ok=True)
        entry = {"token": secrets.token_hex(8), "sid": sid, "lineage": lineage, "lineage_dir": str(lineage_dir),
                 "seq": seq, "app_session": app_session, "ts": time.time(), "claimed": 0, "sent": False}
        h.write_json(path_of(entry["token"]), entry)
    return entry


def pending_for(sid: str) -> dict | None:
    """The fresh entry this session recorded."""
    return next((e for e in entries() if e.get("sid") == sid and time.time() - e.get("ts", 0) < TTL), None)


def from_message(prompt: str) -> dict | None:
    """The entry a wake message names, while its lineage still waits at the recorded handover."""
    for lineage, token in WAKE_RE.findall(prompt or ""):
        entry = h.read_json(path_of(token))
        if not isinstance(entry, dict) or entry.get("lineage") != lineage:
            continue
        state = h.read_json(Path(entry["lineage_dir"]) / "state.json", {}) or {}
        if state.get("holder") == entry["sid"] and state.get("seq") == entry["seq"]:
            return entry
    return None


def used(entry: dict) -> None:
    with h.lock("wakes"):
        path_of(entry["token"]).unlink(missing_ok=True)


def due(wait: float = WAIT) -> tuple[dict | None, bool]:
    """(an entry whose session is cleared, whether others still wait). Waits for the first clear."""
    end = time.time() + wait
    while True:
        with h.lock("wakes"):
            open_ = [e for e in entries() if not e.get("sent") and time.time() - e.get("ts", 0) < TTL
                     and time.time() - e.get("claimed", 0) > CLAIM]
            for entry in open_:
                if cleared(entry):
                    entry["claimed"] = time.time()
                    h.write_json(path_of(entry["token"]), entry)
                    return entry, True
        if not open_ or time.time() >= end:
            return None, bool(open_)
        time.sleep(POLL)


def sent(token: str) -> None:
    """The woken session may already have used the entry, so a missing one stays missing."""
    with h.lock("wakes"):
        entry = h.read_json(path_of(token)) if re.fullmatch(r"[0-9a-f]{16}", token or "") else None
        if isinstance(entry, dict):
            entry["sent"] = True
            h.write_json(path_of(token), entry)


# ---------------------------------------------------------------- the waker

def message(entry: dict) -> str:
    return (f"harness wake: {entry['lineage']} {entry['token']}. Context rotation cleared this session. The harness "
            "hook adds the charter and the handover, so verify them before other work.")


def is_wake_send(tool_input: dict) -> bool:
    """Exactly a recorded entry's message to its own session."""
    return set(tool_input) == {"session_id", "message"} and any(
        tool_input["session_id"] == e.get("app_session") and str(tool_input["message"]).strip() == message(e)
        for e in entries())


def waker_prompt(ctl: str) -> str:
    return (f"harness waker run. Run `{ctl} rotate due` alone with a Bash timeout of 300000 and follow its output. "
            "Do nothing else.")


def waker_task(ctl: str) -> dict:
    """The manual scheduled task, as `create_scheduled_task` takes it. The id changes with the prompt, so an
    upgraded harness never runs an old one."""
    prompt = waker_prompt(ctl)
    return {"taskId": f"harness-waker-{hashlib.sha256(prompt.encode()).hexdigest()[:8]}",
            "description": "Wake a session after a harness context rotation", "prompt": prompt}
