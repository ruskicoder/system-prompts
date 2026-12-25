"""The calls the harness stops. The other calls run.

`reason(command, args, ...)` returns a plain sentence for a call that destroys a filesystem, a home
or system folder, a whole repository, a volume, pool, VM or container, or a database, or that force
pushes or deletes a default branch. An empty string means the call runs. This list guards against
accidents. A script can get past the list.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

from shellparse import has_flag, plain, without_values

SYSTEM_PARENTS = ("/etc", "/usr", "/var", "/boot", "/lib", "/lib64", "/bin", "/sbin")
SYSTEM_FOLDERS = (*SYSTEM_PARENTS, "/opt", "/srv", "/sys", "/proc", "/dev", "/run")
DEFAULT_BRANCHES = ("main", "master", "trunk")
BLOCK_DEVICE_RE = re.compile(r"/dev/(?:sd[a-z]|hd[a-z]|vd[a-z]|xvd[a-z]|nvme\d|mmcblk\d|md\d|dm-\d|zd\d|loop\d"
                             r"|mapper/|disk/)")
DB_CLIENTS = ("psql", "mysql", "mariadb", "sqlite3", "mongosh", "mongo", "redis-cli", "cockroach",
              "clickhouse-client")
SQL_DESTROY_RE = re.compile(r"(?i)\b(?:drop\s+(?:database|schema|table)|truncate\s+(?:table\s+)?[\w\"`.]+"
                            r"|flushall|flushdb)\b|dropDatabase\s*\(|\.drop\s*\(")
DB_TOOL_RE = re.compile(r"\A(?:dropdb\b|(?:rails|rake) db:(?:drop|reset)|(?:npx )?prisma migrate reset)")
VARIABLE_RE = re.compile(r"\$\{?\w+\}?")
ALL_RE = re.compile(r"/(\*|\.\*|\.\[!\.\]\*|\{[^}]*\})\Z|\A(\*|\.\*)\Z")


def temporary(path: str) -> bool:
    """Scratch: the temp folders and the user's cache, where clones and build trees come and go."""
    roots = ("/tmp", "/var/tmp", "/dev/shm", tempfile.gettempdir(), os.path.realpath(Path.home() / ".cache"))
    return any(path.startswith(root.rstrip("/") + "/") for root in roots)


def folder_kind(path: str, home: str = "") -> str:
    """What a literal folder is, when removing it whole is a catastrophe."""
    parts = Path(path).parts
    if path == "/" or (len(parts) in (2, 3) and parts[1] in ("mnt", "media")) or (home and os.path.ismount(path)):
        return "a filesystem root"
    if path in ("/home", "/root", home) or (len(parts) == 3 and parts[1] == "home"):
        return "a home folder"
    if path in SYSTEM_FOLDERS or (len(parts) == 3 and f"/{parts[1]}" in SYSTEM_PARENTS and not temporary(path)):
        return "a system folder"
    return ""


def recursive_delete(raw: str, cwd: Path, remote: bool) -> str:
    """The reason a recursive delete of `raw` is stopped, or empty."""
    if "$" in raw and VARIABLE_RE.sub("", raw) in ("/", "/*", "/.", "/.*"):
        return "deletes a filesystem root when the variable is empty"
    match = ALL_RE.search(raw)
    contents = match.group(1) or match.group(2) if match else ""
    text = (raw[:match.start()] or ("/" if raw.startswith("/") else ".")) if match else raw
    if remote:  # no filesystem to look at: judge the words
        if text.rstrip("/") in ("~", "$HOME", "${HOME}"):
            return "deletes a home folder"
        if text.rstrip("/").endswith(".git"):
            return "deletes a repository's history"
        kind = folder_kind(os.path.normpath(text)) if text.startswith("/") else ""
        return f"deletes {kind}" if kind else ""
    home = os.path.realpath(Path.home())
    expanded = os.path.expandvars(os.path.expanduser(text))
    if "$" in expanded:
        return ""
    path = os.path.realpath(expanded if os.path.isabs(expanded) else os.path.join(cwd, expanded))
    kind = folder_kind(path, home)
    if kind:
        return f"deletes {kind}"
    if temporary(path) or (contents and contents != ".*"):  # `repo/*` keeps the history
        return ""
    if os.path.basename(path) == ".git" and os.path.isdir(path):
        return "deletes a repository's history"
    if os.path.isdir(os.path.join(path, ".git")):
        return "deletes a whole repository"
    try:
        held = any(os.path.isdir(os.path.join(entry.path, ".git")) for entry in os.scandir(path) if entry.is_dir())
    except OSError:
        held = False
    return "deletes a folder that holds whole repositories" if held else ""


def default_branches(cwd: Path, remote: bool) -> tuple:
    if remote:
        return DEFAULT_BRANCHES
    return (*DEFAULT_BRANCHES, git_name(cwd, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").split("/", 1)[-1])


def git_name(cwd: Path, *args) -> str:
    try:
        done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def git(args: list[str], cwd: Path, remote: bool) -> str:
    while args and args[0].startswith("-"):
        flag, args = args[0], args[1:]
        if flag in ("-C", "-c") and args:
            value, args = args[0], args[1:]
            if flag == "-C":
                cwd = Path(os.path.realpath(os.path.join(cwd, os.path.expanduser(value))))
    sub, rest = (args[0], args[1:]) if args else ("", [])
    if sub == "branch" and has_flag(rest, "-D", "-d", "--delete"):
        gone = set(plain(rest)) & set(default_branches(cwd, remote))
        return "deletes the default branch" if gone else ""
    if sub != "push" or has_flag(rest, "--dry-run", "-n"):
        return ""
    forced = has_flag(rest, "-f", "--force", "--force-with-lease") or any(a.startswith("+") for a in rest)
    removing = has_flag(rest, "-d", "--delete") or any(a.startswith(":") for a in rest)
    if has_flag(rest, "--mirror") or (forced and has_flag(rest, "--all")):
        return "force-pushes or deletes the branches of a remote"
    if not (forced or removing):
        return ""
    refs = plain(without_values(rest, "-o", "--push-option", "--repo", "--receive-pack"))[1:]
    current = "" if remote else git_name(cwd, "rev-parse", "--abbrev-ref", "HEAD")
    targets = [r.lstrip("+").split(":")[-1].removeprefix("refs/heads/") for r in refs] or ["HEAD"]
    targets = [current if t == "HEAD" else t for t in targets]
    if any(not t or "$" in t or t in default_branches(cwd, remote) for t in targets):
        return "force-pushes or deletes the default branch"
    return ""


def volumes(cmd: str, args: list[str]) -> str:
    """Destroying a filesystem, volume, pool, VM or container."""
    words = plain(args)
    first, second = (words + ["", ""])[:2]
    if cmd.startswith("mkfs") or cmd == "mke2fs":
        return "formats a filesystem"
    if cmd == "wipefs" and has_flag(args, "-a", "--all", "-o", "--offset"):
        return "wipes a filesystem"
    if cmd == "blkdiscard" or (cmd == "sgdisk" and has_flag(args, "-Z", "--zap-all")) \
            or (cmd == "parted" and {"rm", "mklabel", "mktable"} & set(args)) \
            or (cmd == "cryptsetup" and {"luksFormat", "erase", "luksErase"} & set(args)):
        return "destroys a disk or partition"
    if cmd in ("lvremove", "vgremove", "pvremove") or (cmd in ("zpool", "zfs") and first == "destroy"):
        return "destroys a volume or pool"
    if (cmd in ("pct", "qm") and first == "destroy") or (cmd == "virsh" and first == "undefine"):
        return "destroys a VM or container"
    if cmd in ("terraform", "tofu", "pulumi") and (first == "destroy" or (first == "apply" and "-destroy" in args)):
        return "destroys provisioned infrastructure"
    if cmd in ("docker", "podman", "docker-compose"):
        words = plain(without_values(args, "-H", "--host", "--context", "-f", "--file", "-p", "--project-name"))
        first, second = (words + ["", ""])[:2]
        if cmd == "docker-compose":
            first, second = "compose", first
        if (first == "volume" and second in ("rm", "remove", "prune")) \
                or (first == "system" and second == "prune" and has_flag(args, "--volumes")) \
                or (first == "compose" and second == "down" and has_flag(args, "-v", "--volumes")):
            return "destroys a container volume"
    if cmd == "kubectl" and first == "delete" \
            and re.match(r"(?:namespaces?|ns|pvc?|persistentvolume(?:claim)?s?)(?:/|\Z)", second):
        return "destroys a namespace or a volume"
    return ""


def reason(cmd: str, args: list[str], *, cwd: Path, remote: bool = False, piped: bool = False,
           text: str = "") -> str:
    """`text` is the whole command line with its heredocs, for SQL that reaches a database client."""
    found = volumes(cmd, args)
    if found:
        return found
    if cmd == "rm" and has_flag(args, "-r", "-R", "--recursive"):
        return next(filter(None, (recursive_delete(a, cwd, remote) for a in plain(args))), "")
    if cmd == "find" and ("-delete" in args or re.search(r"-exec(?:dir)? +(?:\S*/)?rm\b", " ".join(args))):
        starts = []
        for arg in args:
            if arg.startswith(("-", "!", "(")):
                break
            starts.append(arg)
        filtered = {"-name", "-iname", "-path", "-regex", "-newer", "-mtime", "-mmin", "-size", "-empty"} & set(args)
        found = next(filter(None, (recursive_delete(s, cwd, remote) for s in starts or ["."])), "")
        return "" if filtered and "repositor" in found else found
    if cmd == "dd" and any(a.startswith("of=") and BLOCK_DEVICE_RE.match(a[3:]) for a in args):
        return "writes over a block device"
    if cmd == "git":
        return git(list(args), cwd, remote)
    if cmd in ("gh", "fj", "tea", "glab"):
        words = plain(without_values(args, "-R", "--repo", "-H", "--host", "--hostname", "-X", "--method"))
        if words[:2] == ["repo", "delete"]:
            return "deletes a repository"
        line = " ".join(args)
        if words[:1] == ["api"] and re.search(r"(?:-X|--method)[ =]?DELETE", line) \
                and re.search(rf"refs/heads/(?:{'|'.join(DEFAULT_BRANCHES)})\b", line):
            return "deletes the default branch"
    if DB_TOOL_RE.match(" ".join([cmd, *args])):
        return "drops a database"
    if cmd in DB_CLIENTS and SQL_DESTROY_RE.search(" ".join(args) + (" " + text if piped or "<<" in text else "")):
        return "drops or truncates a database"
    return ""
