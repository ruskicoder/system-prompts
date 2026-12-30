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
    harnessctl.py intent propose --restate TEXT [--path P ...] [--target T ...] [--class C ...] [--session ID]
    harnessctl.py intent show [--session ID]
    harnessctl.py decide TEXT [--undo TEXT] [--session ID]     log a choice no tool call shows
    harnessctl.py park --question TEXT [--action TEXT] [--session ID]
    harnessctl.py parked [--session ID]
    harnessctl.py risk --tool Bash --command CMD | --tool Write --file PATH [--cwd DIR]
    harnessctl.py order list | mark demand|rule|question|none WORDS | rule N | done N --proof TEXT | dropped N --proof TEXT
    harnessctl.py ledger add KIND LINE [--quote W] [--evidence REF] [--status S] | show N | path
    harnessctl.py plan load FILE --day DATE | status | done L-N --proof W | drop L-N | move L-N --at T --quote W | add ... | accept --quote W | keep N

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


def cmd_sprint(args) -> int:
    import sprint
    folder = h.find_repo_config(os.getcwd())[1] or Path.cwd()
    path = folder / ".harness.toml"
    if args.sprint_cmd in ("stand-down", "resume"):
        sid, ledger = session_ctx(args)
        stands = args.sprint_cmd == "stand-down"
        with h.lock(sid):
            ctx = ledger.Ctx(sid)
            ctx.session.setdefault("sprint", {})["stood_down"] = stands
            ctx.save()
        print(f"sprint: session {sid} {'stands down' if stands else 'resumes'}")
        if stands:
            import history
            import resources
            transcript = history.transcript_of(sid)
            items = resources.unanswered(sid, transcript)
            if items:
                print(f"leftovers to remove or keep with a reason: {resources.show(items)}")
            order = sprint.detach_order(sid, transcript)
            if order:
                print(order)
        return 0
    if args.sprint_cmd in ("on", "off"):
        if args.sprint_cmd == "on" and sprint.deadline(args.until) is None:
            print('--until needs a date like "2026-12-29 23:59"', file=sys.stderr)
            return 2
        on = args.sprint_cmd == "on"
        sprint.switch(folder, args.until if on else "", args.titles if on else "")
    cfg = sprint.settings(folder)
    print(f"sprint: {sprint.clock(cfg)} ({path})" if cfg else f"sprint: off ({path})")
    return 0


def cmd_resources(args) -> int:
    import resources
    sid = args.session or os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
    if args.resources_cmd == "sweep":
        stopped = resources.sweep(os.getcwd(), own=sid, force=True)
        print("\n".join(f"stopped {r['mb']} MB, {r['why']}: {r['title']}" for r in stopped) or "nothing to stop")
        return 0
    rows = resources.survey(h.table("resources", os.getcwd()), own=sid)
    for row in sorted(rows, key=lambda r: -r["mb"]):
        print(f"{row['mb']:>6} MB  {row['why'] or 'runs':<14} {row['title']}")
    print(f"{sum(r['mb'] for r in rows):>6} MB  in {len(rows)} sessions" if rows else "no app session found")
    return 0


def cmd_leftovers(args) -> int:
    import history
    import resources
    sid, ledger = session_ctx(args)
    if args.words[:1] == ["keep"]:
        if len(args.words) != 2 or not args.why.strip():
            print('leftovers keep needs the item id and --why "reason"', file=sys.stderr)
            return 2
        with h.lock(sid):
            ctx = ledger.Ctx(sid)
            ctx.session.setdefault("leftovers_kept", {})[args.words[1]] = args.why.strip()
            ctx.save()
        print(f"kept {args.words[1]}: {args.why.strip()}")
        return 0
    items = resources.unanswered(sid, history.transcript_of(sid))
    print("\n".join(f"{i['id']}  {i['mb']} MB  {i['what']}" for i in items) or "nothing left behind")
    return 0


def cmd_order(args) -> int:
    import history
    import orders
    cwd = os.getcwd()
    sid, _ = session_ctx(args)
    transcript = history.transcript_of(sid)  # the ledger of the session's project, from any folder
    if args.order_cmd == "list":
        print("\n".join(orders.one_line(o) for o in orders.read(cwd, transcript)["orders"][-60:]) or "no orders")
        return 0
    if args.order_cmd == "mark":
        if len(args.words) < 2 or args.words[0] not in orders.MARKS:
            print('order mark needs a kind and the words: mark demand|rule|question|deadline|none "words"',
                  file=sys.stderr)
            return 2
        data = {"session_id": sid, "cwd": cwd, "transcript_path": transcript}
        said = orders.mark(data, args.words[0], " ".join(args.words[1:]))
        print(said)
        return 0 if said.startswith("order #") and "stays listed" not in said else 2
    if len(args.words) != 1 or not args.words[0].lstrip("#").isdigit():
        print(f"order {args.order_cmd} needs the order number", file=sys.stderr)
        return 2
    number = int(args.words[0].lstrip("#"))
    if args.order_cmd == "rule":
        said = orders.as_rule({"session_id": sid, "cwd": cwd, "transcript_path": transcript}, number)
    else:
        said = orders.claim(cwd, number, args.order_cmd, args.proof, sid, transcript)
    print(said)
    return 0 if said.startswith(f"order #{number}: ") else 2


def cmd_ledger(args) -> int:
    import book
    import history
    sid, _ = session_ctx(args)
    data = {"session_id": sid, "cwd": os.getcwd(), "transcript_path": history.transcript_of(sid)}
    if args.ledger_cmd == "show":
        text = history.show(data["cwd"], data["transcript_path"], int(args.words[0])) if args.words else ""
        print(text or "no such ledger row")
        return 0 if text else 2
    if args.ledger_cmd == "path":
        print(book.render(data))
        return 0
    if len(args.words) < 1:
        print('ledger add needs a kind and a line: ledger add decision "<line>" --quote "<words>"', file=sys.stderr)
        return 2
    said = book.add_item(data, args.words[0], " ".join(args.words[1:]), args.quote, args.why, args.evidence,
                         args.status, args.replaces, args.at, args.full_force)
    print(f"ledger: added {said}" if said[:2] in [f"{k}-" for k in book.KINDS.values()] else f"ledger: {said}")
    return 0 if said[:2] in [f"{k}-" for k in book.KINDS.values()] else 2


def cmd_plan(args) -> int:
    import book
    import history
    import plan
    sid, _ = session_ctx(args)
    data = {"session_id": sid, "cwd": os.getcwd(), "transcript_path": history.transcript_of(sid)}
    word = args.words[0] if args.words else ""
    if args.plan_cmd == "status":
        print(plan.status(book.folder(data)) or "no plan is loaded")
        return 0
    if args.plan_cmd == "load":
        said = plan.load(data, word, args.day)
    elif args.plan_cmd in ("done", "drop", "move"):
        said = plan.change(data, args.plan_cmd, word, args.proof, args.at, args.quote)
    elif args.plan_cmd == "add":
        said = plan.add(data, {"time": args.time, "who": args.who, "item": args.item, "proof": args.proof,
                               "drop": args.drop_rule, "needs": args.needs}, args.quote)
    elif args.plan_cmd == "accept":
        said = plan.accept(data, args.quote)
    else:
        number = word.lstrip("#")
        said = plan.keep(data, int(number)) if number.isdigit() else "refused: keep needs the order number"
    print(said)
    if said.startswith("refused"):
        return 2
    book.render(data)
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
    p = with_session(sub.add_parser("sprint", help="deadline mode of the project in this folder"))
    p.add_argument("sprint_cmd", choices=("on", "off", "status", "stand-down", "resume"))
    p.add_argument("--until", default="", help='end of the sprint, "2026-12-29 23:59"')
    p.add_argument("--titles", default="", help="regular expression for the session titles that must not idle")
    p.set_defaults(func=cmd_sprint)
    p = with_session(sub.add_parser("resources", help="running app sessions and their memory"))
    p.add_argument("resources_cmd", nargs="?", default="show", choices=("show", "sweep"))
    p.set_defaults(func=cmd_resources)
    p = with_session(sub.add_parser("leftovers", help="what a session left running or in /tmp"))
    p.add_argument("words", nargs="*", help="nothing, or: keep <id>")
    p.add_argument("--why", default="", help="why a kept item stays")
    p.set_defaults(func=cmd_leftovers)
    p = with_session(sub.add_parser("order", help="the user's orders of this project"))
    p.add_argument("order_cmd", choices=("list", "mark", "rule", "done", "dropped"))
    p.add_argument("words", nargs="*", help="the order number, or for mark: the kind and words of the message")
    p.add_argument("--proof", default="", help="words copied from the evidence")
    p.set_defaults(func=cmd_order)
    p = with_session(sub.add_parser("ledger", help="the linked ledger of this project"))
    p.add_argument("ledger_cmd", choices=("add", "show", "path"))
    p.add_argument("words", nargs="*", help="add: the kind and the line; show: the row number")
    p.add_argument("--quote", default="", help="words the user typed or answered")
    p.add_argument("--why", default="")
    p.add_argument("--evidence", action="append", default=[], help="path[:line], commit or #PR")
    p.add_argument("--status", default="", help="for a thread: merged #N, open PR #N, in flight <branch>, ...")
    p.add_argument("--replaces", default="", help="the item number this one replaces")
    p.add_argument("--at", default="", help='for a schedule line: "2026-12-29 19:30"')
    p.add_argument("--full-force", action="store_true", help="for a schedule line: switch sprint mode on until --at")
    p.set_defaults(func=cmd_ledger)
    p = with_session(sub.add_parser("plan", help="the plan slots of this project"))
    p.add_argument("plan_cmd", choices=("load", "status", "done", "drop", "move", "add", "accept", "keep"))
    p.add_argument("words", nargs="*", help="load: the file; done, drop, move: the slot; keep: the order number")
    p.add_argument("--day", default="", help="load: the date of the first row, 2026-12-30")
    p.add_argument("--proof", default="", help="done: words copied from the evidence; add: the Proof cell")
    p.add_argument("--quote", default="", help="words the user typed or answered")
    p.add_argument("--at", default="", help='move: "21:45", "21:45 to 22:15" or "2026-12-31 08:30"')
    p.add_argument("--time", default="", help='add: "21:10 to 21:45"')
    p.add_argument("--who", default="")
    p.add_argument("--item", default="")
    p.add_argument("--drop-rule", default="")
    p.add_argument("--needs", default="", help="add: why the slot needs the user")
    p.set_defaults(func=cmd_plan)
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
