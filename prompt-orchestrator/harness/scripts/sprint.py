"""Sprint mode: a deadline written in the project's `.harness.toml` that the hooks enforce.

    [sprint]
    until = "2026-12-29 23:59"          # local time; the sprint ends here
    wake_minutes = 10                   # idle minutes before a working session is woken
    titles = "orchestrator [0-9]+|Team lead"   # optional: the session titles that must not idle
    questions = "ignore/sprint-questions.md"

While the deadline is ahead, the hooks of a session in the project do the following.
- Give the time and the time left with each message, and every `wake_minutes` during tool work.
- Refuse a question dialog, unless the last message holds "ask me". Questions go to the list file.
- Refuse the end of a turn once while the task list has open steps.
- Wake an idle working session after `wake_minutes` (`sprint.py wake`, a Stop hook with asyncRewake).
A session that handed over, or has nothing left, runs `harnessctl.py sprint stand-down`.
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
DEFAULT_WAKE, DEFAULT_EMPTY, DEFAULT_QUESTIONS = 10, 6, "ignore/sprint-questions.md"
ASK_ME_RE = re.compile(r"\bask me\b", re.I)
# A reply row can reach the transcript a little after the Stop hooks start.
SETTLE_SECONDS = 20
NEAR_HOURS = 2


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
    """The steps the session has not marked done. The closing summary ticks the list for the app only."""
    plan = ctx.scope.get("focus", {}).get("plan", [])
    left = [i for i in plan if i["status"] != "completed" or i.get("ticked")]
    left.sort(key=lambda i: (i.get("ticked") or i["status"]) != "in_progress")
    return [i["title"] for i in left if i.get("title")]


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
    if now - state.get("clock_at", 0) < cfg["wake_minutes"] * 60:
        return "", ""
    state["clock_at"] = now
    return "", f"[harness sprint: {clock(cfg, now)}.]"


def on_prompt(sid: str, data: dict, prompt: str) -> str:
    """The sprint order with the user's messages. A message from a session or a task changes nothing the
    user set, and gets the time only."""
    cfg = settings(data.get("cwd"))
    if not cfg or not sid:
        return ""
    import ask
    import rotation
    typed, now = rotation.typed(prompt), time.time()
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        state = ctx.session.setdefault("sprint", {})
        state["token"] = 0
        if typed:
            words = h.own_words(prompt).strip()
            state.update(may_ask=bool(ASK_ME_RE.search(words)), paused=ask.stopped(words))
        full = typed or not state.get("told")
        due = full or now - state.get("clock_at", 0) >= cfg["wake_minutes"] * 60
        speak = due and not state.get("paused")
        if speak:
            state.update(clock_at=now, told=True)
        ctx.save()
    if not speak:
        return ""
    if not full:
        return f"[harness sprint: {clock(cfg, now)}.]"
    return (f"[harness sprint: {clock(cfg, now)}. End no turn while work you can do is left. {question_rule(cfg)}]")


def waiting_work(data: dict) -> tuple[list[str], list[str]]:
    """(silent team leads, deadlines that are overdue or near) for the line this session belongs to."""
    import book
    import history
    now = time.time()
    rows = history.load(history.record_path(data.get("cwd"), data.get("transcript_path")))
    near = [f"{'OVERDUE ' if i['due'] < now else ''}{book.stamp(i['due'])} {focus.clip(i['text'], 60)}"
            for i in book.schedule(book.alive(book.folder(data))) if i["due"] - now < NEAR_HOURS * 3600]
    return book.silent(data, rows, now), near


def stop_reason(ctx: ledger.Ctx, data: dict) -> str:
    """The one refusal of a turn end while work waits: an open step, a silent team lead or a near deadline."""
    cfg = settings(data.get("cwd"))
    if not cfg or data.get("stop_hook_active") or not enrolled(ctx, data, cfg):
        return ""
    steps = open_steps(ctx)
    quiet, near = waiting_work(data)
    if not (steps or quiet or near):
        return ""
    found = []
    if steps:
        found.append("Steps not marked done: " + "; ".join(focus.clip(s, 100) for s in steps[:5]) + ".")
    if quiet:
        found.append(f"Silent team leads: {'; '.join(quiet)}.")
    if near:
        found.append(f"Deadlines: {'; '.join(near[:3])}.")
    return (f"harness sprint: {clock(cfg)}. {' '.join(found)} Mark each finished step done. Then do the next step "
            "that waits on nothing and give silent or idle team leads work. If nothing is left, say so in one line "
            "and end the turn.")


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
    sid, cwd = data.get("session_id"), data.get("cwd")
    cfg = settings(cwd)
    if not sid or not cfg or data.get("agent_id"):
        return ""
    token, start = time.time_ns(), time.time()
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        if not enrolled(ctx, data, cfg):
            return ""
        ctx.session["sprint"]["token"] = token
        ctx.save()
    sleep(cfg["wake_minutes"] * 60)
    cfg = settings(cwd)
    if not cfg or busy_since(data.get("transcript_path"), start):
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
        steps = "; ".join(focus.clip(s, 100) for s in open_steps(ctx)[:5]) or "none on the task list"
    return (f"harness sprint wake, the user's standing order in {cfg['root'] / '.harness.toml'}: idle for "
            f"{cfg['wake_minutes']:g} minutes. {clock(cfg)}. Open steps: {steps}. "
            "Check the state of the work and the team now, then do the next item that waits on nothing and give "
            "idle team leads work. If you handed over, are a spare, or nothing is left for you, run "
            f"`{h.ctl()} sprint stand-down --session {sid}` and end the turn. {question_rule(cfg)}")


def main() -> int:
    if sys.argv[1:2] != ["wake"]:
        print("usage: sprint.py wake  (a Stop hook; the hook input arrives on stdin)", file=sys.stderr)
        return 0
    message = wake(h.read_stdin_json())
    if not message:
        return 0
    print(message, file=sys.stderr)
    return 2  # asyncRewake: exit 2 wakes the idle session with the text on stderr


if __name__ == "__main__":
    h.hook_safe(main)
