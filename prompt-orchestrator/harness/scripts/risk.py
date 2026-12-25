"""Blast radius of one tool call: five factors and a tier, from a rule table with no model call.

    evaluate(tool, tool_input, cwd, contract) -> Verdict

Tier 0 is read-only, 1 has factors at 0, 2 has a factor at 1, 3 has a factor at 2 or touches a
critical path. `contract` is None where contracts do not apply, {} for a lineage session without a
confirmed one, else {"paths": [...]}. The Bash table guards against accidents. A script can evade it.
"""
from __future__ import annotations

import glob
import os
import re
import shlex
import subprocess
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path

import harness_lib as h

FACTORS = ("reversibility", "reach", "outward", "data_loss", "scope")
LINEAGE_FILES = re.compile(r"(charter|\d{3}-handover|\d{3}-receipt)\.md\Z")
CONTROL_PATHS = ("**/.harness.toml", "**/.claude/settings*.json", "**/.claude/hooks/**")
CLAUDE_CONTROL = ("settings*.json", "hooks/**", "agents/**", "skills/**", "commands/**", "plugins/**",
                  "workflows/**", "CLAUDE.md", "AGENTS.md", "HARNESS.md")
OWN_CTL = ("rotate", "intent", "decide", "park", "parked", "risk", "show", "profiles")
NO_UNDO = "none from this machine"
BACKUP_MAX = 10 * 1024 * 1024


def words(text: str) -> frozenset:
    return frozenset(text.split())


@dataclass
class Verdict:
    factors: dict = field(default_factory=lambda: dict.fromkeys(FACTORS, 0))
    classes: set = field(default_factory=set)
    target: str = ""
    undo: str = ""
    critical: str = ""
    readonly: bool = False
    floor: int = 0
    writes: list = field(default_factory=list)   # paths that count for drift
    unknown: bool = False
    free: bool = False                           # own place: the intent gate never asks about it
    backup: list = field(default_factory=list)   # files the gate copies before the call overwrites them

    @property
    def tier(self) -> int:
        worst = max(self.factors.values())
        if self.critical or worst >= 2:
            computed = 3
        elif worst == 1:
            computed = 2
        else:
            computed = 0 if self.readonly else 1
        return max(computed, self.floor)

    def line(self) -> str:
        parts = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in self.factors.items())
        crit = f"; critical path {self.critical}" if self.critical else ""
        return f"T{self.tier} blast radius ({parts}{crit}): {self.target}"


@dataclass
class Env:
    cwd: Path
    home: Path
    contract: dict | None = None
    created: frozenset = frozenset()
    critical: tuple = ()
    lineage_dir: Path | None = None
    lineage_base: Path | None = None
    unknown_tier: int = 2
    rules: tuple = ()


def make(rev=0, reach=0, out=0, data=0, scope=0, **kw) -> Verdict:
    return Verdict(factors=dict(zip(FACTORS, (rev, reach, out, data, scope))), **kw)


def read_only(target: str = "") -> Verdict:
    return make(target=target, readonly=True)


def command_verdict(where: str, classes=(), *, target: str, undo: str = NO_UNDO) -> Verdict:
    """A tier 3 command: `remote` leaves the machine, `local` destroys data here."""
    remote = where == "remote"
    return make(2, 2 if remote else 1, 2 if remote else 0, 2 if "delete" in classes else 0,
                2 if remote else 0, classes=set(classes), target=target, undo=undo)


def machine(target: str, undo: str = NO_UNDO, data: int = 2, **kw) -> Verdict:
    """A tier 3 change to this machine, outside the work."""
    return make(2, 1, 0, data, 2, target=target, undo=undo, **kw)


def local_write(target: str, undo: str = "check git status", **kw) -> Verdict:
    return make(rev=1, target=target, undo=undo, **kw)


def unknown(target: str, env: Env) -> Verdict:
    return make(target=target, classes={"exec"}, floor=env.unknown_tier, unknown=True, undo="check git status")


def forging(target: str) -> Verdict:
    return machine(f"{target} (can write harness state)", classes={"harness"})


def combine(verdicts: list[Verdict]) -> Verdict:
    if not verdicts:
        return read_only()
    lead = max(verdicts, key=lambda v: v.tier)
    return Verdict(
        factors={k: max(v.factors[k] for v in verdicts) for k in FACTORS},
        classes=set().union(*(v.classes for v in verdicts)),
        target=lead.target, undo=lead.undo,
        critical=next((v.critical for v in verdicts if v.critical), ""),
        readonly=all(v.readonly for v in verdicts),
        floor=max(v.floor for v in verdicts),
        writes=[p for v in verdicts for p in v.writes],
        unknown=any(v.unknown for v in verdicts),
        free=any(v.free for v in verdicts) and all(v.free or v.readonly for v in verdicts),
        backup=[p for v in verdicts for p in v.backup])


# ---------------------------------------------------------------- paths

def resolve(path: str, cwd: Path) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(path))
    return Path(os.path.realpath(expanded if os.path.isabs(expanded) else os.path.join(cwd, expanded)))


def under(path: Path, folder) -> bool:
    if not folder:
        return False
    base = Path(os.path.realpath(folder))
    return path == base or base in path.parents


def common_dir(root: Path) -> Path:
    """The repository a worktree belongs to, so its worktrees compare equal."""
    dot = root / ".git"
    if dot.is_file():
        try:
            gitdir = dot.read_text(encoding="utf-8").split("gitdir:", 1)[1].strip()
        except (OSError, IndexError):
            return dot
        return Path(os.path.realpath(root / gitdir)).parent.parent
    return Path(os.path.realpath(dot))


def home_root(env: Env) -> Path:
    home = Path(os.path.realpath(env.home))
    return h.git_root(home) or home


def same_repo(root: Path | None, env: Env) -> bool:
    return bool(root) and common_dir(root) == common_dir(home_root(env))


def temp_dirs() -> list[str]:
    return ["/tmp", "/var/tmp", "/dev/shm", tempfile.gettempdir()]


def locate(path: Path, env: Env) -> tuple[str, Path | None]:
    """(place, repository root of the path). Own places come before the temp and repository checks."""
    root = h.git_root(path)
    claude = Path.home() / ".claude"
    if LINEAGE_FILES.match(path.name) and (under(path, env.lineage_dir) or under(path, env.lineage_base)):
        return "lineage", None
    if any(under(path, p) for p in (h.data_home(), h.state_dir(), h.config_dir(), env.lineage_base)):
        return "protected", None
    if under(path, claude):
        rel = path.relative_to(os.path.realpath(claude)).as_posix()
        if re.match(r"(projects/[^/]+/memory|plans)/", rel):
            return "memory", None
        if h.matches_any(rel, CLAUDE_CONTROL):
            return "protected", None
    if under(path, Path.home() / ".config" / "Claude" / "side-session-notes"):
        return "memory", None
    if path.name == ".claude.json" or under(path, Path.home() / ".codex"):
        return "protected", None
    if same_repo(root, env):
        return "own", root
    if under(path, home_root(env)):
        return "own", root or home_root(env)
    if any(under(path, tmp) for tmp in temp_dirs()):
        return "scratch", None
    return ("other-repo", root) if root else ("outside", None)


def git(root: Path, *args) -> str | None:
    """Output of a git call, or None when it fails."""
    try:
        proc = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def tracked(path: Path) -> bool:
    root = h.git_root(path.parent)
    return bool(root and git(root, "ls-files", "--", str(path)))


def restorable(path: Path) -> bool:
    """Tracked, with nothing untracked, ignored or modified under it."""
    return tracked(path) and git(h.git_root(path.parent), "status", "--porcelain", "--ignored", "--", str(path)) == ""


def in_contract(path: Path, env: Env) -> bool:
    entries = (env.contract or {}).get("paths", [])
    if not entries:
        return bool(env.contract)
    own = h.git_root(path)
    roots = [home_root(env), *([own] if same_repo(own, env) else [])]
    for entry in entries:
        for root in roots:
            full = entry if os.path.isabs(entry) else os.path.join(root, entry)
            if h.glob_regex(full).match(str(path)) if any(c in entry for c in "*?") else under(path, full):
                return True
    return False


def ignored_verdict(v: Verdict, path: Path, rel: str, mode: str, mine: bool) -> Verdict:
    """A git-ignored file in the work: routine, never asked. An overwrite keeps a copy first."""
    v.writes, v.free, v.factors["scope"] = [], True, 0
    v.undo = f"delete {rel}"
    if os.path.lexists(path) and not mine and path.is_file():
        v.factors.update(reversibility=1, data_loss=1)
        v.undo = "edit the file back"
        if mode == "overwrite":
            if path.stat().st_size <= BACKUP_MAX:
                v.backup = [str(path)]
            else:
                v.factors.update(reversibility=2, data_loss=2)
                v.classes.add("delete")
                v.free, v.undo = False, "no git copy of the old content"
    return v


def path_verdict(raw: str, env: Env, mode: str) -> Verdict:
    """mode is create, edit, overwrite or delete."""
    path = resolve(raw, env.cwd)
    place, root = locate(path, env)
    exists = os.path.lexists(path)
    mine = str(path) in env.created
    target = f"{mode} {path}"
    delete = mode == "delete"
    if place == "protected":
        return make(2, 1, 0, 2, 2, target=target, classes={"harness"}, undo="restore from a backup")
    if place == "memory" and delete and exists:
        return make(1, 1, data=2, target=target, classes={"delete"})
    if place in ("lineage", "memory", "scratch"):
        lost = place == "scratch" and delete and exists and not mine
        return make(data=1 if lost else 0, target=target, free=True)
    rel = path.relative_to(root).as_posix() if root and under(path, root) else path.as_posix().lstrip("/")
    critical = rel if h.matches_any(rel, (*env.critical, *CONTROL_PATHS)) else ""
    v = make(target=target, critical=critical, writes=[str(path)])
    if place == "own":
        if not delete and root and git(root, "check-ignore", "-q", "--", str(path)) is not None:
            return ignored_verdict(v, path, rel, mode, mine)
        v.factors["scope"] = 0 if env.contract is None or in_contract(path, env) else 1
        v.undo = f"git checkout -- {rel}" if exists else f"delete {rel}"
    else:
        v.factors.update(reach=1, scope=2 if place == "other-repo" else 1)
        v.undo = f"restore {path}" if exists else f"delete {path}"
    if not exists:
        v.factors["reversibility"] = 0 if place == "own" else 1
    elif delete:
        v.undo = f"git checkout -- {rel}" if place == "own" else NO_UNDO
        if mine:
            v.factors.update(reversibility=1, data_loss=1)
        elif restorable(path):
            v.factors["reversibility"] = 1
        else:
            v.factors.update(reversibility=2, data_loss=2)
            v.classes.add("delete")
            v.undo = NO_UNDO
    elif place == "outside" and not mine:
        v.factors.update(reversibility=2, data_loss=2)
        v.classes.add("delete")
        v.undo = NO_UNDO
    elif not mine and path.is_file() and not tracked(path):
        lost = 2 if mode == "overwrite" else 1
        v.factors.update(reversibility=lost, data_loss=lost)
        if lost == 2:
            v.classes.add("delete")
        v.undo = "no git copy of the old content"
    return v


# ---------------------------------------------------------------- command tables

READ_VERBS = words("""ls cat head tail less more grep egrep fgrep rg wc file stat du df pwd echo printf which type
whoami id date uname hostname printenv ps top free uptime diff cmp comm uniq cut tr paste join jq tree realpath
readlink basename dirname sha256sum sha1sum md5sum cksum true false test [ [[ cd pushd popd sleep nl column xxd
od hexdump strings man help history seq expr bc yes read export set unset local declare lsof ss netstat dig
nslookup ping for case esac fi done return exit break continue wait jobs shellcheck cloc tokei nproc lscpu lsblk
vmstat iostat journalctl ssh-keygen""")
TEST_VERBS = words("pytest tox nox jest vitest mocha eslint ruff mypy tsc flake8 pylint phpunit rspec")
TEST_SUBCOMMANDS = {
    "cargo": words("test build check clippy fmt doc"), "go": words("test build vet fmt"),
    "make": words("test check lint build all verify validate"), "just": words("test check lint verify"),
    "mvn": words("test compile package verify"), "gradle": words("test build check"),
    "gradlew": words("test build check"), "dotnet": words("test build"),
    "terraform": words("plan show validate fmt init output"), "tofu": words("plan show validate init"),
}
PACKAGE_INSTALL = {"npm": words("install ci i add update"), "pnpm": words("install add update"),
                   "yarn": words("install add upgrade"), "cargo": words("add update install"),
                   "go": words("get mod install"), "uv": words("sync add pip"), "bundle": words("install"),
                   "pip": words("install uninstall"), "pip3": words("install uninstall")}
# Subcommands that only look, per command.
READ_SUBCOMMANDS = {
    **dict.fromkeys(("kubectl", "helm"), words("get describe logs version config top explain list status template "
                                               "lint history")),
    **dict.fromkeys(("apt", "apt-get", "dnf", "yum", "pacman", "brew", "snap", "apk", "zypper"),
                    words("list search show info policy")),
    "systemctl": words("status is-active is-enabled show cat list-units list-unit-files list-timers"),
    **dict.fromkeys(("npm", "pnpm", "yarn"), words("ls list view outdated audit why")),
}
SYSTEM_DANGER = words("shutdown reboot halt poweroff mkfs fdisk parted wipefs iptables nft ufw mount umount "
                      "useradd userdel usermod passwd visudo sysctl")
WRAPPERS = words("time nice nohup command exec stdbuf setsid ionice timeout env xargs npx bunx")
RUNNER_PREFIXES = (["bundle", "exec"], ["poetry", "run"], ["uv", "run"], ["pnpm", "exec"], ["pnpm", "dlx"],
                   ["yarn", "dlx"])
KEYWORDS = words("if then else elif while until do { } !")
# Commands whose arguments name targets: a deploy, release or publish target ships something.
TARGET_RUNNERS = words("make just task mvn gradle gradlew rake invoke inv")
SCRIPT_RUNNERS = words("npm pnpm yarn bun cargo poetry uv hatch")
SHIP_TARGET_RE = re.compile(r"(?:^|[-_:.])(deploy|release|publish)(?:$|[-_:.])", re.I)
TEST_SCRIPT_RE = re.compile(r"(?:run[_-])?(?:tests?|check|verify|lint|validate)(?:[_-]\w+)*\.(?:py|sh)\Z")
# These match at the start of a command, so words quoted to grep or echo are not commands.
RELEASE_RE = re.compile(r"(?:(?:npm|pnpm|yarn|cargo) publish|twine upload|gem push|docker push|goreleaser)\b")
DEPLOY_RE = re.compile(
    r"(?:(?:terraform|tofu) (?:apply|destroy|import|state (?:rm|mv|push))|pulumi (?:up|destroy)"
    r"|kubectl (?:apply|delete|create|replace|patch|scale|rollout|edit|exec|drain|cordon|annotate|label|set)"
    r"|helm (?:install|upgrade|uninstall|rollback)|(?:serverless|sls|sam) deploy|cdk (?:deploy|destroy)"
    r"|vercel\b|netlify deploy|firebase deploy|ansible(?:-playbook)?\b|fly(?:ctl)? (?:deploy|destroy)|heroku\b"
    r"|(?:gcloud|az) .*\b(?:create|delete|deploy|update|set|start|stop|add|remove)\b|docker (?:stack|service)\b)")
MIGRATION_RE = re.compile(r"(?:alembic (?:upgrade|downgrade)|prisma (?:migrate|db push)|(?:rails|rake) db:"
                          r"|(?:python[\d.]* )?\S*manage\.py (?:migrate|flush)|knex migrate|sequelize db:|flyway\b"
                          r"|liquibase\b)")
DB_CLIENTS = words("psql mysql mariadb sqlite3 mongosh mongo redis-cli")
DB_WRITE_RE = re.compile(r"(?i)\b(?:drop|delete|truncate|update|alter|insert|flushall|flushdb|remove\()\b")
# Running a hook script by hand, or importing the state modules, would let the model forge a grant.
HOOK_SCRIPT_RE = re.compile(r"(?:\A|/)(?:mode_hook|audit_gate|fable_gate|verify_gate)\.py\Z"
                            r"|(?:harness|prompt-orchestrator)[^\s'\"]*/scripts/gate\.py\Z")
STATE_IMPORT_RE = re.compile(r"\b(?:import|from) +(?:ledger|rotation|mode_hook)\b")
FETCHED_SCRIPT_RE = re.compile(r"\s*\$\(\s*(?:curl|wget)\b")
HEREDOC_RE = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_]\w*)\1([^\n]*)\n(.*?)^[ \t]*\2[ \t]*$", re.S | re.M)
SEPARATORS = set(";&|()\n")


# ---------------------------------------------------------------- shell syntax

def substitutions(text: str) -> list[str]:
    """The commands inside `$(...)` and backticks. Single quotes and comments keep text literal."""
    found, i, single, double = [], 0, False, False
    while i < len(text):
        char = text[i]
        if char == "\\" and not single:
            i += 2
            continue
        if char == "'" and not double:
            single = not single
        elif char == '"' and not single:
            double = not double
        elif char == "#" and not (single or double) and (i == 0 or text[i - 1] in " \t\n;&|("):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            continue
        elif not single and text.startswith("$(", i) and not text.startswith("$((", i):
            depth, end = 1, i + 2
            while end < len(text) and depth:
                depth += {"(": 1, ")": -1}.get(text[end], 0)
                end += 1
            found.append(text[i + 2:end - 1])
            i = end
            continue
        elif not single and char == "`" and text.find("`", i + 1) > i:
            end = text.find("`", i + 1)
            found.append(text[i + 1:end])
            i = end + 1
            continue
        i += 1
    return found


def tokenize(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def split_segments(tokens: list[str]):
    """Yield (words, redirects, piped) per simple command."""
    parts, redirects, piped = [], [], False
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token and set(token) <= SEPARATORS:
            if parts or redirects:
                yield parts, redirects, piped
            parts, redirects, piped = [], [], token == "|"
        elif token and set(token) <= set("<>&|") and ("<" in token or ">" in token):
            following = tokens[i + 1] if i + 1 < len(tokens) else ""
            if parts and parts[-1].isdigit():
                parts.pop()
            if ">" in token and not (token.endswith("&") and (following.isdigit() or following == "-")):
                redirects.append((">>" in token, following))
            i += 1
        else:
            parts.append(token)
        i += 1
    if parts or redirects:
        yield parts, redirects, piped


def plain(args: list[str]) -> list[str]:
    return [a for a in args if not a.startswith("-")]


def has_flag(args: list[str], *names: str) -> bool:
    for arg in args:
        for name in names:
            if arg == name or arg.startswith(name + "="):
                return True
            if len(name) == 2 and name[0] == "-" and re.fullmatch(r"-[A-Za-z]+", arg) and name[1] in arg:
                return True
    return False


def without_values(args: list[str], *flags: str) -> list[str]:
    """Drop the named options together with their values."""
    out, skip = [], False
    for arg in args:
        if skip or arg.split("=", 1)[0] in flags:
            skip = not skip and "=" not in arg
            continue
        out.append(arg)
    return out


def expand(raw: str, env: Env) -> list[str]:
    if not any(c in raw for c in "*?["):
        return [raw]
    full = raw if os.path.isabs(os.path.expanduser(raw)) else os.path.join(env.cwd, raw)
    return glob.glob(os.path.expanduser(full)) or [raw]


# ---------------------------------------------------------------- command families

def delete_verdict(args: list[str], env: Env) -> Verdict:
    out = []
    for raw in plain(args):
        if "$" in raw:
            out.append(command_verdict("local", {"delete"}, target=f"delete {raw} (unresolved variable)"))
            continue
        for item in expand(raw, env):
            path = resolve(item, env.cwd)
            whole = (path in (Path("/"), Path(os.path.realpath(Path.home())), home_root(env))
                     or (path == h.git_root(path) and same_repo(path, env)))
            out.append(command_verdict("local", {"delete"}, target=f"delete {path}") if whole
                       else path_verdict(item, env, "delete"))
    return combine(out) if out else local_write("delete")


GIT_READ = words("status log diff show rev-parse ls-files ls-remote describe blame grep cat-file merge-base "
                 "rev-list shortlog name-rev for-each-ref show-ref check-ignore diff-tree whatchanged "
                 "count-objects var version help")


def git_effect(sub: str, rest: list[str], dirty) -> str:
    """read, plain (tier 1), local (tier 2), discard, commit, machine, push or forced."""
    first = rest[:1]
    if sub in GIT_READ:
        return "read"
    if sub == "push":
        forced = has_flag(rest, "-f", "--force", "--force-with-lease", "--delete", "-d", "--mirror", "--prune") \
            or any(a.startswith((":", "+")) for a in plain(rest))
        return "read" if has_flag(rest, "--dry-run", "-n") else "forced" if forced else "push"
    if sub == "commit":
        return "commit"
    if sub == "reset":
        return "discard" if has_flag(rest, "--hard", "--merge", "--keep") else "local"
    if sub == "clean":
        return "read" if has_flag(rest, "-n", "--dry-run") else "discard"
    if sub in ("filter-branch", "filter-repo") or (sub == "reflog" and first in (["expire"], ["delete"])) \
            or (sub == "update-ref" and has_flag(rest, "-d")) or (sub == "gc" and has_flag(rest, "--prune")):
        return "discard"
    if sub in ("restore", "checkout", "switch"):
        if sub != "restore" and has_flag(rest, "-f", "--force", "--discard-changes"):
            return "discard"
        paths = rest[rest.index("--") + 1:] if "--" in rest else \
            plain(rest) if sub == "restore" else [p for p in plain(rest) if p == "."]
        if sub == "restore" and has_flag(rest, "--staged", "-S") and not has_flag(rest, "--worktree", "-W"):
            paths = []
        return "discard" if paths and dirty(paths) else "plain"
    if sub == "stash":
        return "read" if first in (["list"], ["show"]) else "discard" if first in (["drop"], ["clear"]) else "plain"
    if sub == "branch":
        if has_flag(rest, "-D"):
            return "discard"
        if has_flag(rest, "-d", "--delete", "-m", "-M", "--move"):
            return "local"
        return "plain" if plain(rest) else "read"
    if sub == "tag":
        return "read" if not rest or has_flag(rest, "-l", "--list", "--contains", "--points-at") else "local"
    if sub == "reflog" or (sub == "remote" and first not in (["add"], ["set-url"], ["remove"], ["rm"], ["rename"])):
        return "read"
    if sub == "config":
        if has_flag(rest, "--get", "--list", "-l", "--get-all", "--get-regexp") or len(plain(rest)) < 2:
            return "read"
        return "machine" if has_flag(rest, "--global", "--system") else "local"
    if sub == "worktree":
        return "read" if first == ["list"] else "discard" if has_flag(rest, "-f", "--force") else "local"
    if sub == "rm":
        return "discard" if has_flag(rest, "-f", "--force") else "local"
    return "plain" if sub in ("add", "init", "fetch") else "local"


def git_verdict(args: list[str], env: Env) -> Verdict:
    cwd = env.cwd
    while args and args[0].startswith("-"):
        flag = args.pop(0)
        if flag in ("-C", "-c") and args:
            value = args.pop(0)
            if flag == "-C":
                cwd = resolve(value, cwd)
    if not args:
        return read_only("git")
    target = " ".join(["git", *args])[:160]
    root = h.git_root(cwd)
    effect = git_effect(args[0], args[1:],
                        lambda paths: root is None or git(cwd, "status", "--porcelain", "--", *paths) != "")
    if effect == "read":
        return read_only(target)
    if effect in ("push", "forced"):
        return command_verdict("remote", {"push", "delete"} if effect == "forced" else {"push"}, target=target)
    if effect == "machine":
        return machine(target, "edit the config back")
    changes = set() if args[0] == "fetch" else {"git"}  # the verify stage counts these as writes
    v = {"plain": lambda: make(target=target, classes=changes),
         "local": lambda: local_write(target, "git reflog, then git reset", classes={"git"}),
         "discard": lambda: command_verdict("local", {"delete"}, target=target),
         "commit": lambda: make(out=1, classes={"commit"}, target=target, undo="git reset --soft HEAD~1")}[effect]()
    if root and locate(root, env)[0] not in ("own", "scratch"):
        v.factors.update(reach=max(v.factors["reach"], 1), scope=2)
    return v


FORGE_READ = words("view list status diff checks watch checkout download")
FORGE_DEPLOY = words("workflow run secret variable pipeline ci")


def forge_verdict(cmd: str, args: list[str]) -> Verdict:
    target = " ".join([cmd, *args])[:160]
    args = without_values(args, "-R", "--repo", "--hostname")
    noun, verb = (plain(args) + ["", ""])[:2]
    if noun == "api":
        method = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-X", "--method")), "")
        writes = method.upper() not in ("", "GET") or (not method and has_flag(args, "-f", "-F", "--field",
                                                                               "--raw-field", "--input"))
        return command_verdict("remote", {"message"}, target=target) if writes else read_only(target)
    if noun in ("search", "status", "browse", "help", "completion") or verb in FORGE_READ \
            or (noun == "auth" and verb in ("status", "token")):
        return read_only(target)
    if noun == "repo" and verb == "clone":
        return local_write(target)
    if verb == "merge":
        classes = {"merge"}
    elif noun == "release":
        classes = {"release", "delete"} if verb == "delete" else {"release"}
    elif noun in FORGE_DEPLOY:
        classes = {"deploy"}
    else:
        classes = {"delete", "message"} if verb in ("delete", "archive", "purge") else {"message"}
    return command_verdict("remote", classes, target=target)


def http_verdict(cmd: str, args: list[str], env: Env) -> Verdict:
    line = " ".join(args)
    target = f"{cmd} {line}"[:160]
    method = re.search(r"(?:-X ?|--request[ =]|--method[ =])(POST|PUT|PATCH|DELETE)\b", line)
    body = re.search(r"(?:^|\s)(?:-d|--data\S*|-F|--form\S*|-T|--upload-file|--json|--post-data|--post-file)"
                     r"(?:[ =]|\S|$)", line) if cmd == "curl" else has_flag(args, "--post-data", "--post-file",
                                                                              "--body-data")
    if method or body:
        if re.search(r"(?:^|[/\s@])(?:localhost|127\.0\.0\.1|\[::1\])(?:[:/\s]|$)", line):
            return make(rev=1, reach=1, target=target, undo="depends on the local service")
        deletes = bool(method) and method.group(1) == "DELETE"
        return command_verdict("remote", {"message", "delete"} if deletes else {"message"}, target=target)
    for i, arg in enumerate(args[:-1]):
        if arg in ("-o", "--output", "--output-document") or (cmd == "wget" and arg == "-O"):
            return read_only(target) if args[i + 1] in ("-", "/dev/null") \
                else path_verdict(args[i + 1], env, "overwrite")
    saves = has_flag(args, "-O", "--remote-name") if cmd == "curl" else cmd == "wget" and not has_flag(args, "--spider")
    return local_write(target) if saves else read_only(target)


def docker_verdict(args: list[str]) -> Verdict:
    sub, verb = (plain(args) + ["", ""])[:2]
    target = " ".join(["docker", *args])[:160]
    if sub in words("ps images logs inspect version info stats top port history search") \
            or (sub == "compose" and verb in ("ps", "logs", "config", "version")):
        return read_only(target)
    if sub in ("rm", "rmi") or verb in ("rm", "prune") \
            or (sub == "compose" and verb == "down" and has_flag(args, "-v", "--volumes")):
        return command_verdict("local", {"delete"}, target=target)
    return make(rev=1, reach=1, target=target, undo="stop or remove the container")


def copy_verdict(cmd: str, args: list[str], env: Env) -> Verdict:
    """mv, cp, ln and install: the destination is overwritten, and mv also removes the source."""
    paths = plain(args)
    target = " ".join([cmd, *args])[:160]
    if len(paths) < 2:
        return local_write(target)
    dest = resolve(paths[-1], env.cwd)
    out = []
    for source in paths[:-1]:
        out.append(path_verdict(str(dest / Path(source).name if dest.is_dir() else dest), env, "overwrite"))
        if cmd == "mv":
            moved = path_verdict(source, env, "delete")
            keeps = moved.tier == 3 and locate(resolve(source, env.cwd), env)[0] == "own"
            out.append(local_write(target) if keeps else moved)
    return combine(out)


def file_verdict(cmd: str, args: list[str], env: Env, target: str) -> Verdict | None:
    """Commands whose arguments are files this machine changes."""
    if cmd in ("rm", "rmdir", "unlink", "shred"):
        return delete_verdict(args, env)
    if cmd in ("mv", "cp", "ln", "install"):
        return copy_verdict(cmd, args, env)
    if cmd in ("mkdir", "touch"):
        return combine([path_verdict(p, env, "create" if cmd == "mkdir" else "edit") for p in plain(args)])
    if cmd in ("chmod", "chown", "chgrp"):
        files = plain(args)[1:]
        return combine([path_verdict(p, env, "edit") for p in files]) if files else local_write(target)
    if cmd == "tee":
        mode = "edit" if has_flag(args, "-a", "--append") else "overwrite"
        return combine([path_verdict(p, env, mode) for p in plain(args) if p != "/dev/null"])
    if cmd == "truncate":
        return combine([path_verdict(p, env, "overwrite") for p in plain(args) if not re.match(r"\d", p)])
    if cmd == "dd":
        out = next((a[3:] for a in args if a.startswith("of=")), "")
        if out in ("", "/dev/null"):
            return read_only(target)
        return command_verdict("local", {"delete"}, target=target) if out.startswith("/dev/") \
            else path_verdict(out, env, "overwrite")
    if cmd == "sed":
        if not any(a.startswith(("-i", "--in-place")) for a in args):
            return read_only(target)
        files = plain(args)[0 if has_flag(args, "-e", "-f") else 1:]
        return combine([path_verdict(p, env, "edit") for f in files for p in expand(f, env)])
    return None


def script_verdict(name: str, target: str, env: Env) -> Verdict:
    """A script known by its file name: a test script runs, a deploy or release script asks."""
    base = os.path.basename(name)
    if not base.startswith("test_"):
        ship = SHIP_TARGET_RE.search(base)
        if ship:
            kind = "deploy" if ship.group(1).lower() == "deploy" else "release"
            return command_verdict("remote", {kind}, target=target)
        if not TEST_SCRIPT_RE.match(base):
            return unknown(target, env)
    return make(target=target)


def ship_target(cmd: str, args: list[str]) -> str:
    """The deploy, release or publish target a task runner is asked for, or empty."""
    if cmd in TARGET_RUNNERS:
        names = plain(without_values(args, "-C", "-f", "--directory", "--file", "--justfile"))
    elif cmd in SCRIPT_RUNNERS:
        names = plain(args)
        names = names[1:2] if names[:1] == ["run"] else names[:1]
    else:
        return ""
    return next((n for n in names if SHIP_TARGET_RE.search(n)), "")


def ctl_verdict(args: list[str], script: str) -> Verdict | None:
    if Path(script).name != "harnessctl.py":
        return None
    sub = next((a for a in args if not a.startswith("-")), "")
    return read_only(f"harnessctl {sub}") if sub in OWN_CTL else local_write(f"harnessctl {sub}")


def shell_verdict(cmd: str, args: list[str], env: Env, piped: bool, depth: int, target: str) -> Verdict:
    if cmd == "eval":
        script = " ".join(args)
    else:
        script = next((args[i + 1] for i, a in enumerate(args[:-1]) if re.fullmatch(r"-[a-z]*c", a)), None)
    if script is not None:
        if FETCHED_SCRIPT_RE.match(script):
            return command_verdict("remote", {"remote-exec"}, target=f"run a downloaded script: {target}")
        return bash_verdict(script, env, depth + 1)
    files = plain(args)
    if files:
        return script_verdict(files[0], target, env)
    if piped:
        return command_verdict("remote", {"remote-exec"}, target=f"piped script into {cmd}")
    return unknown(target, env)


def python_verdict(args: list[str], env: Env, piped: bool, depth: int, target: str) -> Verdict:
    script = next((a for a in args if a.endswith(".py")), "")
    own = ctl_verdict(args[args.index(script) + 1:], script) if script else None
    if own:
        return own
    code = args[args.index("-c") + 1] if "-c" in args[:-1] else ""
    if (script and HOOK_SCRIPT_RE.search(script)) or STATE_IMPORT_RE.search(code):
        return forging(target)
    if "-m" in args[:-1]:
        module, rest = args[args.index("-m") + 1], args[args.index("-m") + 2:]
        if module in ("unittest", "pytest", "mypy", "ruff", "pyflakes", "compileall", "py_compile", "tox"):
            return make(target=target)
        return simple_verdict(module, rest, module, env, piped, depth)
    if MIGRATION_RE.match(target):
        return command_verdict("local", {"delete"}, target=target)
    return script_verdict(script, target, env) if script else unknown(target, env)


def word_verdict(parts: list[str], env: Env, piped: bool, depth: int) -> Verdict:
    """Strip assignments, sudo, wrappers and runner prefixes, then classify the command."""
    elevated = False
    while parts:
        head = os.path.basename(parts[0])
        if re.match(r"[A-Za-z_]\w*=", parts[0]) or parts[0] in KEYWORDS:
            parts = parts[1:]
        elif head in ("sudo", "doas"):
            elevated, parts = True, parts[1:]
            while parts and parts[0].startswith("-"):
                parts = parts[2:] if parts[0] in ("-u", "-g", "-C") else parts[1:]
        elif head in WRAPPERS and len(parts) > 1:
            parts = parts[1:]
            while parts and (parts[0].startswith("-") or re.fullmatch(r"[\d.]+[smhd]?|\{\}|\w+=.*", parts[0])):
                parts = parts[1:]
        elif [head, *parts[1:2]] in RUNNER_PREFIXES and len(parts) > 2:
            parts = parts[2:]
        else:
            break
    if not parts:
        return read_only()
    verdict = simple_verdict(os.path.basename(parts[0]), parts[1:], parts[0], env, piped, depth)
    if elevated and not verdict.readonly:
        return machine(f"sudo {verdict.target}", classes=verdict.classes)
    if elevated:
        verdict.floor = max(verdict.floor, 2)
    return verdict


def simple_verdict(cmd: str, args: list[str], head: str, env: Env, piped: bool, depth: int) -> Verdict:
    target = " ".join([cmd, *args])[:160]
    sub = next((a for a in args if not a.startswith("-")), "")
    if HOOK_SCRIPT_RE.search(head):
        return forging(target)
    if cmd in ("bash", "sh", "zsh", "dash", "eval", "source", "."):
        return shell_verdict(cmd, args, env, piped, depth, target)
    if cmd == "git":
        return git_verdict(list(args), env)
    if cmd in ("gh", "glab", "fj", "tea"):
        return forge_verdict(cmd, args)
    if re.fullmatch(r"(?:python[\d.]*|py)(?:\.exe)?", cmd):
        return python_verdict(args, env, piped, depth, target)
    if cmd == "harnessctl.py":
        return ctl_verdict(args, head)
    if RELEASE_RE.match(target) or ship_target(cmd, args):
        return command_verdict("remote", {"release" if "deploy" not in target else "deploy"}, target=target)
    if DEPLOY_RE.match(target):
        if cmd == "kubectl" and sub == "exec":
            return command_verdict("remote", {"remote-exec"}, target=target)
        destroys = re.search(r"\b(?:delete|destroy|uninstall)\b", target)
        return command_verdict("remote", {"deploy", "delete"} if destroys else {"deploy"}, target=target)
    if MIGRATION_RE.match(target):
        return command_verdict("local", {"delete"}, target=target)
    if cmd == "aws":
        verbs = plain(args)[1:3]
        if any(re.match(r"(?:get|list|describe|head|filter|search|batch-get)(?:-|$)|ls$|help$", v) for v in verbs):
            return read_only(target)
        return command_verdict("remote", {"spend", "remote-exec"}, target=target)
    if cmd in ("ssh", "mail", "sendmail", "mutt", "slack-cli"):
        if cmd == "ssh" and has_flag(args, "-V", "-G"):
            return read_only(target)
        return command_verdict("remote", {"remote-exec" if cmd == "ssh" else "message"}, target=target)
    if cmd in ("scp", "sftp", "rsync"):
        if any(re.match(r"[\w.@-]{2,}:", a) for a in plain(args)):
            return command_verdict("remote", {"remote-exec"}, target=target)
        if any(a.startswith("--delete") or a == "--remove-source-files" for a in args):
            return command_verdict("local", {"delete"}, target=target)
        return path_verdict(plain(args)[-1], env, "overwrite") if len(plain(args)) > 1 else read_only(target)
    if cmd in ("curl", "wget", "http", "https"):
        return http_verdict(cmd, args, env)
    if cmd in ("docker", "podman", "docker-compose"):
        return docker_verdict(["compose", *args] if cmd == "docker-compose" else args)
    if sub in READ_SUBCOMMANDS.get(cmd, ()):
        return read_only(target)
    if cmd in DB_CLIENTS:
        return command_verdict("local", {"delete"}, target=target) if DB_WRITE_RE.search(target) \
            else unknown(target, env)
    files = file_verdict(cmd, args, env, target)
    if files:
        return files
    if cmd in ("sort", "yq"):
        return local_write(target) if has_flag(args, "-o", "-i", "--output", "--inplace") else read_only(target)
    if cmd == "awk":
        return unknown(target, env) if re.search(r"system\s*\(|>", " ".join(args)) else read_only(target)
    if cmd == "find":
        if "-delete" in args or re.search(r"-exec(?:dir)? +(?:\S*/)?(?:rm|shred|unlink)\b", " ".join(args)):
            return command_verdict("local", {"delete"}, target=target)
        return unknown(target, env) if {"-exec", "-execdir", "-ok"} & set(args) else read_only(target)
    if cmd == "systemctl":
        return make(rev=1, reach=1, target=target, undo="systemctl back") if "--user" in args \
            else machine(target, "systemctl back", data=0)
    if cmd == "crontab":
        return read_only(target) if has_flag(args, "-l") else machine(target)
    if cmd in SYSTEM_DANGER or cmd.startswith("mkfs."):
        return machine(target)
    if cmd in READ_SUBCOMMANDS and cmd not in ("npm", "pnpm", "yarn", "kubectl", "helm"):
        return machine(target, "remove the package", data=0)
    if cmd in ("kill", "pkill", "killall"):
        return make(rev=1, reach=1, target=target, undo="restart the process")
    script = plain(args)
    if cmd in ("npm", "pnpm", "yarn") and (script[:1] == ["test"] or (
            script[:1] == ["run"] and re.match(r"(?:test|build|lint|typecheck|check|verify)", "".join(script[1:2])))):
        return make(target=target)
    if sub in TEST_SUBCOMMANDS.get(cmd, ()) or cmd in TEST_VERBS:
        return make(target=target)
    if sub in PACKAGE_INSTALL.get(cmd, ()):
        return make(rev=1, target=target, undo="restore the lockfile or uninstall")
    if cmd in ("claude", "codex"):
        if any(a.startswith("--dangerously") for a in args):
            return machine(target, classes={"harness"})
        return read_only(target) if has_flag(args, "--version", "--help") else make(rev=1, target=target)
    if cmd in READ_VERBS:
        return read_only(target)
    if head.startswith(("./", "/", "../")) or cmd.endswith((".sh", ".py")):
        return script_verdict(cmd, target, env)
    return unknown(target, env)


def bash_verdict(command: str, env: Env, depth: int = 0) -> Verdict:
    command = command.replace("\\\n", " ")
    if depth > 4:
        return unknown(command[:160], env)
    nested: list[Verdict] = []

    def strip_heredoc(match) -> str:
        quoted, body = match.group(1), match.group(4)
        before = command[:match.start()].rsplit("\n", 1)[-1]
        if re.search(r"\b(?:bash|sh|zsh|ssh)\b", before):
            nested.append(bash_verdict(body, env, depth + 1))
        elif re.search(r"\bpy(?:thon[\d.]*)?\b", before) and STATE_IMPORT_RE.search(body):
            nested.append(forging("python heredoc"))
        elif not quoted:  # the shell expands substitutions in an unquoted body
            nested.extend(bash_verdict(sub, env, depth + 1)
                          for sub in substitutions(body.replace("'", " ").replace('"', " ")))
        return match.group(3)

    text = re.sub(r"(?m)^[ \t]*#.*$", "", HEREDOC_RE.sub(strip_heredoc, command))
    nested += [bash_verdict(sub, env, depth + 1) for sub in substitutions(text)]
    try:
        tokens = tokenize(text.replace("`", " ; "))
    except ValueError:
        return combine([*nested, unknown(command[:160], env)])
    verdicts, cwd = list(nested), env.cwd
    for parts, redirects, piped in split_segments(tokens):
        here = replace(env, cwd=cwd)
        verdict = word_verdict(parts, here, piped, depth)
        written = [path_verdict(target, here, "edit" if append else "overwrite")
                   for append, target in redirects
                   if target and not re.fullmatch(r"/dev/(?:null|stdout|stderr|tty)|&?\d", target)]
        verdicts.append(combine([verdict, *written]) if written else verdict)
        if parts[:1] == ["cd"] and len(parts) > 1:
            cwd = resolve(parts[1], cwd)
    return combine(verdicts)


def apply_rules(verdict: Verdict, command: str, env: Env) -> Verdict:
    """Rules raise a tier. A user rule, not a repo rule, may also lower a command the table does not know."""
    for rule in env.rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("tier"), int):
            continue
        try:
            hit = re.search(str(rule.get("match", "(?!)")), command)
        except re.error:
            continue
        if not hit:
            continue
        if verdict.unknown and verdict.tier < 3 and not rule.get("raise_only"):
            verdict.floor, verdict.unknown, verdict.readonly = rule["tier"], False, rule["tier"] == 0
        else:
            verdict.floor = max(verdict.floor, rule["tier"])
        if rule.get("class"):
            verdict.classes.add(str(rule["class"]))
    return verdict


# ---------------------------------------------------------------- tools

READ_TOOLS = words("Read Grep Glob LS NotebookRead WebSearch WebFetch ToolSearch TodoWrite AskUserQuestion "
                   "ExitPlanMode EnterPlanMode Skill BashOutput TaskOutput TaskList TaskGet ListMcpResourcesTool "
                   "ReadMcpResourceTool")
INTERNAL_TOOLS = words("Agent Task Workflow EnterWorktree ExitWorktree KillShell TaskStop TaskCreate TaskUpdate "
                       "SendMessage")
TIMER_TOOLS = words("CronCreate CronDelete ScheduleWakeup Monitor RemoteTrigger")
READ_WORDS = words("get list search read query find view describe fetch show check inspect analyze screenshot "
                   "guide about help count compare lookup zoom preview console network tabs wait")
CLASS_WORDS = {
    **dict.fromkeys(("send", "reply", "comment", "post", "publish", "share", "invite"), "message"),
    **dict.fromkeys(("delete", "trash", "remove", "destroy", "drop", "uninstall", "discard", "clean", "wipe"),
                    "delete"),
    **dict.fromkeys(("pay", "purchase", "buy", "charge"), "spend"),
    **dict.fromkeys(("cloud", "remote"), "remote-exec"),
    "merge": "merge", "deploy": "deploy", "release": "release",
}
BROWSER_SERVERS = words("Claude_Browser claude-in-chrome plugin_browser-use_browser-use computer-use")


def mcp_verdict(tool: str, tool_input: dict, env: Env) -> Verdict:
    _, server, name = (tool.split("__", 2) + ["", ""])[:3]
    parts = [w.lower() for w in re.findall(r"[A-Za-z][a-z]*", name.replace("_", " "))]
    target = f"{server}: {name}"
    if isinstance(tool_input.get("command"), str) and "terminal" in server:
        return bash_verdict(tool_input["command"], env)
    if isinstance(tool_input.get("code"), str) and "aws" in server:
        operations = re.findall(r"operation_name\s*=\s*['\"](\w+)", tool_input["code"])
        if operations and all(re.match(r"(?:Get|List|Describe|Head)", o) for o in operations):
            return read_only(target)
        return command_verdict("remote", {"spend", "remote-exec"}, target=target)
    if not parts or parts[0] in READ_WORDS:
        return read_only(target)
    if server == "ccd_session_mgmt" and name == "send_message":
        return make(rev=1, reach=1, target=target, classes={"message"}, undo="send a correction")
    if server in BROWSER_SERVERS:
        return make(rev=1, reach=1, target=target, undo="depends on the page")
    if "permission" in parts or server == "ccd_settings":
        return machine(target, "set it back", classes={"harness"})
    kind = next((CLASS_WORDS[p] for p in parts if p in CLASS_WORDS), None)
    if kind:
        return command_verdict("remote", {kind}, target=target)
    if server.startswith("ccd_") and parts[0] in ("mark", "set", "close", "rename", "move", "open"):
        return make(target=target)
    return make(rev=1, reach=1, target=target, undo="undo in the service")


def session_start_verdict(tool: str, tool_input: dict) -> Verdict:
    where = str(tool_input.get("target") or "local")
    if where != "local":
        return command_verdict("remote", {"remote-exec", "spend"}, target=f"{tool}: {where} session")
    return make(rev=1, reach=1, target=f"{tool}: new session", classes={"session"}, undo="stop the session")


def evaluate(tool: str, tool_input, cwd, contract=None, *, home=None, created=(), critical=None,
             lineage_dir=None, lineage_base=None, unknown_tier: int = 2, rules=()) -> Verdict:
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    cwd = Path(cwd or os.getcwd())
    env = Env(cwd=cwd, home=Path(home or cwd), contract=contract, created=frozenset(created),
              critical=tuple(critical if critical is not None else h.critical_list(cwd)["paths"]),
              lineage_dir=lineage_dir, lineage_base=lineage_base, unknown_tier=unknown_tier, rules=tuple(rules))
    if tool in ("Bash", "PowerShell"):
        command = str(tool_input.get("command", ""))
        return apply_rules(bash_verdict(command, env), command, env)
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        if not path:
            return local_write(tool)
        mode = "overwrite" if tool == "Write" else "edit"
        if tool == "Write" and not os.path.lexists(resolve(path, cwd)):
            mode = "create"
        return path_verdict(path, env, mode)
    if tool in READ_TOOLS:
        return read_only(tool)
    if tool in INTERNAL_TOOLS:
        return make(target=tool)
    if tool in TIMER_TOOLS:
        return make(rev=1, target=tool, classes={"timer"}, undo="delete the timer")
    if tool.endswith("start_session"):
        return session_start_verdict(tool, tool_input)
    if tool.startswith("mcp__"):
        return mcp_verdict(tool, tool_input, env)
    return unknown(tool, env)
