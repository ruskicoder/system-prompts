"""Orchestrator ledger: what the user typed and answered, what the orchestrator replied and what was done.

The hooks copy the rows from the transcripts into one file per project, word for word. No model writes or
shortens a row. A session of an orchestrator line loads the ledger at its start, open demands first, and
then the rows other sessions added. A line is the sessions whose titles match without the number.

    history.py keep            Stop hook: copy the new rows of this session
    history.py give <part>     SessionStart and UserPromptSubmit hook: part 1 to PARTS of the ledger
"""
from __future__ import annotations

import datetime as dt
import glob
import hashlib
import json
import os
import re
import sys
import time

import harness_lib as h
import rotation

PARTS, PART_CHARS = 13, 9000  # Claude Code caps one hook's context at 10,000 characters
LIMIT = 100_000  # characters of one delivery, about 25k tokens
SIDE = LIMIT // 10  # one-line older turns get one SIDE, actions and reports another
LINE = 160
NARRATION = 240  # shorter text before a working call announces the call and is no reply
YOUNG = 3  # a session with this few replies and no delivery yet gets the whole ledger
BACKFILL_DAYS = 4
TAIL = 16 * 1024 * 1024  # the end of the ledger file that is read back
PASTE = re.compile(r"(<pasted_content[^>]*>)(.{200}).*?(</pasted_content[^>]*>)", re.S)
KEEP = {"you": None, "answer": None, "reply": None, "told": 500, "report": 220, "act": 200}  # None: whole
LABEL = {"you": "USER typed to", "answer": "USER answered", "reply": "reply of", "told": "recap of",
         "report": "report to", "act": "called by"}
SPOKEN = ("you", "answer", "reply")  # whole; a recap takes one line, like a call
SHOWN = ("__wrap_up", "AskUserQuestion")  # calls the text before them speaks to the user
SECRET = re.compile(r"(?:sk|ghp|gho|github_pat|xox[abp])[-_][A-Za-z0-9_-]{16,}|AKIA[A-Z0-9]{16}"
                    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)
NOISE = re.compile(r"<system-reminder[^>]*>.*?</system-reminder[^>]*>", re.S)
GIT_ACT = re.compile(r"\bgit (?:-C \S+ )?(?:commit|push|merge|tag)\b|\bgh pr (?:create|merge|close)\b")
TITLE_MARKS = (b'"custom-title"', b'"agent-name"')
HEAD = ("[harness ledger: written by the hooks from the transcripts of this project. Read the ledger before you ask "
        "the user for anything or call an item open. The USER rows are the user's words; what the user said is done, "
        "refused or decided stays so. Reply and recap rows are earlier claims: check a claim before you rely on the "
        "claim. Called rows show a call was made, not that the call worked. Full text of row N: "
        "`{ctl} ledger show N`. File: {path}]")


# ---------------------------------------------------------------- where

def transcript_of(sid: str) -> str:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    found = glob.glob(os.path.join(base, "projects", "*", f"{glob.escape(sid)}.jsonl")) if sid else []
    return found[0] if found else ""


def folder_of(transcript) -> str:
    """The project of a transcript. The app files a transcript under the folder the session started in."""
    folder = os.path.basename(os.path.dirname(os.path.abspath(str(transcript))))
    return re.sub(r"--claude-worktrees-.*$", "", folder)


def shell_project(cwd) -> str:
    root = h.find_repo_config(cwd)[1] or h.git_root(cwd or ".") or cwd or "."
    return re.sub(r"[/\\]\.claude[/\\]worktrees[/\\].*$", "", os.path.abspath(str(root)))


def project(cwd, transcript=None) -> str:
    """A `cd` does not move a transcript, so the shell folder is the last resort."""
    transcript = transcript or transcript_of(os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    return folder_of(transcript) if transcript else shell_project(cwd)


def stem_path(root: str) -> str:
    digest = hashlib.sha1(root.encode("utf-8", "replace")).hexdigest()[:10]
    return str(h.state_dir() / "history" / f"{h.safe_name(os.path.basename(root)[-60:])}-{digest}")


def beside(cwd, transcript, suffix: str):
    return h.Path(stem_path(project(cwd, transcript)) + suffix)


def record_path(cwd, transcript=None):
    return beside(cwd, transcript, ".ledger.jsonl")


def load(path) -> list[dict]:
    try:
        lines, _ = rotation.tail_lines(path, TAIL)
    except OSError:
        return []
    return list(reversed(list(rotation.entries(lines))))


def stamp(value) -> float:
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


# ---------------------------------------------------------------- titles and lines

def app_dirs() -> list[str]:
    home = os.path.expanduser("~")
    return [os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "Claude"),
            os.path.join(home, "Library", "Application Support", "Claude"),
            os.path.join(os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming"), "Claude")]


def title_of(transcript, sid: str) -> str:
    """The session's title: from the transcript, else from the app's session file, which exists earlier."""
    title = ""
    try:
        with open(transcript, "rb") as handle:
            for raw in handle:
                if any(mark in raw for mark in TITLE_MARKS):
                    try:
                        entry = json.loads(raw)
                    except ValueError:
                        continue
                    if entry.get("type") in ("custom-title", "agent-name"):
                        title = str(entry.get("customTitle") or entry.get("agentName") or title)
    except (OSError, TypeError):
        pass
    if title or not sid:
        return title
    for base in app_dirs():
        for name in glob.glob(os.path.join(base, "claude-code-sessions", "**", "local_*.json"), recursive=True):
            try:
                with open(name, "rb") as handle:
                    blob = handle.read()
                if sid.encode() in blob:
                    found = json.loads(blob)
                    if found.get("cliSessionId") == sid:
                        return str(found.get("title") or "")
            except (OSError, ValueError):
                continue
    return ""


def line_of(title: str) -> str:
    """"Orchestrator 31" and "Lead (rotated 2026-12-28)" belong to the lines "Orchestrator" and "Lead"."""
    title = re.sub(r"\s*\((?:rotated|rotation)[^)]*\)", "", title or "")
    return re.sub(r"\s+\d+$", "", title).strip()


def managers(rows: list[dict]) -> set[str]:
    return {line_of(r.get("title", "")) for r in rows
            if r.get("kind") == "act" and r["text"].startswith("start session")} - {""}


# ---------------------------------------------------------------- rows out of a transcript

def plain(content) -> str:
    if isinstance(content, list):
        content = " ".join(str(b.get("text") or "") for b in content
                           if isinstance(b, dict) and b.get("type") == "text")
    return str(content or "")


def act(name: str, given: dict) -> str:
    """One line for a call that changes something, or nothing."""
    if name in ("Edit", "Write", "NotebookEdit"):
        return f"edit {given.get('file_path') or given.get('notebook_path') or ''}"
    if name == "Bash" and GIT_ACT.search(str(given.get("command", ""))):
        return f"ran {given.get('command')}"
    if name.endswith("__start_session") and given.get("title"):
        return f"start session {given.get('title')}"
    if name == "SendMessage" or name.endswith("__send_message"):
        return f"message to {given.get('to') or given.get('session_id') or ''}"
    return ""


def found(entry: dict, state: dict):
    """The ledger rows of one transcript row, as (kind, text). `state["human"]` says whether the user
    started the turn: the orchestrator's text is a reply to the user only then."""
    if entry.get("isSidechain"):
        return
    kind = entry.get("type")
    message = entry.get("message") or {}
    attached = entry.get("attachment") or {}
    if kind == "attachment" and attached.get("type") == "queued_command":
        # typed or sent while the session was working
        origin = attached.get("origin") or {}
        if origin.get("kind") == "human":
            state["human"] = True
        yield from spoken(origin, plain(attached.get("prompt")))
    elif kind == "user":
        result = entry.get("toolUseResult")
        content = message.get("content")
        if isinstance(result, dict) and isinstance(result.get("answers"), dict):
            state["human"] = True  # the text after a dialog speaks to the user
            for question, answer in result["answers"].items():
                if not str(answer).startswith("[User did not answer"):
                    yield "answer", f"{question} -> {answer}"
            return
        if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return
        origin = entry.get("origin") or {}
        meta = bool(entry.get("isMeta"))
        if origin.get("kind") == "human" and not meta:
            state["human"] = True
        elif origin.get("kind") or entry.get("promptSource") == "system":
            state["human"] = False  # a session message, a task note or a timer
        yield from spoken(origin, plain(content), meta)
    elif kind == "assistant":
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and state.get("human"):
                yield "reply", block.get("text", "")
            elif block.get("type") == "tool_use":
                name, given = str(block.get("name", "")), block.get("input") or {}
                if name.endswith("__wrap_up"):
                    if not state.get("human"):
                        asked = f" Asked the user: {given['ask']}" if given.get("ask") else ""
                        yield "told", f"{given.get('recap', '')}{asked}"
                elif act(name, given):
                    yield "act", act(name, given)


def spoken(origin: dict, text: str, meta: bool = False):
    who = origin.get("kind")
    if who == "human" and not meta:
        yield "you", text
    elif who == "peer" and origin.get("body"):
        yield "report", f"from {origin.get('name') or 'a session'}: {origin['body']}"


def row(kind: str, text, at: float, sid: str, title: str) -> dict | None:
    text = PASTE.sub(r"\1\2 [shortened] \3", SECRET.sub("[removed]", NOISE.sub(" ", str(text or ""))))
    text = " ".join(text.split())
    if not text or text.startswith("[Request interrupted"):
        return None
    return {"at": at, "kind": kind, "sid": sid, "title": title, "text": text[:KEEP[kind]]}


def wanted(raw: bytes) -> bool:
    """Cheap test before the JSON parse: tool results make up most of a transcript."""
    if b'"tool_result"' in raw:
        return b'"answers"' in raw
    return b'"role":"assistant"' in raw or b'"role": "assistant"' in raw or b'"type":"assistant"' in raw \
        or b'"type": "assistant"' in raw or b'"user"' in raw or b'"queued_command"' in raw


def read_from(transcript, offset: int, sid: str, state: dict) -> tuple[list[dict], int]:
    """The ledger rows after `offset` bytes of one transcript, and the new offset (whole lines only)."""
    rows: list[dict] = []
    narrated: list[int] = []  # where the replies since the last other row begin
    try:
        with open(transcript, "rb") as handle:
            if offset > os.fstat(handle.fileno()).st_size:
                offset = 0
            handle.seek(offset)
            for raw in handle:
                if not raw.endswith(b"\n"):
                    break
                start, offset = offset, offset + len(raw)
                if b'"tool_use"' in raw and narrated and not any(mark.encode() in raw for mark in SHOWN):
                    del rows[narrated[0]:]  # text before a working call, not an answer
                    narrated.clear()
                if not wanted(raw):
                    continue
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                at = stamp(entry.get("timestamp") or (entry.get("attachment") or {}).get("timestamp"))
                for kind, text in found(entry, state):
                    made = row(kind, text, at, sid, "")
                    if made:
                        made["src"] = [str(transcript), start]
                        if kind == "reply" and len(made["text"]) < NARRATION:
                            narrated.append(len(rows))
                        else:
                            narrated.clear()
                        rows.append(made)
    except (OSError, TypeError):
        return [], offset
    return rows, offset


# ---------------------------------------------------------------- keeping

def add(path, rows: list[dict]) -> None:
    """Append the rows the ledger does not hold, numbered. A resumed or forked transcript repeats old rows."""
    seen: dict[tuple, list] = {}
    number = 0
    for old in load(path):
        seen.setdefault((old.get("kind"), old.get("text")), []).append(old.get("at", 0))
        number = max(number, old.get("n", 0))
    fresh = []
    for new in sorted(rows, key=lambda r: r["at"]):
        times = seen.setdefault((new["kind"], new["text"]), [])
        if any(abs(new["at"] - at) < 120 for at in times):
            continue
        times.append(new["at"])
        number += 1
        fresh.append(dict(new, n=number))
    if not fresh:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a", encoding="utf-8") as handle:
        handle.writelines(json.dumps(r) + "\n" for r in fresh)


def earlier_records(cwd, transcript, held: list[dict]) -> list[dict]:
    """Rows of the records the harness wrote before the ledger: this project's sessions only."""
    have = {(r["kind"], r["sid"], round(r["at"])) for r in held}
    mine = project(cwd, transcript)
    own = {os.path.basename(stem_path(mine)), os.path.basename(stem_path(shell_project(cwd)))}
    homes: dict[str, str] = {}
    out = []
    for name in sorted(glob.glob(str(h.state_dir() / "history" / "*.jsonl"))):
        if name.endswith(".ledger.jsonl"):
            continue
        for old in load(h.Path(name)):
            sid, kind = str(old.get("sid", "")), old.get("kind")
            if kind not in KEEP or not old.get("text"):
                continue
            if sid not in homes:
                where = transcript_of(sid)
                homes[sid] = folder_of(where) if where else ""
            # A deleted transcript has no folder: then the file the row sits in decides.
            belongs = homes[sid] == mine if homes[sid] else os.path.basename(name)[:-6] in own
            key = (kind, sid, round(old.get("at", 0)))
            if belongs and key not in have:
                have.add(key)
                out.append({k: old.get(k, "") for k in ("at", "kind", "sid", "title", "text")})
    return out


def keep(data: dict, now: float | None = None):
    """Copy what is new into the ledger. The first run of a project reads its recent transcripts whole."""
    sid, cwd, transcript = data.get("session_id"), data.get("cwd"), data.get("transcript_path")
    path = record_path(cwd, transcript)
    if not sid:
        return path
    with h.lock(f"history-{path.stem}", timeout=20.0, stale=90.0):
        offsets_path = path.with_suffix(".offsets")
        offsets = h.read_json(offsets_path, {}) or {}
        first = not path.exists()
        files = {str(transcript): sid} if transcript else {}
        if first and transcript:
            floor = (now or time.time()) - BACKFILL_DAYS * 86400
            for other in glob.glob(os.path.join(os.path.dirname(str(transcript)), "*.jsonl")):
                if os.path.getmtime(other) >= floor:
                    files.setdefault(other, os.path.basename(other)[:-6])
        rows = []
        for name, owner in files.items():
            state = {"human": offsets.get(f"human:{name}", False)}
            new, offsets[name] = read_from(name, int(offsets.get(name, 0)), owner, state)
            offsets[f"human:{name}"] = state["human"]
            if new:
                title = title_of(name, owner) or offsets.get(f"title:{name}", "")
                offsets[f"title:{name}"] = title
                for made in new:
                    made["title"] = title
            rows += new
        if first:
            rows += earlier_records(cwd, transcript, rows)
        # Rows come from the transcript only: there the app marks typed words, and a timer prompt has no mark.
        add(path, rows)
        if path.exists():
            h.write_json(offsets_path, offsets)
    return path


def audit(data: dict, since: float = 0.0) -> str:
    """Compare the typed messages and answers of this transcript with the ledger. A gap is a loud warning."""
    sid, transcript = data.get("session_id"), data.get("transcript_path")
    rows, _ = read_from(transcript, 0, sid, {"human": False})
    wanted_rows = [r for r in rows if r["kind"] in ("you", "answer") and r["at"] >= since]
    held: dict[tuple, list] = {}
    for r in load(record_path(data.get("cwd"), transcript)):
        held.setdefault((r.get("kind"), r.get("text")), []).append(r.get("at", 0))
    missing = sum(1 for r in wanted_rows
                  if not any(abs(r["at"] - at) < 120 for at in held.get((r["kind"], r["text"]), [])))
    if not missing:
        return ""
    return (f"harness ledger: {missing} of {len(wanted_rows)} typed messages and answers of this session are "
            f"missing from the ledger {record_path(data.get('cwd'), transcript)}. Tell the user.")


# ---------------------------------------------------------------- giving back

def replies(transcript) -> int:
    try:
        lines, _ = rotation.tail_lines(transcript, 2 * 1024 * 1024)
    except (OSError, TypeError):
        return 0
    return sum(1 for e in rotation.entries(lines) if e.get("type") == "assistant" and not e.get("isSidechain"))


def last_reply(transcript) -> float:
    try:
        lines, _ = rotation.tail_lines(transcript, 2 * 1024 * 1024)
    except (OSError, TypeError):
        return 0.0
    for entry in rotation.entries(lines):
        if entry.get("type") == "assistant" and not entry.get("isSidechain"):
            return stamp(entry.get("timestamp"))
    return 0.0


def when(at: float) -> str:
    return dt.datetime.fromtimestamp(at).strftime("%d/%m %H:%M")


def line(made: dict) -> str:
    return (f"[{made.get('n', '?')}] {when(made['at'])} | {LABEL[made['kind']]} "
            f"{made['title'] or made['sid'][:8]} | {made['text']}")


def short(made: dict) -> str:
    text = line(made)
    return text if len(text) <= LINE else text[:LINE] + "..."


def newest(rows: list[dict], room: int, form) -> tuple[list, list]:
    """(picked, left): the newest rows that fit in `room`, oldest first, and the rows that do not."""
    used, picked, left = 0, [], []
    for made in sorted(rows, key=lambda r: (r["at"], r.get("n", 0)), reverse=True):
        text = form(made)
        if used + len(text) + 1 <= room:
            used += len(text) + 1
            picked.append((made, text))
        else:
            left.append(made)
    return picked[::-1], left[::-1]


def demands(book: dict, room: int) -> list[str]:
    """Every open demand, whole while they fit, else one line each. No demand drops out."""
    waiting = [o for o in book.get("orders", []) if o["status"] in ("open", "unmarked")]
    lines = []
    for o in waiting:
        text = f"#{o['id']} {o['status']} | {when(o['at'])} | {o['text']}"
        # an unmarked entry is the whole message, which the conversation holds too
        lines.append(text if o["status"] == "open" or len(text) <= LINE else text[:LINE] + "...")
    if sum(map(len, lines)) > room:
        lines = [text if len(text) <= LINE else text[:LINE] + "..." for text in lines]
    if not lines:
        return ["Open demands: none."]
    return [f"Open demands ({len(lines)}). An unmarked one still needs its mark:", *lines]


def render(rows: list[dict], book: dict, title: str, path, after: int = 0) -> str:
    """The ledger as one text of at most LIMIT characters, plus the open demands that do not fit in it.
    `after` leaves out the rows the session already holds."""
    head = [HEAD.format(ctl=h.ctl(), path=path), *demands(book, LIMIT // 2)]
    lines = managers(rows)
    mine = line_of(title)
    if mine and lines and mine not in lines:  # a team lead: the demands and the way to the rest
        return "\n".join(head)
    spoken_rows = [r for r in rows if r.get("n", 0) > after and r["kind"] in SPOKEN
                   and (r["kind"] in ("you", "answer") or not lines or line_of(r["title"]) in lines)]
    other = [r for r in rows if r.get("n", 0) > after and (r["kind"] in ("act", "report")
             or r["kind"] == "told" and (not lines or line_of(r["title"]) in lines))]
    room = max(0, LIMIT - sum(len(x) + 1 for x in head) - 2 * SIDE - 1000)
    full, left = newest(spoken_rows, room, line)
    older, gone = newest(left, SIDE, short)
    acts, _ = newest(other, SIDE, short)
    out = list(head)
    if older:
        out += ["Older turns, one line each:", *(text for _, text in older)]
    if acts:
        out += ["Calls, recaps of automatic turns and session reports, one line each:", *(text for _, text in acts)]
    if full:
        out += ["Conversation, whole, oldest first:", *(text for _, text in full)]
    if left:
        numbers = [r.get("n", 0) for r in left]
        out.append(f"Not loaded whole: {len(left)} rows numbered {min(numbers)} to {max(numbers)}, "
                   f"{when(left[0]['at'])} to {when(left[-1]['at'])}, {len(gone)} of them not even as one line. "
                   f"Read one with `{h.ctl()} ledger show <number>`.")
    return "\n".join(out)


def parts(text: str) -> list[str]:
    out = []
    while text:
        cut = len(text)
        if cut > PART_CHARS:
            cut = text.rfind("\n", PART_CHARS - 1000, PART_CHARS)
            cut = PART_CHARS if cut < 0 else cut
        out.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return out[:PARTS]


def compose(data: dict) -> list[str]:
    """The parts for one hook event. The `give` hooks run side by side, so the first one writes them down."""
    import orders
    path = keep(data)
    sid, transcript = str(data.get("session_id")), data.get("transcript_path")
    event = data.get("hook_event_name")
    cache = path.with_name(f"{path.stem}.{h.safe_name(sid)}.give.json")
    with h.lock(f"give-{h.safe_name(sid)}", timeout=30.0, stale=90.0):
        held = h.read_json(cache, {}) or {}
        if held.get("event") == event and time.time() - held.get("at", 0) < 20:
            return held.get("chunks", [])
        rows = load(path)
        chunks, seen = [], held.get("seen")
        if any(r.get("kind") == "report" for r in rows):  # one session works alone: nothing to share
            title = title_of(transcript, sid)
            book = orders.sync(data)
            if event != "UserPromptSubmit" or (seen is None and replies(transcript) <= YOUNG):
                chunks = parts(render(rows, book, title, path))
            else:
                since = last_reply(transcript)
                new = [r for r in rows if r.get("sid") != sid and r["kind"] in (*SPOKEN, "told")
                       and (r.get("n", 0) > seen if seen is not None else r["at"] > since)]
                if new:
                    text = render(new, book, title, path) if len("\n".join(map(line, new))) > PART_CHARS else \
                        "\n".join(["[harness ledger: new rows from other sessions]", *map(line, new)])
                    chunks = parts(text)
            seen = max((r.get("n", 0) for r in rows), default=0)
        h.write_json(cache, {"at": time.time(), "event": event, "chunks": chunks, "seen": seen})
    return chunks


def give(data: dict, part: int) -> str:
    chunks = compose(data)
    if part > len(chunks):
        return ""
    return chunks[part - 1] if part == 1 else f"[harness ledger, part {part}]\n{chunks[part - 1]}"


def show(cwd, transcript, number: int) -> str:
    """The stored row and, while the transcript exists, the original text of its entry."""
    made = next((r for r in load(record_path(cwd, transcript)) if r.get("n") == number), None)
    if not made:
        return ""
    out = line(made)
    name, offset = made.get("src") or ("", 0)
    try:
        with open(name, "rb") as handle:
            handle.seek(offset)
            entry = json.loads(handle.readline())
        content = (entry.get("message") or {}).get("content") or (entry.get("attachment") or {}).get("prompt")
        original = plain(content) or json.dumps(entry.get("toolUseResult") or content, ensure_ascii=False)
        out += "\n--- original ---\n" + SECRET.sub("[removed]", original)
    except (OSError, ValueError):
        pass
    return out


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if h.gates_off() or action not in ("keep", "give"):
        return 0
    data = h.read_stdin_json()
    if data.get("agent_id"):
        return 0
    if action == "keep":
        keep(data)
        return 0
    text = give(data, int(sys.argv[2]) if len(sys.argv) > 2 else 1)
    if text:
        print(text)
    return 0


if __name__ == "__main__":
    h.hook_safe(main)
