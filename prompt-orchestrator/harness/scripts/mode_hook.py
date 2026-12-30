#!/usr/bin/env python3
"""SessionStart and UserPromptSubmit hook: tells the lead its plan profile and power mode.

`mode_hook.py start [--provider claude|codex]` prints the mode tag at session start.
`mode_hook.py prompt` prints a tag only when the mode changed, when the user gave a Fable
command (with the quota line the lead must show), or when the user switched the session profile.
For Claude Code the same hook reads the `harness ...:` phrases (role, AFK, bypass,
intent off), confirms the intent contract from the user's reply, replays parked items after AFK and
gives the rotation notice. Plain stdout from these hooks reaches the model as context.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import re
import sys
import time

import focus
import harness_lib as h
import intent
import ledger
import rotation
import sprint

STALE_PLAN_DAYS = 30
ROLE_RE = re.compile(r"harness role:[ \t]*([^\n]{1,80})", re.I)
AFK_RE = re.compile(r"harness afk:[ \t]*([^\n]*)", re.I)
INTENT_OFF_RE = re.compile(r"harness intent:[ \t]*off\b", re.I)
BYPASS_RE = re.compile(r"harness bypass:[ \t]*(off|on)\b", re.I)
PHRASE_RE = re.compile(r"harness (?:role|afk|intent|bypass|profile):[^\n]*", re.I)


def plan_hint(profile: dict, source: str, quota: dict) -> str:
    cfg = h.user_config()
    set_at = cfg.get("plan_set_at")
    if source == "user" and set_at:
        try:
            age = (time.time() - time.mktime(time.strptime(str(set_at)[:10], "%Y-%m-%d"))) / 86400
        except ValueError:
            age = 0
        if age > STALE_PLAN_DAYS:
            return f"[harness: plan profile set {age:.0f} days ago; suggest /autosetup to re-check the plan.]"
    plan = (quota.get("plan") or "").lower()
    if plan and profile.get("detect") and plan not in [d.lower() for d in profile["detect"]]:
        return f"[harness: last usage read shows plan '{plan}' but profile is {profile['name']}; suggest /autosetup.]"
    return ""


def fable_line(profile: dict, mode: dict, quota: dict, prompt: str) -> str:
    fable = profile.get("fable", {})
    credits = fable.get("credits_phrase") and fable["credits_phrase"] in h.own_words(prompt).lower()
    if fable.get("included") or credits:
        target = "Fable" + (" on usage credits" if credits else "")
    else:
        model = profile.get("tiers", {}).get("frontier") or "the session model"
        target = f"{model} at xhigh (Fable not included in {profile.get('name')})"
    warn = mode["mode"] in ("Conserve", "Lean", "Dormant")
    fable_used = (quota.get("fable") or {}).get("used")
    if fable_used is not None and fable_used >= profile["modes"]["fable_warn"]:
        warn = True
    line = (f"[harness frontier: authorized by user command for this session. Target: {target}. "
            f"Mode {mode['mode']}, wk {h.fmt_pct(mode['weekly'])}, {h.fable_status(quota)}. "
            "Before spawning: write acceptance criteria, show the user this quota line, give the agent "
            "minimal context, run at xhigh to completion, end with a criteria check.")
    if warn:
        line += " WARNING: quota is tight; tell the user in one line, then spawn anyway."
    return line + "]"


# ---------------------------------------------------------------- governance (Claude Code)

def until(text: str, now: float) -> float | None:
    """`HH:MM` (today, else tomorrow) or `<N>h`."""
    clock = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
    if clock:
        hour, minute = int(clock.group(1)), int(clock.group(2))
        if hour > 23 or minute > 59:
            return None
        target = dt.datetime.fromtimestamp(now).replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target.timestamp() <= now:
            target += dt.timedelta(days=1)
        return target.timestamp()
    hours = re.search(r"\b(\d+(?:\.\d+)?)[ \t]*h\b", text)
    return now + float(hours.group(1)) * 3600 if hours else None


def clock_text(stamp: float) -> str:
    return dt.datetime.fromtimestamp(stamp).strftime("%H:%M")


def afk_phrase(ctx: ledger.Ctx, words: str, cwd) -> str:
    match = AFK_RE.search(words)
    if not match:
        return ""
    rest, now = match.group(1).strip().lower(), time.time()
    if rest.startswith("off"):
        if ctx.scope.get("afk"):
            ctx.scope["afk"]["ended"] = True
        return "[harness AFK: off.]"
    limit = now + h.table("afk", cwd)["max_hours"] * 3600
    end = limit if rest.startswith("on") else until(rest, now)
    if end is None:
        return "[harness AFK: not understood. Use 'harness afk: on', 'until HH:MM', '<N>h' or 'off'.]"
    end = min(end, limit)
    ctx.scope["afk"] = {"since": now, "until": end, "frontier": bool(re.search(r"\bfrontier\b", rest)),
                        "ended": False, "replayed": False, "clarify_runs": 0}
    return (f"[harness AFK until {clock_text(end)}: do not stop and do not ask. Actions that need the user are "
            f"parked. Add a question with {h.ctl()} park --session {ctx.sid} --question \"...\".]")


def replay(ctx: ledger.Ctx) -> str:
    """Once, after AFK ends: the table of what ran and the first parked item."""
    afk = ctx.scope.get("afk")
    if not afk or afk.get("replayed") or ledger.afk_active(ctx.scope):
        return ""
    afk.update(replayed=True, ended=True)
    rows = [r for r in ledger.decisions(ctx) if not r.get("reported")]
    first = ledger.ask_first_parked(ctx)
    if not rows and not first:
        return ""
    text = ("[harness AFK ended. Show the user the decision table for the time away, then present the parked items "
            "oldest first, one at a time.")
    if rows:
        text += "\n" + ledger.decision_table(rows, ctx.folder() / "decisions.jsonl")
    if first:
        text += f"\nParked {first['id']}: {first['question']}"
    return text + "]"


def user_reply(ctx: ledger.Ctx, words: str, cwd) -> list[str]:
    """The user's own words that are not a harness phrase: answer a parked item, else the contract."""
    reply = PHRASE_RE.sub(" ", words).strip()
    if not reply:
        return []
    ledger.remember_prompt(ctx.scope, reply)
    if not ledger.afk_active(ctx.scope):
        done, following = ledger.answer_asked(ctx, reply)
        if done:
            text = f"[harness: the reply is recorded on {done['id']}."
            text += f" Next parked {following['id']}: {following['question']}]" if following else " No parked items left.]"
            return [text]
    line = intent.on_reply(ctx.scope, reply, h.table("intent", cwd)["affirmatives"])
    return [line] if line else []


def focus_reminder(ctx: ledger.Ctx, words: str, cwd) -> str:
    """The open work, added to the user's message. A wrapper or a bare phrase leaves the record alone."""
    with contextlib.suppress(Exception):  # the reminder never costs the other lines
        if h.table("focus", cwd)["enabled"]:
            reply = PHRASE_RE.sub(" ", words).strip()
            return focus.on_prompt(ctx.scope, ctx.session.setdefault("focus_turn", {}), reply,
                                   ctx.session.get("background", []),
                                   intent.is_affirmative(reply, h.table("intent", cwd)["affirmatives"]))
    return ""


def governance_prompt(ctx: ledger.Ctx, data: dict, prompt: str) -> list[str]:
    cwd, transcript = data.get("cwd"), data.get("transcript_path")
    cfg = h.table("rotation", cwd)
    ctx.session.update(cwd=cwd, transcript=transcript)
    words = h.own_words(prompt).strip()
    role = ROLE_RE.search(words)
    out = []
    if role and ctx.ldir and not ctx.has_role:
        ctx.lineage.update(auto=False, role=role.group(1).strip(" .!\"'"))
        out.append(f"[harness: lineage {ctx.lineage['id']} now has the role '{ctx.lineage['role']}'. Before "
                   f"changes, record your reading of the task: {intent.propose_hint(h.ctl(), ctx.sid)}]")
    if role and not ctx.ldir:
        name = role.group(1).strip(" .!\"'")
        lineage = ledger.new_role(ctx, name, cwd)
        ctx.session["grace"] = False
        out.append(f"[harness: lineage {lineage} created for the role '{name}'. Before changes, record your reading "
                   f"of the task: {intent.propose_hint(h.ctl(), ctx.sid)}]")
    if not ctx.ldir and h.grace(ctx.session, transcript):
        if ctx.session.get("grace") is True and not ctx.session.get("grace_noticed"):
            ctx.session["grace_noticed"] = True
            out.append("[harness: this session started before the new gates were installed, so they stay off here. "
                       "Type 'harness role: <name>' to opt in.]")
        return out
    choice = BYPASS_RE.search(words)
    if choice:
        ctx.scope["bypass"] = choice.group(1).lower()
        out.append(f"[harness: gates '{ctx.scope['bypass']}' for this session and its successors. The stop list stays.]")
    out.append(afk_phrase(ctx, words, cwd))
    if INTENT_OFF_RE.search(words):
        ctx.scope["intent_off"] = True
        out.append("[harness intent: off for this work.]")
    out += user_reply(ctx, words, cwd)
    block = focus_reminder(ctx, words, cwd)
    if block and (ledger.news(ctx.session, "focus", block) or ctx.session.get("focus_turn", {}).get("status")):
        out.append(block)  # after a change, or when the user asks for the status
    out.append(replay(ctx))
    if rotation.enabled(ctx, cwd):
        out.append(rotation.notice(ctx, data, cfg, "prompt"))
    return [line for line in out if line]


def governance_start(ctx: ledger.Ctx, data: dict) -> list[str]:
    ctx.session.update(cwd=data.get("cwd"), transcript=data.get("transcript_path"))
    source = data.get("source")
    if source == "startup" and h.gates_installed_at():
        ctx.session.setdefault("grace", False)
    if source == "compact":
        ctx.rot.clear()
    if source in ("compact", "clear"):  # the texts left the context
        ledger.forget(ctx.session)
    return []


def governance(action: str, data: dict, prompt: str) -> list[str]:
    sid = data.get("session_id")
    if not sid or h.gates_off():
        return []
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        out = governance_prompt(ctx, data, prompt) if action == "prompt" else governance_start(ctx, data)
        ctx.save()
    return out


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else "start"
    provider = sys.argv[sys.argv.index("--provider") + 1] if "--provider" in sys.argv else "claude"
    data = h.read_stdin_json()
    if not data:
        return 0
    sid = data.get("session_id") or ""
    session = h.load_session(sid)
    before = dict(session)
    prompt = data.get("prompt") or data.get("user_input") or ""
    out = []

    if action == "prompt":
        match = h.PROFILE_OVERRIDE_RE.search(prompt)
        if match and h.load_profile(match.group(1).lower()):
            session["profile_override"] = match.group(1).lower()
            out.append(f"[harness: profile {session['profile_override']} for this session only]")
    if provider == "codex" and action == "start":
        try:
            import codex_bridge
            codex_bridge.refresh_quota(min_interval=300)
        except Exception as exc:  # noqa: BLE001
            print(f"{h.MARKER}: codex quota refresh failed: {exc}", file=sys.stderr)

    profile, source = h.resolve_profile(provider, data.get("cwd"), session)
    quota = h.read_quota(provider)
    mode = h.compute_mode(quota, profile["modes"])
    tag = h.mode_tag(profile, source, mode, quota)

    if action == "start" or mode["mode"] != session.get("last_mode") or out:
        out.insert(0, tag)
        if not session.get("plan_hint_shown"):
            hint = plan_hint(profile, source, quota)
            if hint:
                out.append(hint)
                session["plan_hint_shown"] = True
    if action == "prompt" and h.is_fable_command(prompt, tuple(h.user_config().get("fable_phrases", h.DEFAULT_FABLE_PHRASES))):
        session["fable_authorized_at"] = time.time()
        session["fable_credits"] = bool(profile.get("fable", {}).get("credits_phrase")
                                        and profile["fable"]["credits_phrase"] in h.own_words(prompt).lower())
        out.append(fable_line(profile, mode, quota, prompt))

    session["last_mode"] = mode["mode"]
    if sid:
        h.update_session(sid, {k: v for k, v in session.items() if before.get(k) != v})
    if provider == "claude" and action == "prompt":
        try:
            out.append(sprint.on_prompt(sid, data, prompt))
        except Exception as exc:  # noqa: BLE001  the mode tag still prints
            print(f"{h.MARKER}: sprint: {type(exc).__name__}: {exc}", file=sys.stderr)
    if provider == "claude":
        try:
            out += governance(action, data, prompt)
        except Exception as exc:  # noqa: BLE001  the mode tag still prints
            print(f"{h.MARKER}: governance: {type(exc).__name__}: {exc}", file=sys.stderr)
    out = [line for line in out if line]
    if out:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    h.hook_safe(main)
