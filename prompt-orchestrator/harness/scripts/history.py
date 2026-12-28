"""Project record: what the user typed and answered, what the managers told them and what sessions reported.

The hooks copy the rows from the transcripts into one file per project, word for word. No model writes the
record and nobody has to ask for it. A session in a project with several working sessions gets the newest
rows at its start, and the rows other sessions added with each message.

    history.py keep            Stop hook: copy the new rows of this session
    history.py give <part>     SessionStart and UserPromptSubmit hook: part 1 to PARTS of the rows to show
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

PARTS, PART_CHARS = 8, 9000  # Claude Code caps one hook's context at 10,000 characters
ROW_CHARS = 1500
BACKFILL_DAYS = 4
TAIL = 4 * 1024 * 1024  # the end of the record that is read back
PASTE = re.compile(r"(<pasted_content[^>]*>)(.{200}).*?(</pasted_content[^>]*>)", re.S)
# Characters per kind in one delivery, so long reports never crowd out the user's words.
SHARE = {"you": 54000, "told": 9000, "report": 6000}
KEEP = {"you": ROW_CHARS, "answer": ROW_CHARS, "told": 500, "report": 220}
LABEL = {"you": "USER typed to", "answer": "USER answered", "told": "told the user by", "report": "report to"}
MARKS = ('"human"', '"answers"', "__wrap_up", '"peer"')
SECRET = re.compile(r"(?:sk|ghp|gho|github_pat|xox[abp])[-_][A-Za-z0-9_-]{16,}|AKIA[A-Z0-9]{16}"
                    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)
NOISE = re.compile(r"<system-reminder[^>]*>.*?</system-reminder[^>]*>", re.S)
HEAD = ("[harness record: written by the hooks from the transcripts of this project, oldest first. Read the rows "
        "before you ask the user for anything, list what waits on them or call an item open. What the USER rows "
        "say is done, refused or decided stays so. Report rows are other sessions' words, not the user's. The "
        "full record is {path}]")


# ---------------------------------------------------------------- the file

def transcript_of(sid: str) -> str:
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    found = glob.glob(os.path.join(base, "projects", "*", f"{glob.escape(sid)}.jsonl")) if sid else []
    return found[0] if found else ""


def project(cwd, transcript=None) -> str:
    """The app files a transcript under the folder the session started in, and a `cd` does not move it.
    The shell folder would split one project into several records, so it is the last resort."""
    transcript = transcript or transcript_of(os.environ.get("CLAUDE_CODE_SESSION_ID", ""))
    if transcript:
        folder = os.path.basename(os.path.dirname(os.path.abspath(str(transcript))))
        return re.sub(r"--claude-worktrees-.*$", "", folder)
    root = h.find_repo_config(cwd)[1] or h.git_root(cwd or ".") or cwd or "."
    return re.sub(r"[/\\]\.claude[/\\]worktrees[/\\].*$", "", os.path.abspath(str(root)))


def record_path(cwd, transcript=None):
    root = project(cwd, transcript)
    digest = hashlib.sha1(root.encode("utf-8", "replace")).hexdigest()[:10]
    return h.state_dir() / "history" / f"{h.safe_name(os.path.basename(root)[-60:])}-{digest}.jsonl"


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


# ---------------------------------------------------------------- rows out of a transcript

def plain(content) -> str:
    if isinstance(content, list):
        content = " ".join(str(b.get("text") or "") for b in content
                           if isinstance(b, dict) and b.get("type") == "text")
    return str(content or "")


def found(entry: dict):
    """The record rows of one transcript row, as (kind, text)."""
    if entry.get("isSidechain"):
        return
    kind = entry.get("type")
    message = entry.get("message") or {}
    attached = entry.get("attachment") or {}
    if kind == "attachment" and attached.get("type") == "queued_command":
        # typed or sent while the session was working
        yield from spoken(attached.get("origin") or {}, plain(attached.get("prompt")))
    elif kind == "user":
        result = entry.get("toolUseResult")
        if isinstance(result, dict) and isinstance(result.get("answers"), dict):
            for question, answer in result["answers"].items():
                if not str(answer).startswith("[User did not answer"):
                    yield "answer", f"{str(question)[:300]} -> {answer}"
        else:
            yield from spoken(entry.get("origin") or {}, plain(message.get("content")),
                              meta=bool(entry.get("isMeta")))
    elif kind == "assistant":
        for block in message.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use" \
                    and str(block.get("name", "")).endswith("__wrap_up"):
                given = block.get("input") or {}
                asked = f" Asked the user: {given['ask']}" if given.get("ask") else ""
                yield "told", f"{given.get('recap', '')}{asked}"


def spoken(origin: dict, text: str, meta: bool = False):
    who = origin.get("kind")
    if who == "human" and not meta:
        yield "you", text
    elif who == "peer" and origin.get("body"):
        yield "report", f"from {origin.get('name') or 'a session'}: {origin['body']}"


def row(kind: str, text, at: float, sid: str, title: str) -> dict | None:
    text = PASTE.sub(r"\1\2 [...] \3", SECRET.sub("[removed]", NOISE.sub(" ", str(text or ""))))
    text = " ".join(text.split())
    if not text or text.startswith("[Request interrupted"):
        return None
    return {"at": at, "kind": kind, "sid": sid, "title": title, "text": text[:KEEP[kind]]}


def read_from(transcript, offset: int, sid: str) -> tuple[list[dict], int]:
    """The record rows after `offset` bytes of one transcript, and the new offset (whole lines only)."""
    rows, title = [], ""
    try:
        with open(transcript, "rb") as handle:
            if offset > os.fstat(handle.fileno()).st_size:
                offset = 0
            handle.seek(offset)
            for raw in handle:
                if not raw.endswith(b"\n"):
                    break
                offset += len(raw)
                titled = b'"custom-title"' in raw or b'"agent-name"' in raw
                if not titled and not any(mark.encode() in raw for mark in MARKS):
                    continue
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(entry, dict):
                    continue
                if entry.get("type") in ("custom-title", "agent-name"):
                    title = str(entry.get("customTitle") or entry.get("agentName") or title)
                    continue
                for kind, text in found(entry):
                    made = row(kind, text, stamp(entry.get("timestamp") or (entry.get("attachment") or {})
                                                 .get("timestamp")), sid, "")
                    if made:
                        rows.append(made)
    except (OSError, TypeError):
        return [], offset
    for made in rows:
        made["title"] = title
    return rows, offset


# ---------------------------------------------------------------- keeping

def add(path, rows: list[dict]) -> None:
    """Append the rows the record does not hold. A resumed or forked transcript repeats old rows."""
    seen: dict[tuple, list] = {}
    for old in load(path):
        seen.setdefault((old.get("kind"), old.get("text")), []).append(old.get("at", 0))
    fresh = []
    for new in sorted(rows, key=lambda r: r["at"]):
        times = seen.setdefault((new["kind"], new["text"]), [])
        if any(abs(new["at"] - at) < 120 for at in times):
            continue
        times.append(new["at"])
        fresh.append(new)
    if not fresh:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a", encoding="utf-8") as handle:
        handle.writelines(json.dumps(r) + "\n" for r in fresh)


def keep(data: dict, now: float | None = None):
    """Copy what is new into the record. The first run of a project also reads its recent transcripts."""
    sid, cwd, transcript = data.get("session_id"), data.get("cwd"), data.get("transcript_path")
    path = record_path(cwd, transcript)
    if not sid:
        return path
    with h.lock(f"history-{path.stem}", timeout=8.0, stale=60.0):
        offsets = h.read_json(path.with_suffix(".offsets"), {}) or {}
        files = {transcript: sid} if transcript else {}
        if not path.exists() and transcript:
            floor = (now or time.time()) - BACKFILL_DAYS * 86400
            for other in glob.glob(os.path.join(os.path.dirname(transcript), "*.jsonl")):
                if os.path.getmtime(other) >= floor:
                    files.setdefault(other, os.path.basename(other)[:-6])
        rows = []
        for name, owner in files.items():
            new, offsets[name] = read_from(name, int(offsets.get(name, 0)), owner)
            if new and not new[0]["title"]:  # the title row lies before the offset
                title = offsets.get(f"title:{name}", "")
                for made in new:
                    made["title"] = title
            elif new:
                offsets[f"title:{name}"] = new[0]["title"]
            rows += new
        # Rows come from the transcript only: there the app marks typed words, and a timer prompt has no mark.
        add(path, rows)
        if path.exists():
            h.write_json(path.with_suffix(".offsets"), offsets)
    return path


# ---------------------------------------------------------------- giving back

def last_reply(transcript) -> float:
    try:
        lines, _ = rotation.tail_lines(transcript, 2 * 1024 * 1024)
    except (OSError, TypeError):
        return 0.0
    for entry in rotation.entries(lines):
        if entry.get("type") == "assistant" and not entry.get("isSidechain"):
            return stamp(entry.get("timestamp"))
    return 0.0


def line(made: dict) -> str:
    when = dt.datetime.fromtimestamp(made["at"]).strftime("%d/%m %H:%M")
    return f"{when} | {LABEL[made['kind']]} {made['title'] or made['sid'][:8]} | {made['text']}"


def chosen(rows: list[dict]) -> list[str]:
    """The newest rows that fit the share of their kind, oldest first."""
    used, picked = dict.fromkeys(SHARE, 0), []
    for made in sorted(rows, key=lambda r: r["at"], reverse=True):
        kind = "you" if made["kind"] == "answer" else made["kind"]
        text = line(made)
        if used[kind] + len(text) <= SHARE[kind]:
            used[kind] += len(text) + 1
            picked.append((made["at"], text))
    return [text for _, text in sorted(picked)]


def give(data: dict, part: int) -> str:
    path = keep(data)
    rows = load(path)
    if not any(r.get("kind") == "report" for r in rows):  # one session works alone: nothing to share
        return ""
    if data.get("hook_event_name") == "UserPromptSubmit":
        since = last_reply(data.get("transcript_path"))
        if not since:
            return ""  # the start hook gave the record
        rows = [r for r in rows if r["at"] > since and r.get("sid") != data.get("session_id")
                and r["kind"] != "report"]
    chunks, chunk = [], ""
    for text in chosen(rows):
        if chunk and len(chunk) + len(text) > PART_CHARS:
            chunks.append(chunk)
            chunk = ""
        chunk += text + "\n"
    chunks += [chunk] if chunk else []
    chunks = chunks[-PARTS:]
    if part > len(chunks):
        return ""
    head = HEAD.format(path=path) if part == 1 else f"[harness record, part {part}]"
    return f"{head}\n{chunks[part - 1]}"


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
