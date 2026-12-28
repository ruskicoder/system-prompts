"""Questions to the user are never refused, and real choices go to a question dialog.

No hook denies a question, and the session asks as often as needed.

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
STOP_WORDS_RE = re.compile(r"\A\W*(?:please )?(?:stop|halt|cancel|abort|pause|enough)\b", re.I)
INTERRUPT = "[Request interrupted by user"
QUIET_RE = re.compile(r"\b(?:(?:do not|don't|dont) wake|nothing (?:should |must )?wakes?|going to (?:sleep|bed)|"
                      r"good ?night)\b", re.I)


def quiet(message: str) -> bool:
    """Whether the user's last message says that nothing must wake or wait for them."""
    return bool(QUIET_RE.search(h.own_words(message)))


def stopped(message: str) -> bool:
    """Whether the user's last message stops the work, by a stop word or by an interrupt."""
    return bool(STOP_WORDS_RE.search(h.own_words(message))) or message.lstrip().startswith(INTERRUPT)


REASON = ("harness ask: this turn puts a choice to the user, and no question dialog was shown. Follow the "
          "Questions section of the governance skill. A builder or team lead that another session started opens no "
          "dialog and sends the question to that session with SendMessage. An orchestrator answers the questions it "
          "can settle and announces each question with the answer. For a question only the user can settle, while "
          "the user sleeps or is away, list the question for later and continue the other work. Otherwise call "
          "AskUserQuestion now, one entry per open decision (at most 4), with your recommendation as the first "
          "option. Explain each choice in plain words. Write nothing after the dialog is answered except the work "
          "it unblocks.")


def turn(path) -> tuple[list[str], list[tuple[str, dict]], str, bool]:
    """(assistant texts, tool calls, last typed message, whether the user started this turn). A timer, a
    session message or a task note starts a turn that nobody watches."""
    message, watched = "", True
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
                watched = not row.get("isMeta") and (row.get("origin") or {}).get("kind") in (None, "human")
                if not row.get("isMeta"):
                    message = content if isinstance(content, str) else " ".join(
                        str(b.get("text", "")) for b in blocks if isinstance(b, dict))
        elif row.get("type") == "assistant":
            for block in blocks:
                if isinstance(block, dict) and block.get("type") == "text":
                    texts.append(str(block.get("text", "")))
                elif isinstance(block, dict) and block.get("type") == "tool_use":
                    calls.append((str(block.get("name")), block.get("input") or {}))
    return texts, calls, message, watched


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
    texts, calls, message, watched = turn(data.get("transcript_path"))
    if stopped(message) or quiet(message) or not watched:  # a dialog nobody sees stalls the session
        return ""
    reply = str(data.get("last_assistant_message") or "")
    if reply and reply not in texts:
        texts.append(reply)
    return REASON if open_choice(texts, calls) else ""
