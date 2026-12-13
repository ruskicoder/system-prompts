"""Command line: python3 -B -m tools.skill_tune <subcommand> (spec 6.1)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import Refusal
from . import run as runs

ROOT = Path(__file__).resolve().parents[2]


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python3 -B -m tools.skill_tune",
                                description="Gated tuning of one skill against its evals.")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name: str, help_text: str, run: bool = True, parallel: bool = False) -> argparse.ArgumentParser:
        cmd = sub.add_parser(name, help=help_text)
        if run:
            cmd.add_argument("--run", required=True, help="run id")
        if parallel:
            cmd.add_argument("--max-parallel", type=int, required=True,
                             help="processes at once, at most the fan-out cap of the current power mode")
        return cmd

    cmd = add("estimate", "split, size checks and planned cost; writes only a draft split file", run=False)
    cmd.add_argument("--skill", required=True)
    cmd.add_argument("--rounds", type=int, default=3)
    cmd.add_argument("--candidates-per-round", type=int, default=1, help="1, or 2 in Normal or Surplus mode")
    cmd.add_argument("--neighbours", default="", help="up to 2 skills, comma separated, checked after a gate pass")
    cmd = add("start", "create the run and the worktree, freeze the split, run the champion", run=False, parallel=True)
    cmd.add_argument("--skill", required=True)
    cmd = add("brief", "prepare the scratch folder for the next candidate")
    cmd.add_argument("--mode", required=True, choices=runs.MODES, help="power mode from the harness tag")
    cmd = add("ingest", "read edit/, check and evaluate the candidate", parallel=True)
    cmd.add_argument("--scratch", required=True, type=Path)
    cmd.add_argument("--intent", required=True, help="the worker's statement of intent, stored as a claim")
    add("continue", "run the slots missing after an interruption", parallel=True)
    add("halt", "stop the processes this tool recorded and pause the run")
    add("gate", "fix the nominee, run the held-out slots and decide", parallel=True)
    add("status", "state, scores, budget used and the next step")
    add("bundle", "write the promotion folder and remove the worktree")
    cmd = add("classify", "override a failure class; the override is recorded in the ledger")
    cmd.add_argument("--candidate", required=True)
    cmd.add_argument("--unit", required=True)
    cmd.add_argument("--class", dest="cls", required=True)
    return p


def dispatch(args: argparse.Namespace, root: Path):
    if getattr(args, "max_parallel", 1) < 1:
        raise Refusal("bad-parallel", "--max-parallel must be at least 1")
    if args.command == "estimate":
        neighbours = tuple(n.strip() for n in args.neighbours.split(",") if n.strip())
        report = runs.estimate(root, args.skill, args.rounds, args.candidates_per_round, neighbours)
        print(json.dumps(report, indent=2))
        if report["blocking"]:
            raise Refusal(report["blocking"])
        return None
    if args.command == "start":
        return runs.status(root, runs.start(root, args.skill, args.max_parallel)["run_id"])
    if args.command == "brief":
        return {"scratch": str(runs.brief(root, args.run, args.mode)), "spawn": "skill-tuner"}
    if args.command == "ingest":
        return runs.ingest(root, args.run, args.scratch, args.intent, args.max_parallel)
    if args.command == "continue":
        runs.cont(root, args.run, args.max_parallel)
        return runs.status(root, args.run)
    if args.command == "halt":
        return {"stopped_process_groups": runs.halt(root, args.run)}
    if args.command == "gate":
        runs.gate(root, args.run, args.max_parallel)
        return runs.status(root, args.run) | {"gate": runs.Run.find(root, args.run).data["gate"]}
    if args.command == "status":
        return runs.status(root, args.run)
    if args.command == "bundle":
        return {"bundle": str(runs.bundle(root, args.run))}
    runs.classify(root, args.run, args.candidate, args.unit, args.cls)
    return {"recorded": True}


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    args = parser().parse_args(argv)
    try:
        result = dispatch(args, root)
    except Refusal as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 2
    if result is not None:
        print(json.dumps(result, indent=2))
    return 0
