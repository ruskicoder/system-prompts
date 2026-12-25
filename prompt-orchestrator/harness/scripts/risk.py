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

import catastrophe
import harness_lib as h
from risk_rules import (
    CONTROL_PATHS, CLAUDE_CONTROL, OWN_CTL, NO_UNDO, BACKUP_MAX, READ_VERBS, TEST_VERBS, TEST_SUBCOMMANDS,
    PACKAGE_INSTALL, READ_SUBCOMMANDS, SYSTEM_DANGER, WRAPPERS, RUNNER_PREFIXES, KEYWORDS, TARGET_RUNNERS,
    SCRIPT_RUNNERS, SHIP_TARGET_RE, TEST_SCRIPT_RE, RELEASE_RE, DEPLOY_RE, MIGRATION_RE, DB_CLIENTS, DB_WRITE_RE,
    HOOK_SCRIPT_RE, STATE_IMPORT_RE, FETCHED_SCRIPT_RE, GIT_READ, FORGE_READ, FORGE_DEPLOY, READ_TOOLS,
    INTERNAL_TOOLS, TIMER_TOOLS, READ_WORDS, CLASS_WORDS, BROWSER_SERVERS, DOCKER_READ,
    ASSIGNMENT_RE, VARIABLE_RE, MKTEMP_RE, DECLARING,
    SSH_VALUE_FLAGS, SSH_LOCAL_FLAGS, SSH_DANGEROUS_OPTION_RE, EXEC_VALUE_FLAGS, KUBE_VALUE_FLAGS, DOCKER_VALUE_FLAGS,
    LOCALHOST_RE, REMOTE_UNSAFE, REMOTE_NEVER, FORGE_VALUE_FLAGS, GIT_BRANCH_LISTING, GUEST_READS,
    SED_WRITES_RE, STDIN_SHELL_RE, FAR_HEREDOC_RE, DOCKER_NOUNS, DOCKER_NOUN_READS, IP_CHANGES, TOOL_READS,
    NOT_HELPABLE,
)
from shellparse import (HEREDOC_RE, has_flag, plain, split_segments, substitutions, tokenize,
                        without_values)

FACTORS = ("reversibility", "reach", "outward", "data_loss", "scope")
LINEAGE_FILES = re.compile(r"(charter|\d{3}-handover|\d{3}-receipt)\.md\Z")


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
    note: str = ""                               # added to the decision row
    catastrophe: str = ""                        # why the gate stops the call, in plain words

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
    remote: bool = False                         # classifying a command that runs elsewhere
    stdin: str = ""                              # heredoc text a far shell reads
    line: str = ""                               # the whole command, for SQL fed to a database client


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
        catastrophe=next((v.catastrophe for v in verdicts if v.catastrophe), ""),
        backup=[p for v in verdicts for p in v.backup])


# ---------------------------------------------------------------- paths

OUTWARD = frozenset("push merge deploy release message remote-exec spend session".split())


def notable(v: Verdict) -> bool:
    """Whether an autonomous call is worth a row: it leaves the machine, or is hard to undo."""
    return bool(v.classes & OUTWARD) or bool(v.critical) or "harness" in v.classes \
        or v.factors["reversibility"] >= 2 or v.factors["data_loss"] >= 2


def resolve(path: str, cwd: Path) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(path))
    return Path(os.path.realpath(expanded if os.path.isabs(expanded) else os.path.join(cwd, expanded)))


def under(path: Path, folder) -> bool:
    if not folder:
        return False
    base = Path(os.path.realpath(folder))
    return path == base or base in path.parents


def home_root(env: Env) -> Path:
    home = Path(os.path.realpath(env.home))
    return h.git_root(home) or home


def same_repo(root: Path | None, env: Env) -> bool:
    return bool(root) and h.common_dir(root) == h.common_dir(home_root(env))


def temp_dirs() -> list[str]:
    return ["/tmp", "/var/tmp", "/dev/shm", tempfile.gettempdir()]


def locate(path: Path, env: Env) -> tuple[str, Path | None]:
    """(place, repository root of the path). Own places come before the temp and repository checks."""
    root = h.git_root(path)
    claude = Path.home() / ".claude"
    if LINEAGE_FILES.match(path.name) and (under(path, env.lineage_dir) or under(path, env.lineage_base)):
        return "lineage", None
    if any(under(path, p) for p in (h.data_home(), h.state_dir(), h.config_dir(), h.cache_dir(), env.lineage_base)):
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
    if any(under(path, tmp) for tmp in temp_dirs()) or under(path, Path.home() / ".cache"):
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
    if os.path.lexists(path) and not mine and os.path.isfile(path):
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


def keeps_copy(path: Path) -> bool:
    """A plain file under the home folder or a data disk that a backup can bring back."""
    home = Path(os.path.realpath(Path.home()))
    if home in path.parents and any(part.startswith(".") for part in path.relative_to(home).parts):
        return False
    return (os.path.isfile(path) and os.path.getsize(path) <= BACKUP_MAX
            and (home in path.parents or path.parts[1:2] in (("mnt",), ("srv",), ("data",))))


def unresolved(raw: str, path: Path, mode: str) -> Verdict:
    """A path with a variable this command gave no value: careful, and no claim about the scope."""
    prefix = os.path.expanduser(raw).split("$", 1)[0]  # what the command itself spells out
    scratch = any(prefix.startswith(tmp.rstrip("/") + "/") and len(prefix) > len(tmp.rstrip("/")) + 1
                  for tmp in temp_dirs()) and ".." not in raw
    if scratch:  # `/tmp/name.$$` stays in the temp folder whatever the suffix is
        return make(data=1 if mode == "delete" else 0, target=f"{mode} {raw}", free=True)
    if mode == "delete":
        return command_verdict("local", {"delete"}, target=f"delete {raw} (unresolved variable)")
    return make(rev=1, reach=1, target=f"{mode} {raw} (unresolved variable)", undo="check the target")


def path_verdict(raw: str, env: Env, mode: str) -> Verdict:
    """mode is create, edit, overwrite or delete."""
    if raw in ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"):
        return read_only(f"{mode} {raw}")
    device = "writes over a block device" if catastrophe.BLOCK_DEVICE_RE.match(raw) else ""
    if env.remote:  # a path on the far side: any write there is enough to know
        scratch = raw.startswith(("/tmp/", "/var/tmp/", "/dev/shm/"))
        return make(rev=1 if scratch else 2, reach=1, target=f"{mode} {raw} on the far side", catastrophe=device)
    if device:
        return make(2, 1, 0, 2, 2, target=f"{mode} {raw}", catastrophe=device)
    path = resolve(raw, env.cwd)
    if "$" in str(path):
        return unresolved(raw, path, mode)
    if mode == "delete" and os.path.isdir(path) and holds_control(path):
        return command_verdict("local", {"delete", "harness"}, target=f"delete {path}")
    place, root = locate(path, env)
    exists = os.path.lexists(path)
    mine = str(path) in env.created
    target = f"{mode} {path}"
    delete = mode == "delete"
    if place == "protected":
        return make(2, 1, 0, 2, 2, target=target, classes={"harness"}, undo="restore from a backup")
    if place == "memory" and delete and exists:
        return make(1, 1, data=1, target=target, classes={"delete"})  # the agent's own notes
    if place in ("lineage", "memory", "scratch"):
        lost = place == "scratch" and delete and exists and not mine
        return make(data=1 if lost else 0, target=target, free=True)
    rel = path.relative_to(root).as_posix() if root and under(path, root) else path.as_posix().lstrip("/")
    critical = rel if h.matches_any(rel, (*env.critical, *CONTROL_PATHS)) else ""
    v = make(target=target, critical=critical, writes=[str(path)])
    if h.matches_any(rel, CONTROL_PATHS):
        v.classes.add("harness")
    if place == "own":
        if root and git(root, "check-ignore", "-q", "--", str(path)) is not None:
            if not delete:
                return ignored_verdict(v, path, rel, mode, mine)
            v.factors["reversibility"], v.writes, v.undo = 1, [], "build or restore the ignored files"
            return v
        v.factors["scope"] = 0 if env.contract is None or in_contract(path, env) else 1
        v.undo = f"git checkout -- {rel}" if exists else f"delete {rel}"
    else:  # another repository, or no repository: next to the work, not another host or service
        v.factors.update(reach=1, scope=1)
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
        if keeps_copy(path):
            v.factors.update(reversibility=1, data_loss=1)
            v.backup = [str(path)]
        else:
            v.factors.update(reversibility=2, data_loss=2)
            v.classes.add("delete")
            v.undo = NO_UNDO
    elif not mine and os.path.isfile(path) and not tracked(path):
        v.factors.update(reversibility=1, data_loss=1)
        v.undo = "edit the file back"
        if mode == "overwrite" and os.path.getsize(path) <= BACKUP_MAX:
            v.backup = [str(path)]
        elif mode == "overwrite":
            v.factors.update(reversibility=2, data_loss=2)
            v.classes.add("delete")
            v.undo = "no git copy of the old content"
    return v


# ---------------------------------------------------------------- command families

def holds_control(path: Path) -> bool:
    """Whether removing this folder takes harness config, state or hook settings with it."""
    roots = (h.data_home(), h.state_dir(), h.config_dir(), Path.home() / ".claude")
    if any(under(Path(os.path.realpath(root)), path) for root in roots):
        return True
    if any(under(path, tmp) for tmp in temp_dirs()):
        return False  # a scratch clone or a test home
    return path.name == ".claude" or any(os.path.isfile(path / name) for name in
                                         (".claude/settings.json", ".claude/settings.local.json"))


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
            whole = (path in (Path("/"), Path(os.path.realpath(Path.home())), home_root(env))
                     or (path == h.git_root(path) and same_repo(path, env)))
            if os.path.isdir(path) and holds_control(path):
                out.append(command_verdict("local", {"delete", "harness"}, target=f"delete {path}"))
            else:
                out.append(command_verdict("local", {"delete"}, target=f"delete {path}") if whole
                           else path_verdict(item, env, "delete"))
    return combine(out) if out else local_write("delete")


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
        if has_flag(rest, "-d", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy", "-f", "--force", "-u",
                    "--set-upstream-to", "--unset-upstream", "--edit-description"):
            return "local"
        return "read" if has_flag(rest, *GIT_BRANCH_LISTING) or not plain(rest) else "plain"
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
    if "$" in str(cwd):
        v.factors["reach"] = 1
    if root and args[0] != "fetch" and locate(root, env)[0] not in ("own", "scratch"):
        v.factors["reach"] = max(v.factors["reach"], 1)
    return v


def forge_verdict(cmd: str, args: list[str]) -> Verdict:
    target = " ".join([cmd, *args])[:160]
    args = without_values(args, *FORGE_VALUE_FLAGS)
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
    sub, verb = (plain(without_values(args, *DOCKER_VALUE_FLAGS)) + ["", ""])[:2]
    target = " ".join(["docker", *args])[:160]
    if sub in DOCKER_NOUNS and verb in DOCKER_NOUN_READS:
        return read_only(target)
    if sub in DOCKER_READ \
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
        written = paths[-1] if "$" in paths[-1] else str(dest / Path(source).name if os.path.isdir(dest) else dest)
        out.append(path_verdict(written, env, "overwrite"))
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


# ---------------------------------------------------------------- commands that run elsewhere

def far_verdict(script: str, env: Env, depth: int, target: str) -> Verdict:
    """A command on another host or in a container: a read, a change worth a row, or a far script,
    test or process check. What cannot be read counts as a change."""
    if env.stdin and (not script.strip() or STDIN_SHELL_RE.fullmatch(script)):
        script, env = env.stdin, replace(env, stdin="")  # the shell reads the heredoc
    if not script.strip():
        return command_verdict("remote", {"remote-exec"}, target=target)
    inner = bash_verdict(script, replace(env, remote=True), depth + 1)
    if inner.tier == 0:
        return read_only(target)
    if not (notable(inner) or inner.catastrophe):
        return make(rev=1, reach=1, target=target, classes={"far"}, undo="depends on the script")
    v = command_verdict("remote", {"remote-exec"}, target=target)
    v.catastrophe = inner.catastrophe
    return v


def far_unsafe(cmd: str, args: list[str]) -> bool:
    joined = " ".join(args)
    if cmd in REMOTE_NEVER or (cmd in REMOTE_UNSAFE and re.search(REMOTE_UNSAFE[cmd], joined)):
        return True
    if cmd in ("curl", "wget"):
        return "SUB" in joined or "$" in joined  # the URL would carry far-side data out
    if cmd == "uniq":
        return len(plain(args)) > 1  # the second file is the output
    if cmd == "hostname":
        return bool(plain(args))
    if cmd == "sed":
        if has_flag(args, "-i", "-f", "--file") or any(a.startswith("--in-place") for a in args):
            return True
        scripts = [args[i + 1] for i, a in enumerate(args[:-1]) if a == "-e"] or plain(args)[:1]
        return any(SED_WRITES_RE.search(s) for s in scripts)
    return False


def tar_verdict(args: list[str], env: Env, target: str) -> Verdict:
    """Listing and writing an archive to stdout are reads. Extracting and writing a file are not."""
    bundles = [a.lstrip("-") for i, a in enumerate(args) if not a.startswith("--") and (a.startswith("-") or i == 0)]
    letters = "".join(bundles)
    if "x" in letters or "--extract" in args:
        return local_write(target)
    if "t" in letters or "--list" in args:
        return read_only(target)
    out = next((args[i + 1] for i, a in enumerate(args[:-1]) if re.fullmatch(r"-?[a-zA-Z]*f", a)), "-")
    if ("c" in letters or "--create" in args) and out == "-":
        return read_only(target)
    return path_verdict(out, env, "overwrite") if out != "-" else local_write(target)


def admin_read(cmd: str, args: list[str], sub: str) -> bool:
    """Read-only forms of admin tools whose other forms change the machine."""
    words = plain(args)
    if cmd == "dpkg":
        return has_flag(args, "-l", "-L", "-s", "-S", "--list", "--status", "--listfiles", "--search")
    if cmd == "rpm":
        return has_flag(args, "-q", "--query")
    if cmd in ("apt", "apt-get"):
        return has_flag(args, "-s", "--simulate", "--dry-run", "--just-print")
    if cmd == "systemctl":
        return not sub
    if cmd == "nft":
        return sub == "list"
    if cmd in ("iptables", "ip6tables"):
        return has_flag(args, "-L", "-S", "--list") and not has_flag(args, "-A", "-D", "-I", "-F", "-X", "-P")
    if cmd == "ufw":
        return sub == "status"
    if cmd == "ip":
        return not IP_CHANGES & set(args)
    if cmd == "sysctl":
        return not has_flag(args, "-w", "-p", "--system") and not any("=" in a for a in words)
    if cmd == "mount":
        return not words
    if cmd == "headscale" and words[1:2] == ["list"]:
        return True
    return bool(words) and words[0] in TOOL_READS.get(cmd, ())


def ssh_verdict(args: list[str], env: Env, depth: int, target: str) -> Verdict:
    if has_flag(args, "-V", "-G"):
        return read_only(target)
    if args[:1] and args[0].startswith("$") and any("@" in a for a in args[1:]):
        args = args[1:]  # an unknown variable of options before `user@host`
    refused = command_verdict("remote", {"remote-exec"}, target=target)
    host, i = None, 0
    while i < len(args):
        arg = args[i]
        if arg.startswith("-") and len(arg) > 1:  # ssh takes options before and after the host
            for position, letter in enumerate(arg[1:], 1):
                if letter in SSH_LOCAL_FLAGS:
                    return refused
                if letter in SSH_VALUE_FLAGS:
                    value = arg[position + 1:]
                    if not value:
                        i += 1
                        value = args[i] if i < len(args) else ""
                    if (letter == "o" and SSH_DANGEROUS_OPTION_RE.match(value)) or (letter == "F" and value != "/dev/null"):
                        return refused
                    break
        elif host is None:
            host = arg
        else:
            return far_verdict(" ".join(args[i:]), env, depth, target)
        i += 1
    return far_verdict("", env, depth, target) if env.stdin else refused  # else an interactive shell


def exec_verdict(args: list[str], env: Env, depth: int, target: str, kube: bool) -> Verdict:
    """`docker exec`, `docker compose exec` and `kubectl exec ... -- command`."""
    rest = args[args.index("exec") + 1:]
    if kube:
        command = rest[rest.index("--") + 1:] if "--" in rest else []
    else:
        rest = without_values(rest, *EXEC_VALUE_FLAGS)
        first = next((i for i, a in enumerate(rest) if not a.startswith("-")), len(rest))
        command = rest[first + 1:]
    return far_verdict(shlex.join(command), env, depth, target) if command \
        else command_verdict("remote", {"remote-exec"}, target=target)


def guest_verdict(cmd: str, args: list[str], env: Env, depth: int, target: str) -> Verdict:
    """`pct exec <id> -- command` and `qm guest exec <id> -- command` run inside a guest."""
    words = plain(args)
    if "exec" in words[:2]:
        command = args[args.index("--") + 1:] if "--" in args else []
        return far_verdict(shlex.join(command), env, depth, target) if command \
            else command_verdict("remote", {"remote-exec"}, target=target)
    if words[:1] and words[0] in GUEST_READS:
        return read_only(target)
    return command_verdict("remote", {"remote-exec"}, target=target)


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
    if cmd not in ("eval", "source", ".") and has_flag(args, "-n") and not has_flag(args, "-c"):
        return read_only(target)  # syntax check
    if cmd == "eval":
        script = " ".join(args)
    else:
        script = next((args[i + 1] for i, a in enumerate(args[:-1]) if re.fullmatch(r"-[a-z]*c", a)), None)
    if script is not None:
        return bash_verdict(script, env, depth + 1)
    files = plain(args)
    if files:
        return script_verdict(files[0], target, env)
    if piped:
        return command_verdict("remote", {"remote-exec"}, target=f"piped script into {cmd}")
    return unknown(target, env)


def python_verdict(args: list[str], env: Env, piped: bool, depth: int, target: str) -> Verdict:
    script = next((a for a in args if a.endswith(".py")), "")
    if os.path.basename(script) == "install_harness.py" and "status" not in args:
        return forging(target)  # it rewrites the hook settings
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
        elif head == "flock" and len(parts) > 2:  # `flock [-n] <lockfile> command`
            rest = [i for i, a in enumerate(parts[1:], 1) if not a.startswith("-")]
            parts = parts[rest[0] + 1:] if rest else []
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
    cmd = os.path.basename(parts[0])
    verdict = simple_verdict(cmd, parts[1:], parts[0], env, piped, depth)
    stop = catastrophe.reason(cmd, parts[1:], cwd=env.cwd, remote=env.remote, piped=piped, text=env.line)
    if stop:
        verdict.catastrophe, verdict.readonly = stop, False
        verdict.floor = 3
        verdict.target = " ".join(parts)[:160]
    if elevated and not verdict.readonly:
        wrapped = machine(f"sudo {verdict.target}", classes=verdict.classes)
        wrapped.catastrophe = verdict.catastrophe
        return wrapped
    if elevated and not env.remote:  # on the far side the login decides, and a read stays a read
        verdict.floor = max(verdict.floor, 2)
    return verdict


def simple_verdict(cmd: str, args: list[str], head: str, env: Env, piped: bool, depth: int) -> Verdict:
    target = " ".join([cmd, *args])[:160]
    sub = next((a for a in args if not a.startswith("-")), "")
    if HOOK_SCRIPT_RE.search(head):
        return forging(target)
    if args and args[-1] in ("--help", "--version") and "--" not in args and cmd not in NOT_HELPABLE \
            and not head.startswith(("./", "/")) and not cmd.endswith((".sh", ".py")):
        return read_only(target)
    if cmd in ("bash", "sh", "zsh", "dash", "eval", "source", "."):
        return shell_verdict(cmd, args, env, piped, depth, target)
    if env.remote and far_unsafe(cmd, args):
        return command_verdict("remote", {"remote-exec"}, target=target)
    if cmd == "ssh":
        return ssh_verdict(args, env, depth, target)
    if cmd in ("kubectl", "helm"):
        if cmd == "kubectl" and "exec" in args:
            return exec_verdict(args, env, depth, target, kube=True)
        args = without_values(args, *KUBE_VALUE_FLAGS)  # `-n prod delete` is a delete
        sub, target = next((a for a in args if not a.startswith("-")), ""), " ".join([cmd, *args])[:160]
    if cmd in ("docker", "podman", "docker-compose") and "exec" in args:
        words_before = plain(without_values(args[:args.index("exec")], *DOCKER_VALUE_FLAGS))
        if cmd == "docker-compose" or words_before in ([], ["compose"]):
            return exec_verdict(args, env, depth, target, kube=False)
    if cmd in ("pct", "qm"):
        return guest_verdict(cmd, args, env, depth, target)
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
        destroys = re.search(r"\b(?:delete|destroy|uninstall)\b", target)
        return command_verdict("remote", {"deploy", "delete"} if destroys else {"deploy"}, target=target)
    if MIGRATION_RE.match(target):
        return command_verdict("local", {"delete"}, target=target)
    if cmd == "aws":
        verbs = plain(args)[1:3]
        if any(re.match(r"(?:get|list|describe|head|filter|search|batch-get)(?:-|$)|ls$|help$", v) for v in verbs):
            return read_only(target)
        return command_verdict("remote", {"spend", "remote-exec"}, target=target)
    if cmd in ("mail", "sendmail", "mutt", "slack-cli"):
        return command_verdict("remote", {"message"}, target=target)
    if cmd in ("scp", "sftp", "rsync"):
        paths = plain(without_values(args, "-i", "-P", "-o", "-F", "-J", "-l", "-S", "-c", "-e", "--rsh"))
        far = [bool(re.match(r"[\w.@$-]{2,}:", p)) for p in paths]
        if any(a.startswith("--delete") or a == "--remove-source-files" for a in args):
            return command_verdict("remote" if any(far) else "local", {"delete"}, target=target)
        if cmd == "sftp" or (far and far[-1]):  # sending, or a session that can
            return command_verdict("remote", {"remote-exec"}, target=target)
        return path_verdict(paths[-1], env, "overwrite") if len(paths) > 1 else read_only(target)
    if cmd == "tar":
        return tar_verdict(args, env, target)
    if admin_read(cmd, args, sub):
        return read_only(target)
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
        return make(rev=1, reach=1, target=target, undo="systemctl back", classes={"service"}) if "--user" in args \
            else machine(target, "systemctl back", data=0, classes={"service"})
    if cmd == "crontab":
        return read_only(target) if has_flag(args, "-l") else machine(target)
    if cmd in SYSTEM_DANGER or cmd.startswith("mkfs."):
        return machine(target)
    if cmd in READ_SUBCOMMANDS and cmd not in ("npm", "pnpm", "yarn", "kubectl", "helm"):
        return machine(target, "remove the package", data=0, classes={"install"})
    if cmd in ("kill", "pkill", "killall"):
        return make(rev=1, reach=1, target=target, undo="restart the process")
    script = plain(args)
    if cmd in ("npm", "pnpm", "yarn") and (script[:1] == ["test"] or (
            script[:1] == ["run"] and re.match(r"(?:test|build|lint|typecheck|check|verify)", "".join(script[1:2])))):
        return make(target=target)
    if sub in TEST_SUBCOMMANDS.get(cmd, ()) or cmd in TEST_VERBS:
        return make(target=target)
    if sub in PACKAGE_INSTALL.get(cmd, ()):
        return make(rev=1, target=target, undo="restore the lockfile or uninstall", classes={"install"})
    if cmd in ("claude", "codex"):
        return read_only(target) if has_flag(args, "--version", "--help") else make(rev=1, target=target)
    if cmd in READ_VERBS:
        return read_only(target)
    if head.startswith(("./", "/", "../")) or cmd.endswith((".sh", ".py")):
        return script_verdict(cmd, target, env)
    return unknown(target, env)


def bash_verdict(command: str, env: Env, depth: int = 0) -> Verdict:
    """The verdict of a whole command line: its simple commands, substitutions and redirects."""
    command = command.replace("\\\n", " ")
    if depth > 5:
        return unknown(command[:160], env)
    nested: list[Verdict] = []
    stdin: list[str] = []

    def strip_heredoc(match) -> str:
        quoted, body = match.group(1), match.group(4)
        before = command[:match.start()].rsplit("\n", 1)[-1]
        if FAR_HEREDOC_RE.search(before):  # the far side reads the body
            stdin.append(body)
            if not quoted:
                nested.extend(bash_verdict(sub, env, depth + 1)
                              for sub in substitutions(body.replace("'", " ").replace('"', " "))[0])
        elif re.search(r"\b(?:bash|sh|zsh)\b", before):
            nested.append(bash_verdict(body, env, depth + 1))
        elif re.search(r"\bpy(?:thon[\d.]*)?\b", before) and STATE_IMPORT_RE.search(body):
            nested.append(forging("python heredoc"))
        elif not quoted:  # the shell expands substitutions in an unquoted body
            nested.extend(bash_verdict(sub, env, depth + 1)
                          for sub in substitutions(body.replace("'", " ").replace('"', " "))[0])
        return match.group(3)

    text = re.sub(r"(?m)^[ \t]*#.*$", "", HEREDOC_RE.sub(strip_heredoc, command))
    if FETCHED_SCRIPT_RE.search(text):
        nested.append(command_verdict("remote", {"remote-exec"}, target=f"run a downloaded script: {command[:100]}"))
    inner, outer = substitutions(text)
    nested += [bash_verdict(sub, env, depth + 1) for sub in inner]
    try:
        tokens = tokenize(outer)
    except ValueError:
        return combine([*nested, unknown(command[:160], env)])
    verdicts, cwd = list(nested), env.cwd
    scratch = os.path.join(tempfile.gettempdir(), "harness-mktemp-")
    made = {name: scratch + name for name in MKTEMP_RE.findall(command)}
    values = dict(made)

    def filled(text: str) -> str:
        text = text.replace("$$", "PID").replace("$!", "PID").replace("$?", "0")
        return VARIABLE_RE.sub(lambda m: values.get(m.group(1) or m.group(2), m.group(0)), text)

    if stdin:
        env = replace(env, stdin="\n".join(stdin))
    env = replace(env, line=command)

    for parts, redirects, piped in split_segments(tokens):
        declared = parts[1:] if parts[:1] and parts[0] in DECLARING else parts
        assigned = [ASSIGNMENT_RE.fullmatch(p) for p in declared]
        if assigned and all(assigned):  # the shell keeps these for the commands that follow
            for name, value in (m.groups() for m in assigned):
                if name not in made:
                    values[name] = filled(value)
                    if "SUB" in value:  # the output of another command: unknown
                        del values[name]
        parts = [filled(p) for p in parts]
        redirects = [(append, filled(target)) for append, target in redirects]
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
    if server == "ccd_turn":
        return make(target=target)  # the session's own plan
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
