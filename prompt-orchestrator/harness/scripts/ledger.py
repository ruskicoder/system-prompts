"""State the gates share: the session and lineage scope, the decision log, parked items and AFK.

The scope is the lineage state when the session has a role, else a table in the session state. Hooks
write this state. The gate refuses model edits of these files.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import harness_lib as h

WAIT_STEP = 10  # seconds between two looks for a newer waiter

STATE_FILE = "state.json"
TABLE_ROWS = 15
PROMPTS_KEPT = 20


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40].strip("-") or "session"


def lineage_base(cwd=None) -> Path:
    configured = h.table("rotation", cwd)["dir"]
    return Path(configured).expanduser() if configured else h.state_dir() / "lineage"


class Ctx:
    """One hook invocation's view of a session."""

    def __init__(self, sid: str):
        self.sid = sid or "unknown"
        self.session = h.load_session(self.sid)
        folder = self.session.get("lineage_dir")
        self.ldir = Path(folder) if folder else None
        self.lineage = (h.read_json(self.ldir / STATE_FILE, {}) or {}) if self.ldir else None
        self._saved = self._snapshot()

    def _snapshot(self):
        return json.dumps([self.session, self.lineage], sort_keys=True, default=str)

    @property
    def has_role(self) -> bool:
        """A lineage the user named. One made by a snapshot alone brings no contract or role rules."""
        if not self.ldir:
            return False
        made_by_snapshot = re.fullmatch(r"session .{1,8}", str(self.lineage.get("role", "")))  # older state
        return not self.lineage.get("auto", bool(made_by_snapshot))

    @property
    def scope(self) -> dict:
        return self.lineage if self.ldir else self.session.setdefault("scope", {})

    @property
    def rot(self) -> dict:
        return self.session.setdefault("rot", {})

    def folder(self) -> Path:
        return self.ldir or h.state_dir() / "logs" / h.safe_name(self.sid)

    def save(self) -> None:
        if self._snapshot() == self._saved:
            return
        h.save_session(self.sid, self.session)
        if self.ldir:
            h.write_json(self.ldir / STATE_FILE, self.lineage)
        self._saved = self._snapshot()

    def join(self, folder: Path, state: dict) -> None:
        """Move this session into a lineage and carry its own scope and logs along."""
        own = self.session.pop("scope", {})
        old_logs = self.folder()
        self.ldir, self.lineage = folder, state
        for key, value in own.items():
            self.lineage.setdefault(key, value)
        self.session["lineage"] = state["id"]
        self.session["lineage_dir"] = str(folder)
        for name in ("decisions.jsonl", "parked.jsonl"):
            rows = read_rows(old_logs / name)
            if rows:
                write_rows(folder / name, read_rows(folder / name) + rows)
                (old_logs / name).unlink(missing_ok=True)


def new_role(ctx: Ctx, role: str, cwd=None) -> str:
    """A folder for the role's contract, decisions and parked items. Returns its name."""
    base = lineage_base(cwd)
    stem, number = slug(role), 1
    while True:
        name = stem if number == 1 else f"{stem}-{number}"
        try:
            (base / name).mkdir(parents=True)
            break
        except FileExistsError:
            number += 1
    ctx.join(base / name, {"id": name, "role": role, "auto": False, "holder": ctx.sid})
    return name


# ---------------------------------------------------------------- JSON lines

def read_rows(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def write_rows(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------- decision log

def add_decision(ctx: Ctx, decision: str, tier: int, *, factors=None, undo: str = "", source: str = "gate",
                 key: str | None = None, agent: str | None = None) -> dict:
    """Append one row, or count up the unreported row that has the same key."""
    path = ctx.folder() / "decisions.jsonl"
    rows = read_rows(path)
    for row in rows:
        if key and row.get("key") == key and not row.get("reported") and row.get("agent") == agent:
            row["count"] = row.get("count", 1) + 1
            row["ts"] = time.time()
            break
    else:
        row = {"id": f"D-{len(rows) + 1}", "ts": time.time(), "session": ctx.sid, "agent": agent, "source": source,
               "decision": decision, "tier": tier, "factors": factors or {}, "undo": undo, "key": key,
               "count": 1, "reported": False}
        rows.append(row)
    write_rows(path, rows)
    return row


def decisions(ctx: Ctx) -> list[dict]:
    return read_rows(ctx.folder() / "decisions.jsonl")


def mark_reported(ctx: Ctx, ids) -> None:
    path = ctx.folder() / "decisions.jsonl"
    rows = read_rows(path)
    for row in rows:
        if row.get("id") in ids:
            row["reported"] = True
    write_rows(path, rows)


def cell(text) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")[:140] or "none"


def decision_table(rows: list[dict], path: Path) -> str:
    lines = ["| id | decision | tier | undo |", "|---|---|---|---|"]
    for row in rows[:TABLE_ROWS]:
        count = f" (x{row['count']})" if row.get("count", 1) > 1 else ""
        agent = f"[agent {row['agent'][:8]}] " if row.get("agent") else ""
        lines.append(f"| {row['id']} | {cell(agent + row['decision'])}{count} | T{row['tier']} | {cell(row.get('undo'))} |")
    if len(rows) > TABLE_ROWS:
        lines.append(f"{len(rows) - TABLE_ROWS} more row(s) in {path}")
    return "\n".join(lines)


# ---------------------------------------------------------------- parked items

def parked(ctx: Ctx) -> list[dict]:
    return read_rows(ctx.folder() / "parked.jsonl")


def park(ctx: Ctx, question: str, action: str = "", key: str | None = None) -> dict:
    path = ctx.folder() / "parked.jsonl"
    rows = read_rows(path)
    for row in rows:
        if key and row.get("key") == key and row.get("state") != "answered":
            return row
    row = {"id": f"P-{len(rows) + 1}", "ts": time.time(), "session": ctx.sid, "question": question,
           "action": action, "key": key, "state": "parked", "reply": ""}
    write_rows(path, rows + [row])
    return row


def answer_asked(ctx: Ctx, reply: str) -> tuple[dict | None, dict | None]:
    """Stamp the user's words on the item in `asked` state and move on to the next parked one."""
    path = ctx.folder() / "parked.jsonl"
    rows = read_rows(path)
    done = next((r for r in rows if r.get("state") == "asked"), None)
    if not done:
        return None, None
    done.update(state="answered", reply=reply[:2000])
    following = next((r for r in rows if r.get("state") == "parked"), None)
    if following:
        following["state"] = "asked"
    write_rows(path, rows)
    return done, following


def ask_first_parked(ctx: Ctx) -> dict | None:
    path = ctx.folder() / "parked.jsonl"
    rows = read_rows(path)
    first = next((r for r in rows if r.get("state") == "parked"), None)
    if first:
        first["state"] = "asked"
        write_rows(path, rows)
    return first


# ---------------------------------------------------------------- grants and AFK

def afk_active(scope: dict, now: float | None = None) -> bool:
    afk = scope.get("afk")
    return bool(afk) and not afk.get("ended") and (now or time.time()) < afk.get("until", 0)


def gates_skipped(ctx: Ctx, cwd) -> bool:
    """Whether the intent check and the decision log are off here: the session phrase, else the
    project in the user config. The stop list and the harness's own files stay protected."""
    chosen = ctx.scope.get("bypass") or h.project_gates(ctx.session.get("home") or cwd)
    return chosen == "off"


# ---------------------------------------------------------------- one time texts

def news(session: dict, key: str, text: str) -> bool:
    """Whether the session has not been told this text under this key. A hook text comes once, and again only
    after a change. `forget` starts over when a compaction took the text away."""
    told, mark = session.setdefault("told", {}), hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]
    if told.get(key) == mark:
        return False
    told[key] = mark
    return True


def forget(session: dict) -> None:
    session.pop("told", None)


# ---------------------------------------------------------------- the wait of the wake hooks

def light_wait(step: str, script: str, kind: str, arm, decide) -> int:
    """A wake hook that holds little memory while it waits, and ends when a newer one of the session waits.

    `wake` runs `arm` and `decide` as short child processes, because both load transcripts and app records.
    The exit code 2 wakes the idle session with the text on stderr."""
    raw = sys.stdin.read()
    if step == "arm":
        print(json.dumps(arm(json.loads(raw or "{}"))))
        return 0
    if step == "decide":
        given = json.loads(raw)
        print(json.dumps(decide(given["data"], given["armed"])))
        return 0

    def child(name: str, text: str):
        done = subprocess.run([sys.executable, "-B", script, name], input=text, stdout=subprocess.PIPE, text=True)
        return json.loads(done.stdout or "null")

    armed = child("arm", raw)
    if not armed:
        return 0
    data = json.loads(raw)
    while (left := armed["start"] + armed["seconds"] - time.time()) > 0:
        time.sleep(min(WAIT_STEP, left))
        if Ctx(data["session_id"]).session.get(kind, {}).get("token") != armed["token"]:
            return 0
    message = child("decide", json.dumps({"data": data, "armed": armed}))
    if message:
        print(message, file=sys.stderr)
    return 2 if message else 0


def remember_prompt(scope: dict, words: str) -> None:
    scope["prompts"] = (scope.get("prompts", []) + [words[:2000]])[-PROMPTS_KEPT:]
