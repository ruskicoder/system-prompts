"""Memory care: a finished session holds no RAM, and a session answers for what it leaves behind.

The desktop app keeps one process per chat running, each with its own MCP servers. A finished session is one
that a newer session of the same title took over from, that stood down, or that sat idle for hours. The sweep
ends the process of a finished session. The chat stays listed, and a later message starts the process again.
Sessions started in a terminal are left alone. The process list comes from /proc, so other systems do nothing.

    harnessctl.py resources [sweep]                    show the sessions, or stop the finished ones now
    harnessctl.py leftovers                            what this session left behind
    harnessctl.py leftovers keep ID --why "reason"     record why an item stays
"""
from __future__ import annotations

import json
import os
import re
import signal
import time
from pathlib import Path

import harness_lib as h
import history
import ledger
import rotation

PROC = Path("/proc")
SWEEP_EVERY = 5 * 60
COMMAND_MARK = "shell-snapshots/"  # the Bash and Monitor tools run their commands through a shell snapshot
TMP_RE = re.compile(r"/tmp/[A-Za-z0-9_][A-Za-z0-9._@+-]*")
SHARED_TMP = re.compile(r"^/tmp/(claude-\d+|claude|systemd-private-.*|snap-private-tmp)$")
SHOW = 12
MIN_MB = 5  # smaller helper processes are noise in a list a session must answer


# ---------------------------------------------------------------- processes

def processes() -> dict[int, dict]:
    """pid -> parent, arguments and MB held in RAM and swap. Empty where there is no /proc."""
    out = {}
    try:
        names = [name for name in os.listdir(PROC) if name.isdigit()]
    except OSError:
        return out
    for name in names:
        try:
            status = (PROC / name / "status").read_text(errors="replace")
            args = (PROC / name / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
        except OSError:
            continue
        number = {key: int(value) for key, value in re.findall(r"^(PPid|VmRSS|VmSwap|Uid):\s+(\d+)", status, re.M)}
        out[int(name)] = {"ppid": number.get("PPid", 0), "args": [a for a in args if a],
                          "mb": (number.get("VmRSS", 0) + number.get("VmSwap", 0)) // 1024,
                          "uid": number.get("Uid", -1), "session": None}
    return out


def session_mark(pid: int, proc: dict) -> str:
    """The session id a process inherited, or empty."""
    if proc["session"] is None:
        proc["session"] = ""
        try:
            for pair in (PROC / str(pid) / "environ").read_bytes().split(b"\0"):
                if pair.startswith(b"CLAUDE_CODE_SESSION_ID="):
                    proc["session"] = pair.split(b"=", 1)[1].decode("ascii", "replace")
                    break
        except OSError:
            pass
    return proc["session"]


def children(procs: dict) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    for pid, proc in procs.items():
        out.setdefault(proc["ppid"], []).append(pid)
    return out


def tree(pid: int, kids: dict) -> list[int]:
    out, todo = [], [pid]
    while todo:
        out.append(todo.pop())
        todo.extend(kids.get(out[-1], []))
    return out


def ancestors(pid: int, procs: dict):
    seen = set()
    while pid in procs and pid not in seen:
        seen.add(pid)
        pid = procs[pid]["ppid"]
        if pid in procs:
            yield pid


def app_sessions_running(procs: dict) -> dict[str, int]:
    """session id -> pid of the sessions the desktop app runs."""
    kids, out = children(procs), {}
    for pid, proc in procs.items():
        program = proc["args"][0] if proc["args"] else ""
        if "claude-code/" not in program or os.path.basename(program) != "claude":
            continue
        if not any("claude-desktop" in " ".join(procs[a]["args"][:1]) for a in ancestors(pid, procs)):
            continue
        sid = next((mark for child in kids.get(pid, []) if (mark := session_mark(child, procs[child]))), "")
        if sid:
            out[sid] = pid
    return out


# ---------------------------------------------------------------- which sessions are finished

def line_of(title: str) -> str:
    """"Lead B10: panel" and "Lead B11: panel (standby)" are one line."""
    title = re.sub(r"\s*\([^)]*\)\s*$", "", title or "")
    title = re.sub(r"\b([A-Z])\d+\b", r"\1", title)
    return re.sub(r"[,\s]*\d+$", "", title).strip().lower()


def worked(record: dict) -> float:
    return (record.get("lastActivityAt") or 0) / 1000


def waiting_standby(record: dict) -> bool:
    """A successor that only said it is ready: titled as a standby, with no activity past its first minutes."""
    return "standby" in str(record.get("title", "")).lower() \
        and worked(record) <= (record.get("createdAt") or 0) / 1000 + 10 * 60


def replaced(record: dict, records: list[dict], minutes: float) -> bool:
    """A newer session of the line has worked after this one went quiet. A waiting standby has not."""
    mine = (record.get("originCwd"), line_of(record.get("title", "")))
    return any(other is not record and (other.get("originCwd"), line_of(other.get("title", ""))) == mine
               and not waiting_standby(other) and (other.get("createdAt") or 0) > (record.get("createdAt") or 0)
               and worked(other) > worked(record) + minutes * 60 for other in records)


def stood_down(sid: str) -> bool:
    return bool(ledger.Ctx(sid).session.get("sprint", {}).get("stood_down"))


def waits_on_a_call(transcript) -> bool:
    """A tool call of the current turn with no result: a dialog, a permission prompt or a long tool. A call an
    earlier turn lost, for example after a stop, waits on nothing."""
    try:
        lines, _ = rotation.tail_lines(transcript, 512 * 1024)
    except (OSError, TypeError):
        return True
    open_calls = set()
    for row in reversed(list(rotation.entries(lines))):  # oldest first
        kind, message = row.get("type"), row.get("message") or {}
        content = message.get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if kind == "user" and not row.get("isMeta") and not any(b.get("type") == "tool_result" for b in blocks):
            open_calls.clear()  # a new prompt starts a new turn
        for block in blocks:
            if block.get("type") == "tool_use":
                open_calls.add(block.get("id"))
            elif block.get("type") == "tool_result":
                open_calls.discard(block.get("tool_use_id"))
        if kind == "assistant" and message.get("stop_reason") == "end_turn":
            open_calls.clear()
    return bool(open_calls)


def taken_over(sid: str, records: list[dict] | None = None) -> bool:
    """Whether a newer session of this title has gone to work. A standby that only said it is ready has not."""
    records = history.app_sessions() if records is None else records
    record = next((r for r in records if r["cliSessionId"] == sid), None)
    if not record:
        return False
    mine = (record.get("originCwd"), line_of(record.get("title", "")))
    return any((other.get("originCwd"), line_of(other.get("title", ""))) == mine
               and (other.get("createdAt") or 0) > (record.get("createdAt") or 0)
               and worked(other) > (other.get("createdAt") or 0) / 1000 + 10 * 60
               and ledger.Ctx(other["cliSessionId"]).session.get("sprint", {}).get("working")
               for other in records)


def kept_for_a_sprint(record: dict, sid: str) -> bool:
    """During a sprint the newest orchestrator and the newest leads stay up, with their wakes."""
    import sprint
    cfg = sprint.settings(record.get("originCwd"))
    title = str(record.get("title") or "")
    return bool(cfg) and not stood_down(sid) and (sprint.is_lead(title, cfg) or "orchestrator" in title.lower())


def finished(record: dict, records: list[dict], cfg: dict, now: float) -> str:
    """Why the session is finished, or empty."""
    idle = now - worked(record)
    if not worked(record) or idle < cfg["idle_minutes"] * 60:
        return ""
    if replaced(record, records, cfg["idle_minutes"]):
        return "replaced"
    sid = record["cliSessionId"]
    if stood_down(sid):
        return "stood down"
    if idle >= cfg["idle_hours"] * 3600 and not kept_for_a_sprint(record, sid):
        return f"idle {int(idle // 3600)} h"
    return ""


def survey(cfg: dict, own: str = "", now: float | None = None, procs: dict | None = None,
           records: list | None = None) -> list[dict]:
    """One row per running app session, and why the session may stop."""
    now = now or time.time()
    procs = processes() if procs is None else procs
    records = history.app_sessions() if records is None else records
    by_id = {record["cliSessionId"]: record for record in records}
    kids, rows = children(procs), []
    for sid, pid in app_sessions_running(procs).items():
        record = by_id.get(sid)
        if not record:  # archived or unknown: the app looks after the process
            continue
        members = tree(pid, kids)
        why = "" if sid == own else finished(record, records, cfg, now)
        if why and any(COMMAND_MARK in " ".join(procs[p]["args"]) for p in members):
            why = ""
        if why and waits_on_a_call(history.transcript_of(sid)):
            why = ""
        rows.append({"sid": sid, "pid": pid, "title": str(record.get("title") or ""), "why": why,
                     "mb": sum(procs[p]["mb"] for p in members)})
    return rows


def sweep(cwd=None, own: str = "", kill=os.kill, force: bool = False, **kw) -> list[dict]:
    """End the processes of the finished sessions. At most one look per SWEEP_EVERY seconds."""
    cfg = h.table("resources", cwd)
    if not cfg["enabled"]:
        return []
    mark = h.state_dir() / "sweep.json"
    with h.lock("sweep", timeout=0.2):
        if not force and time.time() - (h.read_json(mark, {}) or {}).get("at", 0) < SWEEP_EVERY:
            return []
        h.write_json(mark, {"at": time.time()})
    stopped = []
    for row in survey(cfg, own, **kw):
        if not row["why"]:
            continue
        try:
            kill(row["pid"], signal.SIGTERM)
        except OSError:
            continue
        stopped.append(row)
    if stopped:
        with open(h.state_dir() / "stopped.jsonl", "a", encoding="utf-8") as handle:
            handle.writelines(json.dumps({**row, "at": time.time()}) + "\n" for row in stopped)
    return stopped


# ---------------------------------------------------------------- what a session leaves behind

def named_tmp(transcript) -> list[str]:
    """The /tmp entries that the session's commands name."""
    try:
        lines, _ = rotation.tail_lines(transcript, 4 * 1024 * 1024)
    except (OSError, TypeError):
        return []
    found = []
    for row in rotation.entries(lines):
        content = (row.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == "Bash":
                found += TMP_RE.findall(str((block.get("input") or {}).get("command", "")))
    return sorted(set(found))


def detached(procs: dict) -> list[int]:
    """Processes that no running session owns as a child."""
    owners = set(app_sessions_running(procs).values())
    return [pid for pid in procs
            if pid not in owners and not any(a in owners for a in ancestors(pid, procs))]


def leftovers(sid: str, transcript, created: float = 0.0, procs: dict | None = None) -> list[dict]:
    """Processes the session started that run on their own, and the /tmp entries its commands made."""
    procs = processes() if procs is None else procs
    out = [{"id": f"p{pid}", "mb": procs[pid]["mb"], "what": " ".join(procs[pid]["args"])[:100]}
           for pid in detached(procs)
           if procs[pid]["args"] and procs[pid]["mb"] >= MIN_MB and session_mark(pid, procs[pid]) == sid]
    for name in named_tmp(transcript):
        try:
            found = os.lstat(name)
        except OSError:
            continue
        if SHARED_TMP.match(name) or found.st_uid != os.getuid() or found.st_mtime < created:
            continue
        out.append({"id": name, "mb": 0, "what": "temporary folder or file"})
    return out


def created_at(sid: str) -> float:
    record = next((r for r in history.app_sessions() if r["cliSessionId"] == sid), None)
    return (record.get("createdAt") or 0) / 1000 - 60 if record else time.time() - 24 * 3600


def unanswered(sid: str, transcript, procs: dict | None = None) -> list[dict]:
    kept = ledger.Ctx(sid).session.get("leftovers_kept", {})
    return [item for item in leftovers(sid, transcript, created_at(sid), procs) if item["id"] not in kept]


def show(items: list[dict]) -> str:
    text = "; ".join(f"{i['id']} ({i['mb']} MB) {i['what']}" for i in items[:SHOW])
    return text + (f"; {len(items) - SHOW} more" if len(items) > SHOW else "")


def finishing(ctx: ledger.Ctx, data: dict) -> bool:
    """A session that stood down, or is past the rotation point and hands over."""
    if ctx.session.get("sprint", {}).get("stood_down"):
        return True
    cwd = data.get("cwd")
    tokens, model = rotation.context_usage(data.get("transcript_path"))
    if not tokens:
        return False
    cfg = h.table("rotation", cwd)
    return 100 * tokens / rotation.window_size(ctx, data, cfg, model) >= rotation.levels(cfg)[1]


def stop_reason(ctx: ledger.Ctx, data: dict) -> str:
    """One refusal of a turn end while a finishing session has unanswered leftovers."""
    if data.get("stop_hook_active") or not h.table("resources", data.get("cwd"))["enabled"]:
        return ""
    if not finishing(ctx, data):
        return ""
    items = unanswered(ctx.sid, data.get("transcript_path"))
    if not items:
        return ""
    return (f"harness resources: you are finishing and these are still on the machine: {show(items)}. Remove each "
            f"one, or run `{h.ctl()} leftovers keep <id> --why \"reason\" --session {ctx.sid}`.")


def orphan_note(ctx: ledger.Ctx, data: dict, procs: dict | None = None) -> str:
    """For an orchestrator: what stopped sessions of this project left running. Said once per list."""
    if not h.table("resources", data.get("cwd"))["enabled"] or data.get("stop_hook_active"):
        return ""
    procs = processes() if procs is None else procs
    live = app_sessions_running(procs)
    mine = history.project(data.get("cwd"), data.get("transcript_path"))
    marks = {session_mark(pid, procs[pid]) for pid in detached(procs)} - {"", ctx.sid} - set(live)
    items = []
    for sid in sorted(marks):
        transcript = history.transcript_of(sid)
        if transcript and history.folder_of(transcript) == mine:
            items += unanswered(sid, transcript, procs)
    listed = sorted(item["id"] for item in items)
    if not items or ctx.session.get("orphans_said") == listed:
        return ""
    ctx.session["orphans_said"] = listed
    return (f"harness resources: stopped sessions left these running: {show(items)}. Remove each one, or run "
            f"`{h.ctl()} leftovers keep <id> --why \"reason\" --session {ctx.sid}`.")


# ---------------------------------------------------------------- the memory warning

def total_gb() -> float:
    try:
        found = re.search(r"^MemTotal:\s+(\d+)", (PROC / "meminfo").read_text(), re.M)
    except OSError:
        return 0.0
    return int(found.group(1)) / 1024 / 1024 if found else 0.0


def claude_gb(procs: dict) -> float:
    """The app, the sessions and all they started that is still their child."""
    kids, members = children(procs), set()
    for pid, proc in procs.items():
        if proc["args"] and "claude-desktop" in proc["args"][0]:
            members.update(tree(pid, kids))
    return sum(procs[pid]["mb"] for pid in members) / 1024


def warning(cwd, procs: dict | None = None, total: float | None = None) -> str:
    """A note for a new worker session when Claude's share of the machine is full. Nothing is refused."""
    cfg = h.table("resources", cwd)
    total = total_gb() if total is None else total
    if not cfg["enabled"] or not total:
        return ""
    used, share = claude_gb(processes() if procs is None else procs), total - cfg["system_gb"]
    if used <= share:
        return ""
    return (f"[harness resources: Claude holds {used:.1f} GB of its {share:.1f} GB share. Finish or stand down "
            "sessions that have no work before you start more.]")
