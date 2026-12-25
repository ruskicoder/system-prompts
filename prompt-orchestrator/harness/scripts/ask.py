"""Questions to the user: no asking for leave to continue, and real choices go to a question dialog.

The user's request already covers the next step, so "shall I go on?" is refused and the step runs.
Only the user's "stop" ends the work.

Choices written as a chat table, or as one line in the next-step box, are easy to miss, and the work
then waits until the user notices. At Stop, when the turn since the last user message holds such a
choice and AskUserQuestion was not called, the hook asks for the dialog once.
"""
from __future__ import annotations

import json
import re

import harness_lib as h
import rotation

TAIL_BYTES = 600_000
DIALOG, BOX = "AskUserQuestion", "mcp__ccd_turn__wrap_up"
# A table whose header offers choices. Status, progress and decision-audit tables do not match.
CHOICE_TABLE_RE = re.compile(
    r"^\|(?=[^\n]*\b(?:options?|choices?|recommend(?:ed|ation)?)\b)[^\n]*\|[ \t]*\n\|[ \t:|-]+\|[ \t]*$",
    re.I | re.M)
QUESTION_RE = re.compile(
    r"\b(?:(?:which|what)\b[^.?!\n]{0,80}\b(?:you|should i|shall i)|do you (?:want|prefer|confirm|agree)|"
    r"would you (?:like|prefer|rather)|shall i|should i|may i|can i go ahead|your call)\b[^.!\n]{0,160}\?", re.I)
# Asking for leave to act. A question that offers two real options ("A or B", "which") is a choice.
PERMISSION_RE = re.compile(
    r"(?:\b(?:(?:shall|should|may|can|could|do) (?:i|we)\b(?! (?:need|have to|understand|know|expect|see)\b)|"
    r"(?:do you )?want me to|would you like me to|(?:ready|ok|okay) to (?:proceed|continue)|"
    r"(?:do you |please )?confirm\b)[^.!?\n]{0,160}|(?:^|(?<=[.!] ))(?:proceed|continue|go ahead|go on|keep going))\?",
    re.I | re.M)
REAL_CHOICE_RE = re.compile(
    r"\b(?:which|what|how|where)\b|\bor\b(?!\s+(?:should i |shall i |do i )?(?:stop|wait|not|pause|leave|hold))", re.I)
# The cases that still need the user. A question about them passes.
GRAVE_RE = re.compile(r"\b(?:delet\w*|drop\w*|destroy\w*|wipe\w*|format\w*|force.?push\w*|rm -rf|reset --hard)\b", re.I)
GO_LABELS = {"yes", "no", "continue", "proceed", "stop", "wait", "go ahead", "go on", "not now", "later", "ok"}
STOP_WORDS_RE = re.compile(r"\A\W*(?:please )?(?:stop|halt|cancel|abort|pause|enough)\b", re.I)
INTERRUPT = "[Request interrupted by user"
CONTINUE = ("harness ask: do not ask for leave to go on. The request already covers the next step, so do the step "
            "now and report it. Work stops only when the user says stop. A step outside the request is not done "
            "and not asked about, so name the step in the report as a follow-up.")


def stopped(message: str) -> bool:
    """Whether the user's last message stops the work, by a stop word or by an interrupt."""
    return bool(STOP_WORDS_RE.search(h.own_words(message))) or message.lstrip().startswith(INTERRUPT)


def permission(text: str) -> bool:
    """Whether the text asks for leave to act. The whole sentence decides, so "Which should I ...?" passes."""
    for found in PERMISSION_RE.finditer(text):
        start = max(text.rfind(mark, 0, found.start()) for mark in ".!?\n") + 1
        sentence = text[start:found.end()]
        if not REAL_CHOICE_RE.search(sentence) and not GRAVE_RE.search(sentence):
            return True
    return False


def permission_dialog(tool: str, tool_input: dict) -> bool:
    """A question tool call whose every question only asks for leave to act."""
    if tool == BOX:
        return permission(str(tool_input.get("ask") or ""))
    if tool != DIALOG:
        return False
    questions = [q for q in tool_input.get("questions") or [] if isinstance(q, dict)]

    def only_leave(question: dict) -> bool:
        said = str(question.get("question") or "")
        labels = {re.sub(r"\s*\(recommended\)|[^\w ]", "", str(o.get("label", "")).lower()).strip()
                  for o in question.get("options") or [] if isinstance(o, dict)}
        return not GRAVE_RE.search(said) and (permission(said) or bool(labels) and labels <= GO_LABELS
                                              and not REAL_CHOICE_RE.search(said))

    return bool(questions) and all(only_leave(q) for q in questions)


REASON = ("harness ask: this turn puts a choice to the user, and no question dialog was shown. Call "
          "AskUserQuestion now, one entry per open decision (at most 4), with your recommendation as the first "
          "option. Explain each choice in plain words. Write nothing after the dialog is answered except the "
          "work it unblocks.")


def turn(path) -> tuple[list[str], list[tuple[str, dict]], str]:
    """(assistant texts, tool calls, message) since the last message the session received."""
    message = ""
    texts: list[str] = []
    calls: list[tuple[str, dict]] = []
    lines, _ = rotation.tail_lines(path, TAIL_BYTES) if path else ([], False)
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("isSidechain"):
            continue
        content = (row.get("message") or {}).get("content")
        blocks = content if isinstance(content, list) else []
        if row.get("type") == "system" and row.get("subtype") == "stop_hook_summary":
            texts, calls = [], []  # an earlier stop: its questions were already handled
        elif row.get("type") == "user":
            # Turns that events or other sessions start arrive as meta rows, and they end the turn too.
            if isinstance(content, str) or (blocks and not any(
                    isinstance(b, dict) and b.get("type") == "tool_result" for b in blocks)):
                texts, calls = [], []
                if not row.get("isMeta"):
                    message = content if isinstance(content, str) else " ".join(
                        str(b.get("text", "")) for b in blocks if isinstance(b, dict))
        elif row.get("type") == "assistant":
            for block in blocks:
                if isinstance(block, dict) and block.get("type") == "text":
                    texts.append(str(block.get("text", "")))
                elif isinstance(block, dict) and block.get("type") == "tool_use":
                    calls.append((str(block.get("name")), block.get("input") or {}))
    return texts, calls, message


def open_choice(texts: list[str], calls: list[tuple[str, dict]]) -> bool:
    """Whether the turn asks the user something that no dialog has shown."""
    if any(name == DIALOG for name, _ in calls):
        return False
    if any(name == BOX and str(data.get("ask") or "").strip() for name, data in calls):
        return True
    said = "\n".join(h.own_words(text) for text in texts)
    return bool(CHOICE_TABLE_RE.search("\n".join(texts)) or QUESTION_RE.search(said))


def stop_reason(data: dict, cwd) -> str:
    """The block reason, or nothing. Asked once per stop chain, so a session cannot loop."""
    if data.get("stop_hook_active") or not h.table("ask", cwd)["enabled"]:
        return ""
    texts, calls, message = turn(data.get("transcript_path"))
    if stopped(message):
        return ""
    reply = str(data.get("last_assistant_message") or "")
    if reply and reply not in texts:
        texts.append(reply)
    asked = [str(d.get("ask") or "") for name, d in calls if name == BOX]
    if any(permission(h.own_words(text)) for text in [reply, *asked]):
        return CONTINUE
    return REASON if open_choice(texts, calls) else ""
