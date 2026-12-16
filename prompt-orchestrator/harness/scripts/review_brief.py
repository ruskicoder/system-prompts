"""Brief and verify steps of the optional clean-room review (skills/clean-room-review.md).

`brief` resolves the exact head and base, reads the [review] config and writes the brief that a fresh
reviewer receives. `verify` reads the saved report and exits 0 only when the verdict is CLEAN and the
reviewed head equals the current head, so a push after the verdict voids the verdict.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import harness_lib as h

VERDICTS = ("CLEAN", "FINDINGS", "UNSURE")
VERDICT_LINE = re.compile(r"^\s*Verdict:\s*(CLEAN|FINDINGS|UNSURE)\s*$", re.MULTILINE)
HEAD_LINE = re.compile(r"^\s*Reviewed head:\s*([0-9a-f]{7,64})\s*$", re.MULTILINE)
MIN_PREFIX = 7

GENERIC_CHECKS = (
    "The head in this brief equals the head in the repository. State the head in the report.",
    "Compare the exact change with the original on the base, diff by diff.",
    "The claims in the merge request body match the diff.",
    "The text follows the prose and wording rules. Run the repository checker when one exists "
    "(check.py prose --added-only), otherwise read the added lines.",
    "The rules files named below hold for the change.",
    "The tests and CI results the body cites belong to the reviewed head.",
)
REWRITE_CHECKS = (
    "Numbers, negations, scope words, conditions, reasons, commands, paths, identifiers and requirement ids stay unchanged.",
    "The change deletes no decision, date, answerer or procedure step. The history keeps a replaced decision "
    "with the date of the replacement and the answerer.",
    "Waiver markers sit only on lines that state a rule.",
    "The explanations the body says were deleted match the diff.",
)


def review_config(repo: str | os.PathLike) -> dict:
    """The [review] table of the user config, overridden key by key by the nearest .harness.toml."""
    merged: dict = {}
    user = h.read_toml(h.user_config_path()).get("review")
    if isinstance(user, dict):
        merged.update(user)
    repo_config, _ = h.find_repo_config(repo)
    if isinstance(repo_config.get("review"), dict):
        merged.update(repo_config["review"])
    return merged


def run_text(cmd: list[str], cwd: str | os.PathLike) -> str:
    done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if done.returncode != 0:
        raise SystemExit(f"{' '.join(cmd[:3])} failed ({done.returncode}) {done.stderr.strip()[:200]}")
    return done.stdout.strip()


def is_github(repo: str, remote: str) -> bool:
    try:
        return "github.com" in run_text(["git", "remote", "get-url", remote], repo)
    except SystemExit:
        return False


def default_branch(repo: str, remote: str) -> str:
    """Tip sha of the remote default branch, read with git ls-remote on any host."""
    for line in run_text(["git", "ls-remote", remote, "HEAD"], repo).splitlines():
        sha, _, name = line.partition("\t")
        if name == "HEAD" and sha:
            return sha
    raise SystemExit(f"the remote {remote} reports no HEAD; pass --base")


def pr_head(repo: str, pr: str, remote: str = "origin", base: str | None = None) -> tuple[str, str]:
    """Head sha and base ref of a pull request. GitHub remotes use gh. Other hosts use refs/pull/N/head."""
    if is_github(repo, remote):
        try:
            data = json.loads(run_text(["gh", "pr", "view", str(pr), "--json", "headRefOid,baseRefName"], repo))
            return data["headRefOid"], base or data["baseRefName"]
        except SystemExit:
            pass
    ref = f"refs/pull/{pr}/head"
    found = run_text(["git", "ls-remote", remote, ref], repo).split()
    if not found:
        raise SystemExit(f"the remote {remote} has no {ref}")
    return found[0], base or default_branch(repo, remote)


def resolve(repo: str, pr: str | None, rng: str | None, remote: str = "origin",
            base: str | None = None) -> tuple[str, str, str]:
    """Return (base sha or name, head sha, label) for a PR number or a base..head range."""
    if rng:
        low, _, tip = rng.partition("..")
        if not low or not tip:
            raise SystemExit("--range needs the form BASE..HEAD")
        return run_text(["git", "rev-parse", low], repo), run_text(["git", "rev-parse", tip], repo), f"range {rng}"
    if pr:
        head, base_ref = pr_head(repo, pr, remote, base)
        for candidate in (f"{remote}/{base_ref}", base_ref):
            try:
                return run_text(["git", "rev-parse", candidate], repo), head, f"pull request {pr}"
            except SystemExit:
                continue
        return base_ref, head, f"pull request {pr}"
    raise SystemExit("give --pr N or --range BASE..HEAD")


def current_head(repo: str, pr: str | None, ref: str | None, remote: str = "origin") -> str:
    if ref:
        return run_text(["git", "rev-parse", ref], repo)
    if pr:
        return pr_head(repo, pr, remote)[0]
    raise SystemExit("give --pr N or --ref REF")


def build_brief(repo: str, pr: str | None, rng: str | None, orchestrator: str, profile: str | None,
                remote: str = "origin", base: str | None = None) -> str:
    config = review_config(repo)
    base, head, label = resolve(repo, pr, rng, remote, base)
    profile = profile or config.get("profile") or "generic"
    if profile not in ("generic", "rewrite"):
        raise SystemExit("profile must be generic or rewrite")
    checks = list(GENERIC_CHECKS) + (list(REWRITE_CHECKS) if profile == "rewrite" else [])
    rules = [str(r) for r in config.get("rules", [])]
    ledger = config.get("ledger", "")
    name = Path(repo).resolve().name
    date = datetime.date.today().isoformat()
    lines = [
        "# Clean-room review brief",
        "",
        f"Repository folder: {Path(repo).resolve()}",
        f"Change under review: {label}",
        f"Reviewed head: {head}",
        f"Reviewed base: {base}",
        f"Profile: {profile}",
        f"Live orchestrator session id: {orchestrator}",
        "",
        "You review the change above from this brief and the repository alone. You hold no builder context. "
        "Run read-only commands only and edit no file.",
        "",
        "## Checks",
    ]
    lines += [f"{i}. {text}" for i, text in enumerate(checks, 1)]
    lines += ["", "## Rules files"]
    lines += [f"- {r}" for r in rules] or ["- none named"]
    lines += [
        "",
        "## Report",
        "Return the report as text and send the report to the live orchestrator session id above. "
        "Start the report with these three lines.",
        "",
        "    Verdict: CLEAN|FINDINGS|UNSURE",
        f"    Reviewed head: {head}",
        f"    Reviewed base: {base}",
        "",
        "Then list the findings as file:line | old text | new text | check. "
        "Return UNSURE with the open question when you cannot decide.",
    ]
    if ledger:
        lines += ["", f"Ledger file for the lead to save the report: {ledger}/{date}-{name}-{pr or 'range'}.md"]
    runner = " ".join(f"{k}={config[k]}" for k in ("runner", "model", "account") if config.get(k))
    lines += ["", f"Runner config: {runner or 'unset, the lead chooses with the user'}"]
    return "\n".join(lines) + "\n"


def parse_report(text: str) -> tuple[str | None, str | None]:
    verdict, head = VERDICT_LINE.search(text), HEAD_LINE.search(text)
    return (verdict.group(1) if verdict else None, head.group(1) if head else None)


def heads_match(reviewed: str, current: str) -> bool:
    short = min(len(reviewed), len(current))
    return short >= MIN_PREFIX and reviewed[:short] == current[:short]


def verify_report(text: str, current: str) -> tuple[bool, str]:
    verdict, reviewed = parse_report(text)
    if not verdict:
        return False, "the report has no Verdict line"
    if not reviewed:
        return False, "the report has no Reviewed head line"
    if not heads_match(reviewed, current):
        return False, f"the head moved: reviewed {reviewed[:12]}, current {current[:12]}; the verdict is void"
    if verdict != "CLEAN":
        return False, f"the verdict is {verdict}; merge only on CLEAN"
    return True, f"CLEAN on head {current[:12]}"


def run(args) -> int:
    if args.review_cmd == "brief":
        orchestrator = (args.orchestrator or os.environ.get("HARNESS_ORCHESTRATOR_ID") or "").strip()
        if not orchestrator:
            print("review brief: pass --orchestrator with the live orchestrator session id "
                  "(or set HARNESS_ORCHESTRATOR_ID)", file=sys.stderr)
            return 2
        text = build_brief(args.repo, args.pr, args.range, orchestrator, args.profile, args.remote, args.base)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"wrote {args.out}")
        else:
            sys.stdout.write(text)
        return 0
    report = sys.stdin.read() if args.report == "-" else Path(args.report).read_text(encoding="utf-8")
    ok, reason = verify_report(report, current_head(args.repo, args.pr, args.ref, args.remote))
    print(("ok " if ok else "blocked ") + reason)
    return 0 if ok else 1
