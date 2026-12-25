#!/usr/bin/env python3
"""Harness control commands used by /autosetup, the installer and the user.

    harnessctl.py show [--provider claude|codex]
    harnessctl.py set-profile --provider claude --profile claude-max [--source user]
    harnessctl.py usage --provider claude --json '<desktop usage tool output>'
    harnessctl.py codex-discover        fill codex-plus from the live model list
    harnessctl.py profiles              list installed profiles
    harnessctl.py ci-install --rules all|ID[,ID...] [--repo DIR] [--profile own|external] [--host-kind github|gitlab|forgejo] [--runner-label L] [--prose-skip GLOB ...] [--dry-run]
    harnessctl.py review brief --orchestrator ID (--pr N | --range BASE..HEAD) [--repo DIR] [--profile generic|rewrite] [--remote NAME] [--base REF] [--out FILE]
    harnessctl.py review verify --report FILE|- (--pr N | --ref REF) [--repo DIR] [--remote NAME]
    harnessctl.py rotate snapshot|check|verify|status [--session ID]
    harnessctl.py rotate wake --app-session local_ID [--session ID]     record the clear and wake of this session
    harnessctl.py rotate due | sent TOKEN                              the waker run
    harnessctl.py intent propose --restate TEXT [--path P ...] [--target T ...] [--class C ...] [--session ID]
    harnessctl.py intent show [--session ID]
    harnessctl.py decide TEXT [--undo TEXT] [--session ID]     log a choice no tool call shows
    harnessctl.py park --question TEXT [--action TEXT] [--session ID]
    harnessctl.py parked [--session ID]
    harnessctl.py risk --tool Bash --command CMD | --tool Write --file PATH [--cwd DIR]

`set-profile` re-renders the installed Claude or Codex agents for the new profile, so agent
model fields always match the active plan.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

import harness_lib as h
import render

PLAN_TO_PROFILE = {"claude": {"max": "claude-max", "pro": "claude-pro"},
                   "codex": {"plus": "codex-plus"}}
AGENT_DIRS = {"claude": Path.home() / ".claude", "codex": Path.home() / ".codex"}


def installed_agent_dir(provider: str) -> Path:
    return AGENT_DIRS[provider] / "agents"


def rerender(provider: str, profile_name: str) -> int:
    """Rewrite installed harness agents for a provider; leaves files without the marker alone."""
    target = installed_agent_dir(provider).parent
    if not (target / "agents").is_dir():
        return 0
    count = 0
    for agent in render.load_agents():
        rel, text = render.RENDERERS[provider](agent, h.load_profile(profile_name))
        path = target / rel
        if path.exists() and h.MARKER not in path.read_text(encoding="utf-8"):
            continue
        if path.exists():
            path.write_text(text, encoding="utf-8")
            count += 1
    return count


def cmd_show(args) -> int:
    profile, source = h.resolve_profile(args.provider)
    quota = h.read_quota(args.provider)
    mode = h.compute_mode(quota, profile["modes"])
    print(h.mode_tag(profile, source, mode, quota))
    print(f"profile: {profile.get('name')} ({source}); tiers: " +
          ", ".join(f"{k}={v or 'inherit'}" for k, v in profile.get("tiers", {}).items()))
    fable = profile.get("fable", {})
    print("frontier: " + ("Fable 5.1, user command only" if fable.get("included") else
                          f"{profile['tiers'].get('frontier') or 'session model'} at xhigh, user command only"
                          + (f"; Fable only with '{fable['credits_phrase']}'" if fable.get("credits_phrase") else "")))
    print(f"config: {h.user_config_path()}")
    return 0


def cmd_set_profile(args) -> int:
    if not h.load_profile(args.profile):
        print(f"unknown profile '{args.profile}'; installed: {', '.join(list_profiles())}", file=sys.stderr)
        return 2
    cfg = h.user_config()
    cfg.setdefault("profiles", {})[args.provider] = args.profile
    cfg["plan_source"] = args.source
    cfg["plan_set_at"] = dt.date.today().isoformat()
    path = h.write_user_config(cfg)
    changed = rerender(args.provider, args.profile) if args.provider in AGENT_DIRS else 0
    print(f"{args.provider} profile set to {args.profile} ({args.source}) in {path}; "
          f"{changed} installed agent file(s) re-rendered")
    return cmd_show(argparse.Namespace(provider=args.provider))


def parse_usage(raw: dict) -> tuple[str | None, dict, dict | None]:
    plan_obj = raw.get("plan", raw)
    plan = plan_obj.get("plan") if isinstance(plan_obj, dict) else None
    windows, fable = {}, None
    for win in (plan_obj.get("windows") if isinstance(plan_obj, dict) else None) or []:
        label = str(win.get("label", "")).lower()
        resets = win.get("resetsAt")
        try:
            resets_at = dt.datetime.fromisoformat(str(resets).replace("Z", "+00:00")).timestamp()
        except ValueError:
            resets_at = None
        entry = {"used": float(win.get("percentUsed", 0)), "resets_at": resets_at}
        if "fable" in label:
            fable = entry
        elif "5-hour" in label or "five" in label or "session" in label:
            windows["five_hour"] = entry
        elif "weekly" in label and ("all" in label or "fable" not in label) and "seven_day" not in windows:
            windows["seven_day"] = entry
    return plan, windows, fable


def cmd_usage(args) -> int:
    plan, windows, fable = parse_usage(json.loads(args.json))
    h.write_quota(args.provider, windows, "usage-tool", plan=(plan or "").lower() or None, fable=fable)
    suggested = PLAN_TO_PROFILE.get(args.provider, {}).get((plan or "").lower())
    print(json.dumps({"plan": plan, "suggested_profile": suggested, "windows": windows, "fable": fable}))
    return 0


def cmd_codex_discover(args) -> int:
    import codex_bridge
    models = codex_bridge.list_models()
    snapshot = codex_bridge.read_rate_limits()
    h.write_quota("codex", codex_bridge.windows_from(snapshot), "codex", plan=snapshot.get("planType"))
    configured = h.read_toml(Path.home() / ".codex" / "config.toml").get("model")
    names = [m.get("model") or m.get("id") for m in models]
    default = configured or next((m.get("model") for m in models if m.get("isDefault")), names[0] if names else "")
    path = h.profiles_dir() / "codex-plus.toml"
    profile = h.read_toml(path)
    profile["available"] = names
    tiers = profile.setdefault("tiers", {})
    for tier in ("frontier", "lead", "worker", "light"):
        if not tiers.get(tier) or tiers[tier] not in names:
            tiers[tier] = default
    profile["efforts"] = {m.get("model") or m.get("id"): [e.get("reasoningEffort", e) if isinstance(e, dict) else e
                                                         for e in m.get("supportedReasoningEfforts", [])]
                          for m in models}
    header = "".join(line + "\n" for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("#"))
    path.write_text(header + h.dump_toml(profile), encoding="utf-8")
    print(json.dumps({"plan": snapshot.get("planType"), "configured": configured, "available": names,
                      "tiers": tiers}, indent=2))
    return 0


def list_profiles() -> list[str]:
    return sorted(p.stem for p in h.profiles_dir().glob("*.toml"))


def cmd_ci_install(args) -> int:
    import ci_install
    return ci_install.run(args)


def cmd_review(args) -> int:
    import review_brief
    return review_brief.run(args)


def session_ctx(args):
    """The session the command acts on: --session, else the id Claude Code puts in tool shells."""
    import ledger
    sid = args.session or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        raise SystemExit("no session id: pass --session <id>")
    return sid, ledger


def cmd_waker(args) -> int:
    """`rotate due` and `rotate sent`. They act on the recorded entries, not on the calling session."""
    import rotation
    import wake
    if args.rotate_cmd == "sent":
        wake.sent(args.token)
        print("recorded")
        return 0
    entry, waiting = wake.due(wake.WAIT if args.wait is None else args.wait)
    if not entry:
        print("nothing to wake" + (": a session was not cleared in time" if waiting else "") + ". End your reply.")
        return 0
    print(f"1. Load {wake.SEND_TOOL} with ToolSearch. Call it with session_id \"{entry['app_session']}\" and exactly "
          f"this message on one line.\n{wake.message(entry)}\n"
          f"2. Run {rotation.ctl()} rotate sent {entry['token']}\n"
          f"3. Run {rotation.ctl()} rotate due again.")
    return 0


def cmd_rotate(args) -> int:
    import rotation
    if args.rotate_cmd in ("due", "sent"):
        return cmd_waker(args)
    sid, ledger = session_ctx(args)
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        if args.rotate_cmd == "snapshot":
            try:
                path = rotation.snapshot(ctx)
            except ValueError as exc:
                print(exc, file=sys.stderr)
                return 2
            ctx.save()
            print(f"lineage: {ctx.lineage['id']}\ncharter: {(ctx.ldir / 'charter.md').as_posix()}\n"
                  f"handover: {path.as_posix()}\ntakeover line: {rotation.takeover_line(ctx.lineage['id'])}")
            return 0
        if args.rotate_cmd == "check":
            problems = rotation.check(ctx)
            print("\n".join(["handover rejected:", *problems]) if problems else
                  f"handover ready. Takeover line: {rotation.takeover_line(ctx.lineage['id'])}")
            return 1 if problems else 0
        if args.rotate_cmd == "wake":
            problem = rotation.record_wake(ctx, args.app_session)
            print(problem or "wake recorded. Go on with step 5.")
            return 1 if problem else 0
        if args.rotate_cmd == "verify":
            ok, lines = rotation.verify(ctx)
            ctx.save()
            print("\n".join(lines))
            return 0 if ok else 1
        print(json.dumps({"lineage": (ctx.lineage or {}).get("id"), "folder": str(ctx.ldir or ""),
                          "window": ctx.session.get("window"), "handed_over": rotation.handed_over(ctx),
                          "stage": ctx.rot.get("stage"), "upper": bool(ctx.scope.get("upper")),
                          "tokens": rotation.context_tokens(ctx.session.get("transcript"))}, indent=2))
        return 0


def cmd_intent(args) -> int:
    import intent
    sid, ledger = session_ctx(args)
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        if args.intent_cmd == "propose":
            cfg = h.table("intent", ctx.session.get("cwd"))
            contract = intent.propose(ctx.scope, args.restate, args.path, args.target, args.cls,
                                      cfg["max_scope_entries"])
            ctx.save()
            print("recorded. Show the user this restatement in your reply: " + args.restate)
            if contract["needs_yes"]:
                print("The scope is wide or widened: ask for a yes and end your turn.")
            if not ctx.ldir:
                print("note: contracts gate sessions that have a role ('harness role: <name>').")
            return 0
        print(json.dumps(ctx.scope.get("contract"), indent=2))
        return 0


def cmd_decide(args) -> int:
    sid, ledger = session_ctx(args)
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        row = ledger.add_decision(ctx, args.text, 2, source="model", undo=args.undo)
        ctx.save()
    print(f"logged {row['id']}")
    return 0


def cmd_park(args) -> int:
    sid, ledger = session_ctx(args)
    with h.lock(sid):
        ctx = ledger.Ctx(sid)
        item = ledger.park(ctx, args.question, args.action)
        ctx.save()
    print(f"parked {item['id']}")
    return 0


def cmd_parked(args) -> int:
    sid, ledger = session_ctx(args)
    rows = ledger.parked(ledger.Ctx(sid))
    print("\n".join(f"{r['id']} [{r['state']}] {r['question']}" + (f" -> {r['reply']}" if r['reply'] else "")
                    for r in rows) or "nothing parked")
    return 0


def cmd_risk(args) -> int:
    import risk
    tool_input = {"command": args.command} if args.command is not None else {"file_path": args.file}
    verdict = risk.evaluate(args.tool, tool_input, args.cwd or os.getcwd())
    print(verdict.line())
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("show")
    p.add_argument("--provider", default="claude", choices=("claude", "codex"))
    p.set_defaults(func=cmd_show)
    p = sub.add_parser("set-profile")
    p.add_argument("--provider", default="claude", choices=("claude", "codex"))
    p.add_argument("--profile", required=True)
    p.add_argument("--source", default="user", choices=("user", "usage-tool", "codex", "installer"))
    p.set_defaults(func=cmd_set_profile)
    p = sub.add_parser("usage")
    p.add_argument("--provider", default="claude", choices=("claude", "codex"))
    p.add_argument("--json", required=True)
    p.set_defaults(func=cmd_usage)
    sub.add_parser("codex-discover").set_defaults(func=cmd_codex_discover)
    sub.add_parser("profiles").set_defaults(func=lambda a: print("\n".join(list_profiles())) or 0)
    p = sub.add_parser("ci-install")
    p.add_argument("--repo", default=".")
    p.add_argument("--rules", required=True, help="rules that gate: all, or rule ids and prefixes, comma separated")
    p.add_argument("--profile", choices=("own", "external"), help="override the ownership check")
    p.add_argument("--host-kind", choices=("github", "gitlab", "forgejo"), help="override the host detected from the origin URL")
    p.add_argument("--runner-label", help="runs-on label of the Forgejo runner (default docker)")
    p.add_argument("--prose-skip", action="append", default=[], metavar="GLOB",
                   help="path glob of generated markup that skips the Addendum A shapes (repeatable); hard rules stay")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_ci_install)
    p = sub.add_parser("review", help="optional clean-room review: brief and verify")
    rsub = p.add_subparsers(dest="review_cmd", required=True)
    q = rsub.add_parser("brief")
    q.add_argument("--repo", default=".")
    q.add_argument("--pr")
    q.add_argument("--range", help="BASE..HEAD instead of a pull request")
    q.add_argument("--orchestrator", help="live orchestrator session id the reviewer reports to")
    q.add_argument("--profile", choices=("generic", "rewrite"))
    q.add_argument("--remote", default="origin", help="git remote that holds the pull request")
    q.add_argument("--base", help="base ref or sha when the host gives no base (default the remote HEAD)")
    q.add_argument("--out")
    q = rsub.add_parser("verify")
    q.add_argument("--repo", default=".")
    q.add_argument("--report", required=True, help="report file, or - for stdin")
    q.add_argument("--pr")
    q.add_argument("--ref", help="git ref of the current head instead of a pull request")
    q.add_argument("--remote", default="origin", help="git remote that holds the pull request")
    p.set_defaults(func=cmd_review)
    def with_session(command):
        command.add_argument("--session", help="default: CLAUDE_CODE_SESSION_ID")
        return command

    p = with_session(sub.add_parser("rotate", help="handover snapshot, check, clear and wake, verify and status"))
    p.add_argument("rotate_cmd", choices=("snapshot", "check", "wake", "due", "sent", "verify", "status"))
    p.add_argument("token", nargs="?", default="")
    p.add_argument("--app-session", default="")
    p.add_argument("--wait", type=float, help="seconds `due` waits for a clear")
    p.set_defaults(func=cmd_rotate)
    p = with_session(sub.add_parser("intent", help="record or show the intent contract"))
    p.add_argument("intent_cmd", choices=("propose", "show"))
    p.add_argument("--restate", default="")
    p.add_argument("--path", action="append", default=[])
    p.add_argument("--target", action="append", default=[])
    p.add_argument("--class", dest="cls", action="append", default=[])
    p.set_defaults(func=cmd_intent)
    p = with_session(sub.add_parser("decide", help="log a decision no tool call shows"))
    p.add_argument("text")
    p.add_argument("--undo", default="")
    p.set_defaults(func=cmd_decide)
    p = with_session(sub.add_parser("park", help="park a question for the user"))
    p.add_argument("--question", required=True)
    p.add_argument("--action", default="")
    p.set_defaults(func=cmd_park)
    with_session(sub.add_parser("parked")).set_defaults(func=cmd_parked)
    p = sub.add_parser("risk", help="print the blast radius of one call")
    p.add_argument("--tool", default="Bash")
    p.add_argument("--command")
    p.add_argument("--file")
    p.add_argument("--cwd")
    p.set_defaults(func=cmd_risk)
    args = parser.parse_args(argv)
    if args.cmd == "intent" and args.intent_cmd == "propose" and not args.restate.strip():
        parser.error("intent propose needs --restate")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
