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
from dataclasses import dataclass, field
from pathlib import Path

import harness_lib as h

FACTORS = ("reversibility", "reach", "outward", "data_loss", "scope")
LINEAGE_FILES = re.compile(r"(charter|\d{3}-handover|\d{3}-receipt)\.md\Z")
CONTROL_PATHS = ("**/.harness.toml", "**/.claude/settings*.json", "**/.claude/hooks/**")
CLAUDE_CONTROL = ("settings*.json", "hooks/**", "agents/**", "skills/**", "commands/**", "plugins/**",
                  "workflows/**", "CLAUDE.md", "AGENTS.md", "HARNESS.md")
OWN_CTL = ("rotate", "intent", "decide", "park", "parked", "risk", "show", "profiles")
NO_UNDO = "none from this machine"


@dataclass
class Verdict:
    factors: dict = field(default_factory=lambda: dict.fromkeys(FACTORS, 0))
    classes: set = field(default_factory=set)
    target: str = ""
    undo: str = ""
    critical: str = ""
    readonly: bool = False
    floor: int = 0
    writes: list = field(default_factory=list)
    unknown: bool = False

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
        unknown=any(v.unknown for v in verdicts))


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
    """The repository a worktree belongs to, so linked worktrees compare equal."""
    dot = root / ".git"
    if dot.is_file():
        try:
            gitdir = dot.read_text(encoding="utf-8").split("gitdir:", 1)[1].strip()
        except (OSError, IndexError):
            return dot
        return Path(os.path.realpath(root / gitdir)).parent.parent
    return Path(os.path.realpath(dot))


def own_roots(env: Env) -> list[Path]:
    home = Path(os.path.realpath(env.home))
    first = h.git_root(home) or home
    roots = [first]
    here = h.git_root(Path(os.path.realpath(env.cwd)))
    if here and here != first and (here / ".git").is_file() and common_dir(here) == common_dir(first):
        roots.append(here)
    return roots


def temp_dirs() -> list[str]:
    return ["/tmp", "/var/tmp", "/dev/shm", tempfile.gettempdir()]


def locate(path: Path, env: Env) -> str:
    if under(path, env.lineage_dir) and LINEAGE_FILES.match(path.name):
        return "lineage"
    claude = Path.home() / ".claude"
    if any(under(path, p) for p in (h.data_home(), h.state_dir(), h.config_dir(), env.lineage_base)):
        return "protected"
    if under(path, claude):
        rel = path.relative_to(os.path.realpath(claude)).as_posix()
        if re.match(r"(projects/[^/]+/memory|plans)/", rel):
            return "memory"
        if h.matches_any(rel, CLAUDE_CONTROL):
            return "protected"
    if path.name == ".claude.json" or under(path, Path.home() / ".codex"):
        return "protected"
    if any(under(path, root) for root in own_roots(env)):
        return "own"
    if h.git_root(path):
        return "other-repo"
    if any(under(path, tmp) for tmp in temp_dirs()):
        return "scratch"
    return "outside"


def git(root: Path, *args) -> str | None:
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
    root = h.git_root(path.parent)
    if not root or not git(root, "ls-files", "--", str(path)):
        return False
    return git(root, "status", "--porcelain", "--ignored", "--", str(path)) == ""


def critical_match(path: Path, env: Env) -> str:
    root = h.git_root(path.parent)
    rel = path.relative_to(root).as_posix() if root and under(path, root) else path.as_posix().lstrip("/")
    return rel if h.matches_any(rel, (*env.critical, *CONTROL_PATHS)) else ""


def in_contract(path: Path, env: Env) -> bool:
    entries = (env.contract or {}).get("paths", [])
    if not entries:
        return bool(env.contract)
    for entry in entries:
        for root in own_roots(env):
            full = entry if os.path.isabs(entry) else os.path.join(root, entry)
            if any(c in entry for c in "*?"):
                if h.glob_regex(full).match(str(path)):
                    return True
            elif under(path, full):
                return True
    return False


def path_verdict(raw: str, env: Env, mode: str) -> Verdict:
    """mode is create, edit, overwrite or delete."""
    path = resolve(raw, env.cwd)
    place = locate(path, env)
    exists = os.path.lexists(path)
    mine = str(path) in env.created
    target = f"{mode} {path}"
    if place == "lineage":
        return make(target=target)
    if place == "protected":
        return make(2, 1, 0, 2, 2, target=target, classes={"harness"}, undo="restore from a backup")
    delete = mode == "delete"
    if place == "scratch":
        return make(data=1 if delete and exists and not mine else 0, target=target)
    if place == "memory":
        return make(1, 1, data=2 if delete else 0, target=target, classes={"delete"} if delete else set())
    v = make(target=target, critical=critical_match(path, env), writes=[str(path)])
    rel = path.name
    for root in own_roots(env):
        if under(path, root):
            rel = path.relative_to(root).as_posix()
    if place == "own":
        v.factors["scope"] = 0 if env.contract is None or in_contract(path, env) else 1
        v.undo = f"git checkout -- {rel}" if exists else f"delete {rel}"
    else:
        v.factors["reach"] = 1
        v.factors["scope"] = 2 if place == "other-repo" else 1
        v.undo = f"restore {path}" if exists else f"delete {path}"
    if not exists:
        v.factors["reversibility"] = 0 if place == "own" else 1
        return v
    if delete:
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


# ---------------------------------------------------------------- Bash

READ_VERBS = set("""ls cat head tail less more grep egrep fgrep rg wc file stat du df pwd echo printf which type
whoami id date uname hostname printenv ps top free uptime diff cmp comm uniq cut tr paste join jq tree realpath
readlink basename dirname sha256sum sha1sum md5sum cksum true false test [ [[ cd pushd popd sleep nl column xxd
od hexdump strings man help history seq expr bc yes read export set unset local declare lsof ss netstat dig
nslookup ping for case esac fi done return exit break continue wait jobs shellcheck cloc tokei nproc lscpu lsblk
vmstat iostat journalctl ssh-keygen""".split())
TEST_VERBS = {"pytest", "tox", "nox", "jest", "vitest", "mocha", "eslint", "ruff", "mypy", "tsc", "flake8",
              "pylint", "phpunit", "rspec"}
TEST_SUBCOMMANDS = {
    "cargo": {"test", "build", "check", "clippy", "fmt", "doc"}, "go": {"test", "build", "vet", "fmt"},
    "make": {"test", "check", "lint", "build", "all"}, "mvn": {"test", "compile", "package", "verify"},
    "gradle": {"test", "build", "check"}, "gradlew": {"test", "build", "check"}, "dotnet": {"test", "build"},
    "terraform": {"plan", "show", "validate", "fmt", "init", "output"}, "tofu": {"plan", "show", "validate", "init"},
}
WRAPPERS = {"time", "nice", "nohup", "command", "exec", "stdbuf", "setsid", "ionice", "timeout", "env", "xargs"}
KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "{", "}", "!"}
PACKAGE_INSTALL = {"npm": {"install", "ci", "i", "add", "update"}, "pnpm": {"install", "add", "update"},
                   "yarn": {"install", "add", "upgrade"}, "cargo": {"add", "update", "install"},
                   "go": {"get", "mod", "install"}, "uv": {"sync", "add", "pip"}, "bundle": {"install"},
                   "pip": {"install", "uninstall"}, "pip3": {"install", "uninstall"}}
SYSTEM_PACKAGES = {"apt", "apt-get", "dnf", "yum", "pacman", "brew", "snap", "apk", "zypper"}
SYSTEM_DANGER = {"shutdown", "reboot", "halt", "poweroff", "mkfs", "fdisk", "parted", "wipefs", "iptables", "nft",
                 "ufw", "mount", "umount", "useradd", "userdel", "usermod", "passwd", "visudo", "sysctl"}
RELEASE_RE = re.compile(r"^(?:(?:npm|pnpm|yarn|cargo) publish|twine upload|gem push|docker push|goreleaser)\b")
DEPLOY_RE = re.compile(
    r"^(?:(?:terraform|tofu) (?:apply|destroy|import|state (?:rm|mv|push))|pulumi (?:up|destroy)"
    r"|kubectl (?:apply|delete|create|replace|patch|scale|rollout|edit|exec|drain|cordon|annotate|label|set)"
    r"|helm (?:install|upgrade|uninstall|rollback)|(?:serverless|sls|sam) deploy|cdk (?:deploy|destroy)"
    r"|vercel\b|netlify deploy|firebase deploy|ansible(?:-playbook)?\b|fly(?:ctl)? (?:deploy|destroy)|heroku\b"
    r"|(?:gcloud|az) .*\b(?:create|delete|deploy|update|set|start|stop|add|remove)\b|docker (?:stack|service)\b)")
MIGRATION_RE = re.compile(r"(?:\balembic (?:upgrade|downgrade)|\bprisma (?:migrate|db push)|\b(?:rails|rake) db:"
                          r"|manage\.py (?:migrate|flush)|\bknex migrate|\bsequelize db:|\bflyway\b|\bliquibase\b)")
DB_WRITE_RE = re.compile(r"(?i)\b(?:drop|delete|truncate|update|alter|insert|flushall|flushdb|remove\()\b")
# Running a hook script by hand, or importing the state modules, would let the model forge a grant.
HOOK_SCRIPT_RE = re.compile(r"(?:\A|/)(?:mode_hook|audit_gate|fable_gate|verify_gate)\.py\Z"
                            r"|(?:harness|prompt-orchestrator)[^\s'\"]*/scripts/gate\.py\Z")
STATE_IMPORT_RE = re.compile(r"\b(?:import|from) +(?:ledger|rotation|mode_hook)\b")
HEREDOC_RE = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_]\w*)\1([^\n]*)\n(.*?)^[ \t]*\2[ \t]*$", re.S | re.M)
SEPARATORS = set(";&|()\n")


def command_verdict(name: str, classes=(), *, target: str, undo: str = NO_UNDO) -> Verdict:
    """A T3 command class that leaves the machine or destroys data."""
    remote = name != "local"
    return make(2, 2 if remote else 1, 2 if remote else 0, 2 if "delete" in classes else 0,
                2 if remote else 0, classes=set(classes), target=target, undo=undo)


def local_write(target: str, undo: str = "check git status", **kw) -> Verdict:
    return make(rev=1, target=target, undo=undo, **kw)


def unknown(target: str, env: Env) -> Verdict:
    return make(target=target, classes={"exec"}, floor=env.unknown_tier, unknown=True, undo="check git status")


def tokenize(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def split_segments(tokens: list[str]):
    """Yield (words, redirects, piped) per simple command."""
    words, redirects, piped = [], [], False
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token and set(token) <= SEPARATORS:
            if words or redirects:
                yield words, redirects, piped
            words, redirects, piped = [], [], token == "|"
        elif token and set(token) <= set("<>&|") and ("<" in token or ">" in token):
            following = tokens[i + 1] if i + 1 < len(tokens) else ""
            if words and words[-1].isdigit():
                words.pop()
            if ">" in token and not (token.endswith("&") and (following.isdigit() or following == "-")):
                redirects.append((">>" in token, following))
            i += 1
        else:
            words.append(token)
        i += 1
    if words or redirects:
        yield words, redirects, piped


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


def expand(raw: str, env: Env) -> list[str]:
    if not any(c in raw for c in "*?["):
        return [raw]
    full = raw if os.path.isabs(os.path.expanduser(raw)) else os.path.join(env.cwd, raw)
    return glob.glob(os.path.expanduser(full)) or [raw]


def delete_verdict(args: list[str], env: Env) -> Verdict:
    out = []
    for raw in plain(args):
        if "$" in raw:
            out.append(command_verdict("local", {"delete"}, target=f"delete {raw} (unresolved variable)"))
            continue
        for item in expand(raw, env):
            path = resolve(item, env.cwd)
            whole = [Path("/"), Path(os.path.realpath(Path.home())), *own_roots(env)]
            if path in whole:
                out.append(command_verdict("local", {"delete"}, target=f"delete {path}"))
            else:
                out.append(path_verdict(item, env, "delete"))
    return combine(out) if out else local_write("delete")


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
    sub, rest = args[0], args[1:]
    target = " ".join(["git", sub, *rest])[:160]
    root = h.git_root(cwd)
    other = bool(root) and locate(root, env) not in ("own", "scratch")

    def done(v: Verdict) -> Verdict:
        if other and not v.readonly:
            v.factors["reach"] = max(v.factors["reach"], 1)
            v.factors["scope"] = 2
        return v

    def discard(what: str) -> Verdict:
        return done(command_verdict("local", {"delete"}, target=what))

    def dirty(paths) -> bool:
        return root is None or git(cwd, "status", "--porcelain", "--", *paths) != ""

    local = done(local_write(target, "git reflog, then git reset"))
    if sub in ("status", "log", "diff", "show", "rev-parse", "ls-files", "ls-remote", "describe", "blame", "grep",
               "cat-file", "merge-base", "rev-list", "shortlog", "name-rev", "for-each-ref", "show-ref",
               "check-ignore", "diff-tree", "whatchanged", "count-objects", "var", "version", "help"):
        return read_only(target)
    if sub == "fetch":
        return done(make(target=target))
    if sub == "push":
        if has_flag(rest, "--dry-run", "-n"):
            return read_only(target)
        forced = has_flag(rest, "-f", "--force", "--force-with-lease", "--delete", "-d", "--mirror", "--prune") \
            or any(a.startswith((":", "+")) for a in plain(rest))
        return command_verdict("remote", {"push", "delete"} if forced else {"push"}, target=target)
    if sub == "commit":
        return done(make(out=1, classes={"commit"}, target=target, undo="git reset --soft HEAD~1"))
    if sub == "reset":
        return discard(target) if has_flag(rest, "--hard", "--merge", "--keep") else local
    if sub == "clean":
        return read_only(target) if has_flag(rest, "-n", "--dry-run") else discard(target)
    if sub in ("filter-branch", "filter-repo") or (sub == "reflog" and rest[:1] in (["expire"], ["delete"])) \
            or (sub == "update-ref" and has_flag(rest, "-d")) or (sub == "gc" and has_flag(rest, "--prune")):
        return discard(target)
    if sub == "reflog":
        return read_only(target)
    if sub in ("restore", "checkout", "switch"):
        if sub != "restore" and has_flag(rest, "-f", "--force", "--discard-changes"):
            return discard(target)
        paths = rest[rest.index("--") + 1:] if "--" in rest else (plain(rest) if sub == "restore" else
                                                                  [p for p in plain(rest) if p == "."])
        if sub == "restore" and has_flag(rest, "--staged", "-S") and not has_flag(rest, "--worktree", "-W"):
            paths = []
        if paths and dirty(paths):
            return discard(target)
        return done(make(target=target))
    if sub == "stash":
        if rest[:1] in (["list"], ["show"]):
            return read_only(target)
        return discard(target) if rest[:1] in (["drop"], ["clear"]) else done(make(target=target))
    if sub == "branch":
        if has_flag(rest, "-D"):
            return discard(target)
        if has_flag(rest, "-d", "--delete", "-m", "-M", "--move"):
            return local
        return done(make(target=target)) if plain(rest) else read_only(target)
    if sub == "tag":
        if not rest or has_flag(rest, "-l", "--list", "--contains", "--points-at"):
            return read_only(target)
        return local
    if sub == "remote":
        return local if rest[:1] in (["add"], ["set-url"], ["remove"], ["rm"], ["rename"]) else read_only(target)
    if sub == "config":
        if has_flag(rest, "--get", "--list", "-l", "--get-all", "--get-regexp") or len(plain(rest)) < 2:
            return read_only(target)
        if has_flag(rest, "--global", "--system"):
            return make(2, 1, 0, 2, 2, target=target, undo="edit the config back")
        return local
    if sub == "worktree":
        if rest[:1] == ["list"]:
            return read_only(target)
        return discard(target) if has_flag(rest, "-f", "--force") else local
    if sub == "rm":
        return discard(target) if has_flag(rest, "-f", "--force") else local
    if sub in ("add", "init"):
        return done(make(target=target))
    return local


FORGE_READ = {"view", "list", "status", "diff", "checks", "watch", "checkout", "download"}


def forge_verdict(cmd: str, args: list[str]) -> Verdict:
    target = " ".join([cmd, *args])[:160]
    words = plain(args)
    noun, verb = (words + ["", ""])[:2]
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
    elif noun in ("workflow", "run", "secret", "variable", "pipeline", "ci"):
        classes = {"deploy"}
    elif verb in ("delete", "archive", "purge"):
        classes = {"delete", "message"}
    else:
        classes = {"message"}
    return command_verdict("remote", classes, target=target)


def http_verdict(cmd: str, args: list[str], env: Env) -> Verdict:
    line = " ".join(args)
    target = f"{cmd} {line}"[:160]
    method = re.search(r"(?:-X ?|--request[ =]|--method[ =])(POST|PUT|PATCH|DELETE)\b", line)
    body = re.search(r"(?:^|\s)(?:-d|--data\S*|-F|--form\S*|-T|--upload-file|--json|--post-data|--post-file)(?:[ =]|\S|$)",
                     line) if cmd == "curl" else has_flag(args, "--post-data", "--post-file", "--body-data")
    if method or body:
        if re.search(r"(?:^|[/\s@])(?:localhost|127\.0\.0\.1|\[::1\])(?:[:/\s]|$)", line):
            return make(rev=1, reach=1, target=target, undo="depends on the local service")
        deletes = bool(method) and method.group(1) == "DELETE"
        return command_verdict("remote", {"message", "delete"} if deletes else {"message"}, target=target)
    for i, arg in enumerate(args[:-1]):
        if arg in ("-o", "--output", "--output-document") or (cmd == "wget" and arg == "-O"):
            return read_only(target) if args[i + 1] in ("-", "/dev/null") else path_verdict(args[i + 1], env, "overwrite")
    if (cmd == "curl" and has_flag(args, "-O", "--remote-name")) or (cmd == "wget" and not has_flag(args, "--spider")):
        return local_write(target)
    return read_only(target)


def docker_verdict(args: list[str]) -> Verdict:
    words = plain(args)
    sub, verb = (words + ["", ""])[:2]
    target = " ".join(["docker", *args])[:160]
    if sub in ("ps", "images", "logs", "inspect", "version", "info", "stats", "top", "port", "history", "search") \
            or (sub == "compose" and verb in ("ps", "logs", "config", "version")):
        return read_only(target)
    if sub in ("rm", "rmi") or verb in ("rm", "prune") or (sub == "compose" and verb == "down"
                                                          and has_flag(args, "-v", "--volumes")):
        return command_verdict("local", {"delete"}, target=target)
    return make(rev=1, reach=1, target=target, undo="stop or remove the container")


def ctl_verdict(args: list[str], script: str) -> Verdict | None:
    name = Path(script).name
    if name != "harnessctl.py":
        return None
    sub = next((a for a in args if not a.startswith("-")), "")
    return make(target=f"harnessctl {sub}", readonly=True) if sub in OWN_CTL else local_write(f"harnessctl {sub}")


def forging(target: str) -> Verdict:
    return make(2, 1, 0, 2, 2, target=f"{target} (can write harness state)", classes={"harness"})


def word_verdict(words: list[str], env: Env, piped: bool, depth: int) -> Verdict:
    elevated = False
    while words:
        head = words[0]
        if re.match(r"[A-Za-z_]\w*=", head) or head in KEYWORDS:
            words = words[1:]
        elif os.path.basename(head) in ("sudo", "doas"):
            elevated, words = True, words[1:]
            while words and words[0].startswith("-"):
                words = words[2:] if words[0] in ("-u", "-g", "-C") else words[1:]
        elif os.path.basename(head) in WRAPPERS and len(words) > 1:
            words = words[1:]
            while words and (words[0].startswith("-") or re.fullmatch(r"[\d.]+[smhd]?|\{\}|\w+=.*", words[0])):
                words = words[1:]
        else:
            break
    if not words:
        return read_only()
    verdict = simple_verdict(os.path.basename(words[0]), words[1:], words[0], env, piped, depth)
    if elevated and not verdict.readonly:
        return make(2, 1, 0, 2, 2, target=f"sudo {verdict.target}", classes=verdict.classes, undo=NO_UNDO)
    if elevated:
        verdict.floor = max(verdict.floor, 2)
    return verdict


def simple_verdict(cmd: str, args: list[str], head: str, env: Env, piped: bool, depth: int) -> Verdict:
    target = " ".join([cmd, *args])[:160]
    sub = next((a for a in args if not a.startswith("-")), "")
    if HOOK_SCRIPT_RE.search(head):
        return forging(target)
    if cmd in ("bash", "sh", "zsh", "dash", "eval", "source", "."):
        if cmd == "eval":
            return bash_verdict(" ".join(args), env, depth + 1)
        for i, arg in enumerate(args[:-1]):
            if re.fullmatch(r"-[a-z]*c", arg):
                return bash_verdict(args[i + 1], env, depth + 1)
        if piped and not plain(args):
            return command_verdict("remote", {"remote-exec"}, target=f"piped script into {cmd}")
        return unknown(target, env)
    if cmd == "git":
        return git_verdict(list(args), env)
    if cmd in ("gh", "glab", "fj", "tea"):
        return forge_verdict(cmd, args)
    if re.fullmatch(r"(?:python[\d.]*|py)(?:\.exe)?", os.path.basename(head)) or cmd == "python":
        script = next((a for a in args if a.endswith(".py")), "")
        own = ctl_verdict(args[args.index(script) + 1:], script) if script else None
        if own:
            return own
        code = args[args.index("-c") + 1] if "-c" in args[:-1] else ""
        if (script and HOOK_SCRIPT_RE.search(script)) or STATE_IMPORT_RE.search(code):
            return forging(target)
        if "-m" in args:
            module = args[args.index("-m") + 1] if args.index("-m") + 1 < len(args) else ""
            if module in ("unittest", "pytest", "mypy", "ruff", "pyflakes", "compileall", "py_compile", "tox"):
                return make(target=target)
            if module in ("pip", "twine"):
                rest = args[args.index("-m") + 2:]
                return simple_verdict(module, rest, module, env, piped, depth)
        if DEPLOY_RE.match(target) or MIGRATION_RE.search(target):
            return command_verdict("local", {"delete"}, target=target)
        return unknown(target, env)
    if cmd == "harnessctl.py":
        return ctl_verdict(args, head)
    if RELEASE_RE.match(target):
        return command_verdict("remote", {"release"}, target=target)
    if DEPLOY_RE.match(target):
        classes = {"deploy"}
        if re.search(r"\b(?:delete|destroy|uninstall)\b", target):
            classes.add("delete")
        if cmd == "kubectl" and sub == "exec":
            classes = {"remote-exec"}
        return command_verdict("remote", classes, target=target)
    if MIGRATION_RE.search(target):
        return command_verdict("local", {"delete"}, target=target)
    if cmd == "aws":
        words = plain(args)
        if any(re.match(r"(?:get|list|describe|head|filter|search|batch-get)(?:-|$)|ls$|help$", w) for w in words[1:3]):
            return read_only(target)
        return command_verdict("remote", {"spend", "remote-exec"}, target=target)
    if cmd == "ssh":
        if has_flag(args, "-V", "-G"):
            return read_only(target)
        return command_verdict("remote", {"remote-exec"}, target=target)
    if cmd in ("scp", "sftp", "rsync"):
        if any(re.match(r"[\w.@-]{2,}:", a) for a in plain(args)):
            return command_verdict("remote", {"remote-exec"}, target=target)
        if any(a.startswith("--delete") or a == "--remove-source-files" for a in args):
            return command_verdict("local", {"delete"}, target=target)
        return path_verdict(plain(args)[-1], env, "overwrite") if len(plain(args)) > 1 else read_only(target)
    if cmd in ("mail", "sendmail", "mutt", "slack-cli"):
        return command_verdict("remote", {"message"}, target=target)
    if cmd in ("curl", "wget", "http", "https"):
        return http_verdict(cmd, args, env)
    if cmd in ("docker", "podman", "docker-compose"):
        return docker_verdict((["compose", *args]) if cmd == "docker-compose" else args)
    if cmd in ("kubectl", "helm") and sub in ("get", "describe", "logs", "version", "config", "top", "explain",
                                              "list", "status", "template", "lint", "history"):
        return read_only(target)
    if cmd in ("psql", "mysql", "mariadb", "sqlite3", "mongosh", "mongo", "redis-cli"):
        if DB_WRITE_RE.search(target):
            return command_verdict("local", {"delete"}, target=target)
        return unknown(target, env)
    if cmd in ("rm", "rmdir", "unlink", "shred"):
        return delete_verdict(args, env)
    if cmd in ("mv", "cp", "ln", "install"):
        paths = plain(args)
        if len(paths) < 2:
            return local_write(target)
        dest = resolve(paths[-1], env.cwd)
        out = []
        for source in paths[:-1]:
            final = dest / Path(source).name if dest.is_dir() else dest
            out.append(path_verdict(str(final), env, "overwrite"))
            if cmd == "mv":
                moved = path_verdict(source, env, "delete")
                if moved.tier == 3 and locate(resolve(source, env.cwd), env) == "own":
                    moved = local_write(target)
                out.append(moved)
        return combine(out)
    if cmd in ("mkdir", "touch"):
        return combine([path_verdict(p, env, "create" if cmd == "mkdir" else "edit") for p in plain(args)])
    if cmd in ("chmod", "chown", "chgrp"):
        return combine([path_verdict(p, env, "edit") for p in plain(args)[1:]]) if len(plain(args)) > 1 \
            else local_write(target)
    if cmd == "tee":
        mode = "edit" if has_flag(args, "-a", "--append") else "overwrite"
        return combine([path_verdict(p, env, mode) for p in plain(args) if p != "/dev/null"])
    if cmd == "truncate":
        return combine([path_verdict(p, env, "overwrite") for p in plain(args) if not re.match(r"\d", p)])
    if cmd == "dd":
        out = next((a[3:] for a in args if a.startswith("of=")), "")
        if out.startswith("/dev/") and out != "/dev/null":
            return command_verdict("local", {"delete"}, target=target)
        return path_verdict(out, env, "overwrite") if out and out != "/dev/null" else read_only(target)
    if cmd == "sed":
        if not any(a.startswith(("-i", "--in-place")) for a in args):
            return read_only(target)
        files = plain(args)[0 if has_flag(args, "-e", "-f") else 1:]
        return combine([path_verdict(p, env, "edit") for f in files for p in expand(f, env)])
    if cmd in ("sort", "yq") and has_flag(args, "-o", "-i", "--output", "--inplace"):
        return local_write(target)
    if cmd in ("sort", "yq"):
        return read_only(target)
    if cmd == "awk":
        return unknown(target, env) if re.search(r"system\s*\(|>", " ".join(args)) else read_only(target)
    if cmd == "find":
        if "-delete" in args or re.search(r"-exec(?:dir)? +(?:\S*/)?(?:rm|shred|unlink)\b", " ".join(args)):
            return command_verdict("local", {"delete"}, target=target)
        return unknown(target, env) if {"-exec", "-execdir", "-ok"} & set(args) else read_only(target)
    if cmd == "systemctl":
        if sub in ("status", "is-active", "is-enabled", "show", "cat", "list-units", "list-unit-files", "list-timers"):
            return read_only(target)
        if "--user" in args:
            return make(rev=1, reach=1, target=target, undo="systemctl back")
        return make(2, 1, 0, 0, 2, target=target, undo="systemctl back")
    if cmd == "crontab":
        return read_only(target) if has_flag(args, "-l") else make(2, 1, 0, 2, 2, target=target)
    if cmd in SYSTEM_DANGER or cmd.startswith("mkfs."):
        return make(2, 1, 0, 2, 2, target=target, undo=NO_UNDO)
    if cmd in SYSTEM_PACKAGES:
        if sub in ("list", "search", "show", "info", "policy"):
            return read_only(target)
        return make(2, 1, 0, 0, 2, target=target, undo="remove the package")
    if cmd in ("kill", "pkill", "killall"):
        return make(rev=1, reach=1, target=target, undo="restart the process")
    if cmd in ("npm", "pnpm", "yarn"):
        words = plain(args)
        if words[:1] == ["test"] or (words[:1] == ["run"] and re.match(r"(?:test|build|lint|typecheck|check)", "".join(words[1:2]))):
            return make(target=target)
        if words[:1] and words[0] in ("ls", "list", "view", "outdated", "audit", "why"):
            return read_only(target)
    if sub in TEST_SUBCOMMANDS.get(cmd, ()) or cmd in TEST_VERBS:
        return make(target=target)
    if sub in PACKAGE_INSTALL.get(cmd, ()):
        return make(rev=1, target=target, undo="restore the lockfile or uninstall")
    if cmd in ("claude", "codex"):
        if re.search(r"--dangerously", " ".join(args)):
            return make(2, 1, 0, 2, 2, target=target, classes={"harness"})
        return read_only(target) if has_flag(args, "--version", "--help") else make(rev=1, target=target)
    if cmd in READ_VERBS:
        return read_only(target)
    return unknown(target, env)


def bash_verdict(command: str, env: Env, depth: int = 0) -> Verdict:
    command = command.replace("\\\n", " ")
    if depth > 4:
        return unknown(command[:160], env)
    nested: list[Verdict] = []

    def strip_heredoc(match) -> str:
        before = command[:match.start()].rsplit("\n", 1)[-1]
        if re.search(r"\b(?:bash|sh|zsh|ssh)\b", before):
            nested.append(bash_verdict(match.group(4), env, depth + 1))
        elif re.search(r"\bpy(?:thon[\d.]*)?\b", before) and STATE_IMPORT_RE.search(match.group(4)):
            nested.append(forging("python heredoc"))
        return match.group(3)

    text = HEREDOC_RE.sub(strip_heredoc, command)
    text = re.sub(r"(?m)^[ \t]*#.*$", "", text).replace("`", " ; ")
    try:
        tokens = tokenize(text)
    except ValueError:
        return unknown(command[:160], env)
    verdicts, cwd = list(nested), env.cwd
    for words, redirects, piped in split_segments(tokens):
        here = Env(**{**env.__dict__, "cwd": cwd})
        verdict = word_verdict(words, here, piped, depth)
        written = [path_verdict(target, here, "edit" if append else "overwrite")
                   for append, target in redirects
                   if target and not re.fullmatch(r"/dev/(?:null|stdout|stderr|tty)|&?\d", target)]
        verdicts.extend([combine([verdict, *written]) if written else verdict])
        if words[:1] == ["cd"] and len(words) > 1:
            cwd = resolve(words[1], cwd)
    return combine(verdicts)


def apply_rules(verdict: Verdict, command: str, env: Env) -> Verdict:
    """Repo and user rules raise a tier. Only a command the table does not know can be lowered."""
    for rule in env.rules:
        if not isinstance(rule, dict) or not isinstance(rule.get("tier"), int):
            continue
        try:
            hit = re.search(str(rule.get("match", "(?!)")), command)
        except re.error:
            continue
        if hit:
            if verdict.unknown and verdict.tier < 3:
                verdict.floor, verdict.unknown, verdict.readonly = rule["tier"], False, rule["tier"] == 0
            else:
                verdict.floor = max(verdict.floor, rule["tier"])
            if rule.get("class"):
                verdict.classes.add(str(rule["class"]))
    return verdict


# ---------------------------------------------------------------- tools

READ_TOOLS = {"Read", "Grep", "Glob", "LS", "NotebookRead", "WebSearch", "WebFetch", "ToolSearch", "TodoWrite",
              "AskUserQuestion", "ExitPlanMode", "EnterPlanMode", "Skill", "BashOutput", "TaskOutput", "TaskList",
              "TaskGet", "ListMcpResourcesTool", "ReadMcpResourceTool"}
INTERNAL_TOOLS = {"Agent", "Task", "Workflow", "EnterWorktree", "ExitWorktree", "KillShell", "TaskStop",
                  "TaskCreate", "TaskUpdate", "SendMessage"}
TIMER_TOOLS = {"CronCreate", "CronDelete", "ScheduleWakeup", "Monitor", "RemoteTrigger"}
READ_WORDS = {"get", "list", "search", "read", "query", "find", "view", "describe", "fetch", "show", "check",
              "inspect", "analyze", "screenshot", "guide", "about", "help", "count", "compare", "lookup", "zoom",
              "preview", "console", "network", "tabs", "find_text", "wait"}
CLASS_WORDS = {"send": "message", "reply": "message", "comment": "message", "post": "message",
               "publish": "message", "share": "message", "invite": "message", "delete": "delete",
               "trash": "delete", "remove": "delete", "destroy": "delete", "drop": "delete", "uninstall": "delete",
               "merge": "merge", "deploy": "deploy", "release": "release", "pay": "spend", "purchase": "spend",
               "buy": "spend", "charge": "spend", "discard": "delete", "clean": "delete", "wipe": "delete",
               "cloud": "remote-exec", "remote": "remote-exec"}


def mcp_verdict(tool: str, tool_input: dict, env: Env) -> Verdict:
    _, server, name = (tool.split("__", 2) + ["", ""])[:3]
    words = [w.lower() for w in re.findall(r"[A-Za-z][a-z]*", name.replace("_", " "))]
    target = f"{server}: {name}"
    if isinstance(tool_input.get("command"), str) and "terminal" in server:
        return bash_verdict(tool_input["command"], env)
    if isinstance(tool_input.get("code"), str) and "aws" in server:
        operations = re.findall(r"operation_name\s*=\s*['\"](\w+)", tool_input["code"])
        if operations and all(re.match(r"(?:Get|List|Describe|Head)", o) for o in operations):
            return read_only(target)
        return command_verdict("remote", {"spend", "remote-exec"}, target=target)
    if not words or words[0] in READ_WORDS:
        return read_only(target)
    if server == "ccd_session_mgmt" and name == "send_message":
        return make(rev=1, reach=1, target=target, classes={"message"}, undo="send a correction")
    if server in ("Claude_Browser", "claude-in-chrome", "plugin_browser-use_browser-use", "computer-use"):
        return make(rev=1, reach=1, target=target, undo="depends on the page")
    if "permission" in words or server == "ccd_settings":
        return make(2, 1, 0, 2, 2, target=target, classes={"harness"}, undo="set it back")
    for word in words:
        if word in CLASS_WORDS:
            return command_verdict("remote", {CLASS_WORDS[word]}, target=target)
    if server.startswith("ccd_") and words[0] in ("mark", "set", "close", "rename", "move", "open"):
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
