"""The intent contract: the model proposes, the user's next reply confirms, the gate compares.

A contract holds a restatement, scope paths and targets, and action classes. `harnessctl.py intent
propose` writes it. Only the prompt hook sets `confirmed`, from the user's own words. A narrow
first contract lets tier 2 work run while the user is present. A wide one waits for the yes, and so
does a change that widens a contract after it was confirmed or after the gate saw drift.
"""
from __future__ import annotations

import os
import re
import time

AFFIRMATIVES = ("yes", "y", "yep", "yeah", "ok", "okay", "sure", "confirm", "confirmed", "correct", "proceed",
                "go", "go ahead", "do it", "approved", "approve", "yes please", "lgtm", "sounds good",
                "that is right", "that's right", "right", "exactly")
ASSUMPTION_RE = re.compile(r"\b(?:I assume|I assumed|I(?:'m| am) assuming|assuming (?:that )?you|I took (?:that|this) "
                           r"(?:as|to mean)|I(?:'ll| will) take (?:that|this) as|I read (?:that|this) as"
                           r"|presumably you)\b", re.I)
# After the yes, any of these words negates or changes what was proposed.
CHANGE_RE = re.compile(r"\b(?:no|not|don't|do not|dont|but|except|instead|however|only|rather|without|stop|cancel|wait|"
                       r"hold|actually|also|change|changes|skip|leave|add|remove|rename|drop|unless|before that)\b|\?", re.I)
WIDE_ENTRIES = {"**", "*", ".", "/", "~", "**/*", "./**"}


def is_wide(contract: dict, max_entries: int) -> bool:
    entries = contract.get("paths", []) + contract.get("targets", [])
    return len(entries) > max_entries or any(e.strip() in WIDE_ENTRIES for e in entries)


def widens(new: dict, previous: dict) -> bool:
    old = previous.get("paths", [])
    if old and not new.get("paths"):
        return True
    covered = all(any(p == q or p.startswith(q.rstrip("/*") + "/") for q in old) for p in new.get("paths", []))
    return not (covered and set(new.get("targets", [])) <= set(previous.get("targets", []))
                and set(new.get("classes", [])) <= set(previous.get("classes", [])))


def propose(scope: dict, restate: str, paths, targets, classes, max_entries: int) -> dict:
    previous = scope.get("contract")
    contract = {"restate": restate, "paths": list(paths), "targets": list(targets), "classes": list(classes),
                "ts": time.time(), "confirmed": False, "clarified": False, "awaiting": True, "drifted": False}
    # A rejection stays on until the user says yes, whatever the model proposes next.
    contract["rejected"] = bool(previous and previous.get("rejected") and not previous.get("confirmed"))
    contract["needs_yes"] = (contract["rejected"] or is_wide(contract, max_entries)
                             or not (contract["paths"] or contract["targets"])
                             or bool(previous and (previous.get("confirmed") or previous.get("drifted")
                                                   or previous.get("needs_yes")) and widens(contract, previous)))
    scope["contract"] = contract
    return contract


def is_affirmative(reply: str, extra=()) -> bool:
    """The reply opens with a yes, and the rest neither negates it nor changes the scope."""
    text = reply.strip().lower()
    known = sorted({a.lower() for a in (*AFFIRMATIVES, *extra)}, key=len, reverse=True)
    for word in known:
        opening = re.match(rf"{re.escape(word)}(?![\w'])", text)
        if opening:
            return not CHANGE_RE.search(text[opening.end():])
    return False


def on_reply(scope: dict, words: str, extra=()) -> str:
    """Handle the user's first reply after a proposal. Returns a line for the model."""
    contract = scope.get("contract")
    if not contract or not contract.get("awaiting") or not words.strip():
        return ""
    contract["awaiting"] = False
    if is_affirmative(words, extra):
        contract.update(confirmed=True, needs_yes=False, rejected=False, reply=words.strip()[:2000])
        return "[harness intent: contract confirmed by the user's reply.]"
    contract.update(reply=words.strip()[:2000], needs_yes=True, rejected=True, clarified=False)
    return ("[harness intent: the contract is not confirmed. The user's reply, verbatim: "
            f"{contract['reply'][:600]!r}. Restate what you understand, ask, and propose again.]")


def view(contract: dict | None) -> dict:
    """What the blast radius function sees: the scope counts once confirmed or clarified."""
    if contract and (contract.get("confirmed") or contract.get("clarified")):
        return {"paths": contract.get("paths", [])}
    return {}


def drifted_paths(contract: dict | None, writes: list, inside) -> list:
    """Written paths outside the proposed scope. A contract without paths restricts nothing."""
    if not contract or not contract.get("paths"):
        return []
    return [p for p in writes if not inside(p)]


def propose_hint(ctl: str, sid: str) -> str:
    return (f"{ctl} intent propose --session {sid} --restate \"<what you understood>\" --path <dir-or-glob> "
            "--class <edit|commit|...>")


def relative(path: str, root) -> str:
    return os.path.relpath(path, root) if str(path).startswith(str(root)) else str(path)
