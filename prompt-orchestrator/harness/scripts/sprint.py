"""Sprint mode: a deadline written in the project's `.harness.toml` that the hooks enforce.

    [sprint]
    until = "2026-12-29 23:59"          # local time; the sprint ends here
    wake_minutes = 10                   # idle minutes before a working session is woken
    titles = "orchestrator [0-9]+|Team lead"   # optional: the session titles that must not idle
    leads = "team lead"                 # optional: the titles of the sessions that do the work
    questions = "ignore/sprint-questions.md"

While the deadline is ahead, the hooks of a session in the project do the following.
- Give the sprint order once, and the time left at each full hour and 30 and 10 minutes before the end.
- Refuse a question dialog, unless the last message holds "ask me". Questions go to the list file.
- Refuse the orchestrator's turn end once while the user's work is open and a team lead sits idle, or no team
  lead exists. The hook reads the state of each lead from the lead's transcript, not from the model's claim.
- Wake an idle working session after `wake_minutes` (`sprint.py wake`, a Stop hook with asyncRewake).
A session that handed over, or has nothing left, runs `harnessctl.py sprint stand-down`. The orchestrator
releases a team lead with `sprint stand-down --session <id>`.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sys
import time

import focus
import harness_lib as h
import ledger

DIALOG = "AskUserQuestion"
DETACH = "mcp__ccd_session_mgmt__detach_session"
DEFAULT_WAKE, DEFAULT_EMPTY, DEFAULT_QUESTIONS = 10, 6, "ignore/sprint-questions.md"
ASK_ME_RE = re.compile(r"\bask me\b", re.I)
# A reply row can reach the transcript a little after the Stop hooks start.
SETTLE_SECONDS = 20
NEAR_HOURS = 2
DEFAULT_LEADS = "team lead"
IDLE_SECONDS = 10 * 60
# A background command with no finish note counts as running for this long, so a lost note cannot hide a lead.
BACKGROUND_SECONDS = 6 * 3600
DONE_RE = re.compile(r"<tool-use-id>([A-Za-z0-9_-]+)</tool-use-id>")
SOURCE_RULE = ("Work only on what traces to the user's words, a decision or an acceptance row. A team idea is a "
               "proposal for the user, not a task. A team lead with no traced work stands down.")


# ---------------------------------------------------------------- the project file

def deadline(value) -> float | None:
    """The end of the sprint as a timestamp. A date without a time means the end of that day."""
    if isinstance(value, dt.datetime):
        return value.timestamp()
    if isinstance(value, dt.date):
        value = value.isoformat()
    text = str(value or "").strip()
    try:
        found = dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if len(text) <= 10:
        found = found.replace(hour=23, minute=59)
    return found.timestamp()


def settings(cwd, now: float | None = None) -> dict | None:
    """The sprint that runs for this folder, or None."""
    repo, root = h.find_repo_config(cwd)
    table = repo.get("sprint")
    if not isinstance(table, dict) or h.gates_off():
        return None
    until = deadline(table.get("until"))
    if until is None:
        print(f"{h.MARKER}: [sprint] until is not a date like 2026-12-29 23:59", file=sys.stderr)
        return None
    if (now or time.time()) >= until:
        return None

    def number(key, default, low, high):
        value = table.get(key, default)
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        return min(high, max(low, value)) if ok else default

    return {"until": until, "root": root,
            "wake_minutes": number("wake_minutes", DEFAULT_WAKE, 2, 55),
            "max_empty_wakes": int(number("max_empty_wakes", DEFAULT_EMPTY, 1, 100)),
            "titles": str(table.get("titles") or ""),
            "leads": str(table.get("leads") or DEFAULT_LEADS),
            "questions": str(root / str(table.get("questions") or DEFAULT_QUESTIONS))}


def switch(folder, until: str = "", titles: str = ""):
    """Write the `[sprint]` table of the folder's project file, or take it out. Returns the file."""
    path = folder / ".harness.toml"
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    kept = re.sub(r"(?ms)^\[sprint\]\n.*?(?=^\[|\Z)", "", old).rstrip("\n")
    if until:
        table = {"until": until, **({"titles": titles} if titles else {})}
        body = "\n".join(f"{k} = {h.toml_value(v)}" for k, v in table.items())
        kept = f"{kept}\n\n[sprint]\n{body}".lstrip("\n")
    path.write_text(kept + "\n" if kept else "", encoding="utf-8")
    return path


def clock(cfg: dict, now: float | None = None) -> str:
    now = now or time.time()
    stamp = lambda t: dt.datetime.fromtimestamp(t).strftime("%d/%m %H:%M")  # noqa: E731
    minutes = int(max(0, cfg["until"] - now) // 60)
    return f"now {stamp(now)}, deadline {stamp(cfg['until'])}, {minutes // 60} h {minutes % 60} min left"


def clock_mark(cfg: dict, now: float) -> str:
    """What counts as a change of the time left: a full hour, then 30 and 10 minutes before the end."""
    minutes = (cfg["until"] - now) / 60
    left = int(minutes // 60) if minutes >= 60 else 0.5 if minutes > 30 else 0.3 if minutes > 10 else 0.1
    return f"{cfg['until']} {left}"


def question_rule(cfg: dict) -> str:
    return (f"Open no question dialog. Append each question for the user as one line to {cfg['questions']} and go "
            "on with other work. A team lead also sends the question to the manager with SendMessage. The manager "
            "shows the open lines in the next-step box.")


# ---------------------------------------------------------------- which sessions must not idle

def title_of(transcript) -> str:
    title = ""
    try:
        with open(transcript, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if '"custom-title"' not in line and '"agent-name"' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("type") in ("custom-title", "agent-name"):
                    title = str(row.get("customTitle") or row.get("agentName") or title)
    except (OSError, TypeError):
        pass
    return title


def open_steps(ctx: ledger.Ctx) -> list[str]:
    work = focus.open_work(ctx.scope)
    if not work:
        return []
    return [step for step in [work["current"], *work["left"]] if step]


def enrolled(ctx: ledger.Ctx, data: dict, cfg: dict) -> bool:
    """A session that has used a tool in this sprint, matches the titles and has not stood down."""
    state = ctx.session.get("sprint", {})
    if not state.get("working") or state.get("stood_down") or state.get("paused"):
        return False
    if cfg["titles"]:
        try:
            return bool(re.search(cfg["titles"], title_of(data.get("transcript_path")), re.I))
        except re.error:
            print(f"{h.MARKER}: [sprint] titles is not a regular expression", file=sys.stderr)
    return bool(ctx.scope.get("focus", {}).get("plan"))


# ---------------------------------------------------------------- the team leads

def is_lead(title: str, cfg: dict) -> bool:
    try:
        return bool(re.search(cfg["leads"], title, re.I))
    except re.error:
        print(f"{h.MARKER}: [sprint] leads is not a regular expression", file=sys.stderr)
        return bool(re.search(DEFAULT_LEADS, title, re.I))


def idle_minutes(transcript, now: float) -> int | None:
    """Minutes a session has sat idle, or None while the session works. A session works while its turn is open
    and recent, or while a background command has sent no finish note."""
    import history
    import rotation
    try:
        lines, _ = rotation.tail_lines(transcript, 1024 * 1024)
    except (OSError, TypeError):
        return None
    last, closed, running = 0.0, True, {}
    for row in reversed(list(rotation.entries(lines))):  # oldest first
        kind = row.get("type")
        if kind in ("user", "attachment"):
            for done in DONE_RE.findall(json.dumps(row)):
                running.pop(done, None)
        if kind not in ("user", "assistant") or row.get("isSidechain"):
            continue
        at = history.stamp(row.get("timestamp"))
        if not at:
            continue
        message = row.get("message") or {}
        last, closed = at, kind == "assistant" and message.get("stop_reason") in ("end_turn", "stop_sequence")
        content = message.get("content")
        for block in content if kind == "assistant" and isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                given = block.get("input") or {}
                if given.get("run_in_background") is True or block.get("name") == "Monitor":
                    running[block.get("id")] = at
    if not last or any(now - at < BACKGROUND_SECONDS for at in running.values()):
        return None
    if now - last < IDLE_SECONDS:
        return None
    return int((now - last) // 60)


def team(data: dict, cfg: dict, now: float | None = None) -> list[dict]:
    """The team leads of this project: the newest of each title line, not archived and not released. A lead
    "D5" replaces a lead "D4" of the same name."""
    import history
    import resources
    now = now or time.time()
    mine = history.project(data.get("cwd"), data.get("transcript_path"))
    newest: dict[str, dict] = {}
    for found in history.app_sessions():
        sid, title = found["cliSessionId"], str(found.get("title") or "")
        if sid == data.get("session_id") or not is_lead(title, cfg) or resources.waiting_standby(found):
            continue
        transcript = history.transcript_of(sid)
        if not transcript or history.folder_of(transcript) != mine:
            continue
        line = re.sub(r"\b([A-Z])\d+\b", r"\1", title)
        made = (found.get("createdAt") or 0, found.get("lastActivityAt") or 0)
        if line not in newest or made > newest[line]["made"]:
            newest[line] = {"sid": sid, "title": title, "transcript": transcript, "made": made}
    return [{**lead, "idle": idle_minutes(lead["transcript"], now)} for lead in newest.values()
            if not ledger.Ctx(lead["sid"]).session.get("sprint", {}).get("stood_down")]


def linked(sid: str) -> list[dict]:
    """The sessions this one started and has not detached. The app wakes the starter when one ends a turn."""
    import history
    records = history.app_sessions()
    own = next((r.get("sessionId") for r in records if r["cliSessionId"] == sid), None)
    gone = ledger.Ctx(sid).session.get("detached", [])
    return [r for r in records if own and (r.get("spawnedFrom") or {}).get("sessionId") == own
            and r.get("sessionId") not in gone]


def detach_order(sid: str, transcript) -> str:
    """What an orchestrator that hands over still has to detach, or nothing."""
    left = linked(sid) if is_orchestrator(sid, transcript) else []
    if not left:
        return ""
    named = "; ".join(f"{focus.clip(str(r.get('title') or ''), 60)} ({r['sessionId']})" for r in left)
    return (f"these sessions still wake this chat at each turn end: {named}. Send each working lead the "
            f"successor's id, then call {DETACH} on each session in the list.")


def team_note(data: dict, cfg: dict) -> str | None:
    """What the orchestrator must do about the team, or None when each lead is at work."""
    leads = team(data, cfg)
    if not leads:
        return "No team lead is running. Start one for the next item, or do the item now."
    idle = [lead for lead in leads if lead["idle"] is not None]
    if not idle:
        return None
    named = "; ".join(f"{focus.clip(lead['title'], 60)}, idle {lead['idle']} min, session {lead['sid']}"
                      for lead in sorted(idle, key=lambda x: -x["idle"])[:6])
    return (f"Idle team leads: {named}. Give each a task that traces to the user's words, or release the lead with "
            f"`{h.ctl()} sprint stand-down --session <session>`.")


# ---------------------------------------------------------------- what the other hooks call

def on_tool(ctx: ledger.Ctx, data: dict, tool: str) -> tuple[str, str]:
    """(refusal, note) for one tool call of a main session."""
    cfg = settings(data.get("cwd"))
    if not cfg:
        return "", ""
    state = ctx.session.setdefault("sprint", {})
    state.update(working=True, empty=0)
    if tool == DIALOG and not state.get("may_ask"):
        return f"harness sprint: no question dialog. {question_rule(cfg)}", ""
    now = time.time()
    if not ledger.news(ctx.session, "sprint clock", clock_mark(cfg, now)):
        return "", ""
    return "", f"[harness sprint: {clock(cfg, now)}.]"


def is_orchestrator(sid: str, transcript) -> bool:
    import history
    import rotation
    return bool(rotation.ORCHESTRATOR_RE.search(history.title_of(transcript, sid)))


def end_stand_down(sid: str, transcript, typed: bool) -> None:
    """New work ends a stand-down. For an orchestrator only the user's own message does, because late reports of
    the leads still reach an orchestrator that handed over."""
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        state = ctx.session.get("sprint", {})
        if state.get("stood_down") and (typed or not is_orchestrator(sid, transcript)):
            del state["stood_down"]
            ctx.save()


def on_prompt(sid: str, data: dict, prompt: str) -> str:
    """The sprint order once, and again after a new deadline or a compaction. The time comes at the clock marks.
    A message from a session or a task changes nothing the user set."""
    import rotation
    if sid and (rotation.typed(prompt) or "<cross-session-message" in prompt):
        end_stand_down(sid, data.get("transcript_path"), rotation.typed(prompt))
    cfg = settings(data.get("cwd"))
    if not cfg or not sid:
        return ""
    import ask
    typed, now = rotation.typed(prompt), time.time()
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        state = ctx.session.setdefault("sprint", {})
        state["token"] = 0
        if typed:
            words = h.own_words(prompt).strip()
            state.update(may_ask=bool(ASK_ME_RE.search(words)), paused=ask.stopped(words))
        speak = full = False
        if not state.get("paused"):
            full = ledger.news(ctx.session, "sprint order", str(cfg["until"]))
            speak = ledger.news(ctx.session, "sprint clock", clock_mark(cfg, now)) or full
        ctx.save()
    if not speak:
        return ""
    if not full:
        return f"[harness sprint: {clock(cfg, now)}.]"
    return f"[harness sprint: {clock(cfg, now)}. {SOURCE_RULE} {question_rule(cfg)}]"


def user_work(ctx: ledger.Ctx, data: dict) -> list[str]:
    """What the user asked for and is still waiting: open demands, and deadlines that are overdue or near.
    Steps and ideas a session wrote itself do not count, so inventing a task never keeps a sprint going."""
    import book
    import history
    import orders
    mine = bool(ctx.scope.get("focus", {}).get("started"))
    if not mine:
        rows = history.load(history.record_path(data.get("cwd"), data.get("transcript_path")))
        line = history.line_of(title_of(data.get("transcript_path")))
        mine = line in history.managers(rows)
    if not mine:  # a team lead: the orchestrator holds the user's work
        return []
    now = time.time()
    demands = [f"O-{o['id']} {focus.clip(o['text'], 80)}"
               for o in orders.read(data.get("cwd"), data.get("transcript_path"))["orders"] if o["status"] == "open"]
    near = [f"{'OVERDUE ' if i['due'] < now else 'due '}{book.stamp(i['due'])} {focus.clip(i['text'], 60)}"
            for i in book.schedule(book.alive(book.folder(data))) if i["due"] - now < NEAR_HOURS * 3600]
    return near + demands


def stop_reason(ctx: ledger.Ctx, data: dict) -> str:
    """The one refusal of an orchestrator's turn end while the user's work is open and the team sits idle."""
    cfg = settings(data.get("cwd"))
    if not cfg or data.get("stop_hook_active") or not enrolled(ctx, data, cfg):
        return ""
    waiting = user_work(ctx, data)
    if not waiting or is_lead(title_of(data.get("transcript_path")), cfg):
        return ""
    state = team_note(data, cfg)
    if state is None:
        return ""
    return (f"harness sprint: {clock(cfg)}. The user's open work: {'; '.join(waiting[:5])}. {state} {SOURCE_RULE} "
            f"A standing rule in the list is no task: run `{h.ctl()} order rule N`.")


# ---------------------------------------------------------------- the wake hook

def busy_since(transcript, start: float) -> bool:
    """Whether the session wrote a user or assistant row after `start`."""
    import rotation
    try:
        lines, _ = rotation.tail_lines(transcript, 256 * 1024)
    except (OSError, TypeError):
        return False
    for row in rotation.entries(lines):
        if row.get("type") not in ("user", "assistant"):
            continue
        try:
            at = dt.datetime.fromisoformat(str(row.get("timestamp")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        return at > start + SETTLE_SECONDS
    return False


def dormant(ctx: ledger.Ctx, cwd) -> bool:
    profile, _ = h.resolve_profile("claude", cwd, ctx.session)
    return h.compute_mode(h.read_quota("claude"), profile["modes"])["mode"] == "Dormant"


def wake(data: dict, sleep=time.sleep) -> str:
    """Wait out the idle time. Returns the wake message, or nothing when the session needs no wake."""
    armed = arm(data)
    if not armed:
        return ""
    sleep(armed["seconds"])
    return decide(data, armed)


def arm(data: dict) -> dict:
    """The mark of one wait, or nothing when the session needs no wake. A newer wait replaces the mark."""
    import resources
    sid, cfg = data.get("session_id"), settings(data.get("cwd"))
    if not sid or not cfg or data.get("agent_id") or resources.taken_over(sid):
        return {}
    armed = {"token": time.time_ns(), "start": time.time(), "seconds": cfg["wake_minutes"] * 60}
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        if not enrolled(ctx, data, cfg):
            return {}
        ctx.session["sprint"]["token"] = armed["token"]
        ctx.save()
    return armed


def decide(data: dict, armed: dict) -> str:
    """The wake message after the wait, or nothing."""
    import resources
    sid, cwd, token = data.get("session_id"), data.get("cwd"), armed["token"]
    cfg = settings(cwd)
    if not cfg or busy_since(data.get("transcript_path"), armed["start"]) or resources.taken_over(sid):
        return ""
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        state = ctx.session.get("sprint", {})
        if state.get("token") != token or not enrolled(ctx, data, cfg) or dormant(ctx, cwd):
            return ""
        if state.get("empty", 0) >= cfg["max_empty_wakes"]:
            return ""
        state["empty"] = state.get("empty", 0) + 1
        ctx.save()
        found = user_work(ctx, data)
    waiting = "; ".join(found[:5]) or "none recorded for this session"
    state = team_note(data, cfg) if found and not is_lead(title_of(data.get("transcript_path")), cfg) else None
    return (f"harness sprint wake, the user's standing order in {cfg['root'] / '.harness.toml'}: idle for "
            f"{cfg['wake_minutes']:g} minutes. {clock(cfg)}. The user's open work: {waiting}. "
            f"{state + ' ' if state else ''}"
            f"Check the state of the work, then do the next item that waits on nothing. {SOURCE_RULE} If you handed "
            "over, are a spare, or no work of the user is left for you, run "
            f"`{h.ctl()} sprint stand-down --session {sid}` and end the turn. {question_rule(cfg)}")


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ("wake", "arm", "decide"):
        print("usage: sprint.py wake  (a Stop hook; the hook input arrives on stdin)", file=sys.stderr)
        return 0
    return ledger.light_wait(sys.argv[1], __file__, "sprint", arm, decide)


if __name__ == "__main__":
    h.hook_safe(main)
