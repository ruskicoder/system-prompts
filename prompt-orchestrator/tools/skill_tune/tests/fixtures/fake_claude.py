#!/usr/bin/env python3
"""Fake `claude` for the tests. It starts no model and writes only inside its working folder
and the log file named by FAKE_CLAUDE_LOG.

- Trigger run (tools Skill Read Glob Grep): fires when a word starting with kw- in the query
  appears in the installed skill's description.
- Grader call (prompt names grading.json): an expectation passes when its text appears in the
  transcript.
- Meta run (tools Read Edit Write Glob Grep): edits nothing and replies with a fixed intent.
  FAKE_CLAUDE_FAIL=1 makes it exit 1 with no output.
- Preflight (prompt "Reply with the single word ok"): replies ok; FAKE_CLAUDE_AUTH_FAIL=1 makes it fail
  with an authentication error.
- Behaviour run: the final reply is the text of every installed SKILL.md. A prompt holding
  [crash] exits 1 with no output.

Every log line carries the arguments without the prompt, so tests can check the command line.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

args = sys.argv[1:]
prompt = args[args.index("-p") + 1]
tools = []
if "--tools" in args:
    for value in args[args.index("--tools") + 1:]:
        if value.startswith("--"):
            break
        tools.append(value)
log = os.environ.get("FAKE_CLAUDE_LOG")
flags = args[:args.index("-p")] + args[args.index("-p") + 2:]


def note(event):
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"pid": os.getpid(), "event": event, "t": time.time(), "cwd": os.getcwd(),
                                     "tools": tools, "args": flags}) + "\n")


note("start")
time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "0")))
skills = sorted(Path(".claude/skills").glob("*/SKILL.md"))

if prompt.startswith("Reply with the single word ok"):
    if os.environ.get("FAKE_CLAUDE_AUTH_FAIL") == "1":
        print(json.dumps({"type": "result", "is_error": True,
                          "result": "Failed to authenticate: OAuth session expired and could not be refreshed"}))
        note("end")
        sys.exit(1)
    print(json.dumps({"type": "result", "is_error": False, "result": "ok"}))
elif "grading.json" in prompt:
    expectations = json.loads(re.search(r"^- expectations: (.*)$", prompt, re.M).group(1))
    transcript = Path(re.search(r"^- transcript_path: (.*)$", prompt, re.M).group(1)).read_text(encoding="utf-8")
    target = re.search(r"Write grading.json to (.*)\.$", prompt, re.M).group(1)
    graded = [{"text": e, "passed": e in transcript, "evidence": "fake grader",
               **({} if e in transcript else {"failure_class": "rule-missing"})} for e in expectations]
    Path(target).write_text(json.dumps({"expectations": graded}), encoding="utf-8")
    print(json.dumps({"type": "result", "result": "graded"}))
elif tools == ["Skill", "Read", "Glob", "Grep"]:
    name = skills[0].parent.name
    text = skills[0].read_text(encoding="utf-8")
    description = re.search(r"^description:\s*(.*)$", text, re.M).group(1)
    words = re.findall(r"kw-[a-z0-9]+", prompt)
    if any(w in description for w in words):
        print(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": name}}]}}), flush=True)
    print(json.dumps({"type": "result", "result": "done"}), flush=True)
elif tools == ["Read", "Edit", "Write", "Glob", "Grep"]:
    if os.environ.get("FAKE_CLAUDE_FAIL") == "1":
        note("end")
        sys.exit(1)
    print(json.dumps({"type": "result", "result": "fake intent: tightened the rules"}))
else:
    if "[crash]" in prompt:
        note("end")
        sys.exit(1)
    present = sorted(str(p) for p in Path(".").rglob("*") if p.is_file() and p.parts[0] != ".claude")
    reply = "\n".join(p.read_text(encoding="utf-8") for p in skills) + "\nfiles: " + " ".join(present)
    Path("notes-written.md").write_text("written by the fake run\n", encoding="utf-8")
    print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "working"}]}}))
    print(json.dumps({"type": "result", "result": reply}))
note("end")
