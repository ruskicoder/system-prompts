#!/usr/bin/env python3
# In-house file of the prompt-orchestrator skill-distill pack. It replaces the upstream
# skills/skill-distill/scripts/distill.py of https://github.com/sybil-solutions/skill-distill at
# commit 4c3b307096aea36ecd6cffddf52d1b415cf63d68. The subcommand names and the run folder layout
# follow the upstream file. The code is new and runs every student trial in a rootless container.
"""skill-distill run manager: the deterministic half of the teacher and student loop.

The teacher (the agent that follows SKILL.md) writes the student skill and judges the trials.
This script keeps the bookkeeping fixed between iterations and runs each trial in a container:

  image     build the trial image from the Containerfile in the skill folder
  init      create a run: reference summary, frozen prompt, starting state, empty student skill
  trial     freeze the skill as iteration N and start K student trials, each in its own container
  status    show the state of each trial (pending, running, exit N, timed out)
  wait      block until the trials of an iteration end, or until --timeout seconds pass
  evidence  collect files, diff and checks.sh output in a second container with no network
  verdict   record the teacher's judgement of one trial in the ledger
  ledger    print the ledger
  report    write report.html: reference and trials side by side, for the user's pass or fail call
  accept    record the user's decision and copy the accepted skill to final/

Run layout (RUN is a folder such as runs/<task>):
  run.json          settings (secret values never; env key names only)
  prompt.md         the original task prompt, verbatim
  reference/        reference.md, reference.json, evidence/
  skill/            the student skill being edited (SKILL.md, scripts/, ...)
  checks.sh         optional task checks; gets WORKSPACE and OUT; exit 0 means pass
  acceptance.md     the teacher's list of observable acceptance points
  iters/NN/skill/   frozen copy of the skill for iteration NN
  iters/NN/tK/      workspace/, trace/, run.sh, stdout.log, exit_code, timed_out, evidence/, verdict.json
  iters/NN/proxy.log  hosts the allowlist proxy passed or refused
  ledger.jsonl      one line per verdict, and the user's decisions

Isolation (see SKILL.md, section "Trial boundary"):
  - podman first, docker second, rootless only; with neither, `trial` exits non-zero
  - the student container mounts only /work, a fresh one-commit repository on branch `trial`
  - /home and /tmp are empty tmpfs mounts, the root filesystem is read-only, the user is not root,
    all capabilities are dropped, no-new-privileges is set, and pids, memory and cpus are limited
  - the container joins an internal network; a host-side allowlist proxy passes only the model host
  - secret values go into a 0600 env file that is deleted once the container has started
  - checks.sh and capture_web.py run in a second container over a copy of /work, with no network

Environment overrides (tests and special hosts):
  SKILL_DISTILL_RUNTIME       path of the container runtime command (default: podman, then docker)
  SKILL_DISTILL_RUNTIME_KIND  podman or docker, for SKILL_DISTILL_RUNTIME (default: podman)
  SKILL_DISTILL_SLOTS         folder of the trial slot locks (default: ~/.cache/skill-distill/slots)
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import html
import json
import os
import re
import select
import shlex
import shutil
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
ADAPTERS = SKILL_DIR / "adapters"
TEMPLATE = SKILL_DIR / "templates" / "student-skill" / "SKILL.md"
CONTAINERFILE = SKILL_DIR / "Containerfile"
EXTRACT = HERE / "extract_session.py"
CAPTURE = HERE / "capture_web.py"

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?$")
ADAPTER_NAMES = ("claude", "omp", "opencode")
# codex is withdrawn: its bubblewrap sandbox cannot create a namespace inside the trial container
# (tested live on 2026-11-29), and the only way around is a sandbox bypass flag.
WITHDRAWN = {"codex": "the codex sandbox (bubblewrap) cannot start inside the trial container, and no "
                      "bypass flag is allowed. Use claude, omp or opencode as the student"}
DEFAULT_TRIALS = 2
DEFAULT_ITERATIONS = 3
DEFAULT_TIMEOUT_MIN = 30.0
MAX_PARALLEL = 4
EVIDENCE_TIMEOUT_S = 1800
# The proxy runs in the rootless runtime's network namespace, where a model server on this host is not
# always at the host's own address (live tests of 2026-12-01, podman 5.4.2 with pasta).
HOST_ENDPOINT_HINT = {
    "podman": "With pasta, the namespace holds a copy of the host's LAN address, so that address does not "
              "reach this host. A model server on this host is at 169.254.1.2 (podman's "
              "host.containers.internal) and must listen on a non-loopback address. Use 169.254.1.2 in "
              "--endpoint and in the provider base URL (SKILL.md, step 0).",
    "docker": "A model server on this host must listen on its LAN address, and --endpoint and the provider "
              "base URL must name that address (SKILL.md, step 0).",
}
SETUP_TIMEOUT_S = 1800
STOP_GRACE_S = 10
CONTAINER_UID = "1000"
CONTAINER_GID = "1000"
LIMITS = {"pids": "1024", "memory": "4g", "cpus": "2"}
IMAGE_REPO = "localhost/skill-distill"
IMAGE_FILES = ("Containerfile", "adapters/claude.sh", "adapters/omp.sh", "adapters/opencode.sh",
               "scripts/capture_web.py", "scripts/extract_session.py")
IN_IMAGE = "/opt/skill-distill"
RESERVED_ENV = {"HOME", "HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "NO_PROXY", "no_proxy",
                "MODEL", "WORKSPACE", "PROMPT_FILE", "TRACE_DIR", "ARGS_FILE", "SKILL_DISTILL_CONTAINER", "PATH"}
GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_TERMINAL_PROMPT": "0"}
GIT_SAFE = ["-c", "core.hooksPath=" + os.devnull, "-c", "core.logAllRefUpdates=false",
            "-c", "commit.gpgsign=false", "-c", "user.name=skill-distill", "-c", "user.email=skill-distill@localhost"]
SKILL_POINTER = ("\n\n---\nA skill for this task is at `.skill/{name}/SKILL.md` in this folder. "
                 "Read all of it before you start, and follow it.\n")
# Runs inside the evidence container. It reads the student's repository there, never on the host:
# a student can write .git/config (core.fsmonitor and others), and git on the host would run it.
EVIDENCE_SCRIPT = r"""set -u
cd /work || exit 2
g() { git -c safe.directory='*' -c core.fsmonitor=false -c core.hooksPath=/dev/null "$@"; }
{ g ls-files --others --cached --exclude-standard | grep -v -e '^\.skill/' -e '^\.distill/' | head -400; } > /out/files.txt 2>/dev/null
{ g add -A -n . > /dev/null 2>&1; g diff --stat HEAD; g status --short | head -200; } > /out/diffstat.txt 2>&1
if [ -f /checks/checks.sh ]; then
  bash /checks/checks.sh > /out/checks.stdout 2> /out/checks.stderr
  echo "$?" > /out/checks.exit
fi
exit 0
"""


class DistillError(SystemExit):
    """A refusal with a message; exits non-zero."""

    def __init__(self, message: str):
        super().__init__(f"skill-distill: {message}")


# ---------------------------------------------------------------- small helpers

def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def load(run) -> dict:
    return json.loads((Path(run) / "run.json").read_text())


def save(run, cfg: dict) -> None:
    (Path(run) / "run.json").write_text(json.dumps(cfg, indent=2) + "\n")


def iter_dir(run, n: int) -> Path:
    return Path(run) / "iters" / f"{n:02d}"


def last_iter(run) -> int:
    d = Path(run) / "iters"
    ns = [int(p.name) for p in d.iterdir() if p.name.isdigit()] if d.exists() else []
    return max(ns) if ns else 0


def trial_dirs(run, n: int) -> list[Path]:
    return sorted(p for p in iter_dir(run, n).glob("t*") if p.is_dir() and p.name[1:].isdigit())


def run_id(run) -> str:
    return hashlib.sha256(str(Path(run).resolve()).encode()).hexdigest()[:10]


def container_name(run, n: int, k: int | str) -> str:
    return f"sd-{run_id(run)}-i{n:02d}-{k}"


def validate_name(name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise DistillError(f"--name {name!r} must match {NAME_RE.pattern}")
    return name


def safe_rmtree(path, root) -> None:
    """Remove path only when it resolves to a folder strictly inside root."""
    path, root = Path(path), Path(root).resolve()
    if path.is_symlink():
        raise DistillError(f"refusing to remove {path}: it is a symbolic link")
    resolved = path.resolve()
    if resolved == root or root not in resolved.parents:
        raise DistillError(f"refusing to remove {resolved}: it is outside the run folder {root}")
    if resolved.exists():
        shutil.rmtree(resolved)


def safe_copy(src, dest, keep_symlinks: bool = True) -> None:
    """Copy a tree that a student wrote without following links out of it.

    Folders and regular files are copied. Symbolic links are recreated as links (keep_symlinks)
    or skipped. FIFOs, sockets and devices are skipped, so a planted FIFO cannot block the copy.
    """
    src, dest = Path(src), Path(dest)
    if src.is_symlink() or not src.is_dir():
        raise DistillError(f"{src} is not a plain folder")
    dest.mkdir(parents=True, exist_ok=True)
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        rel = Path(dirpath).relative_to(src)
        target = dest / rel
        target.mkdir(parents=True, exist_ok=True)
        for name in list(dirnames) + filenames:
            p = Path(dirpath) / name
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                if name in dirnames:
                    dirnames.remove(name)
                if keep_symlinks:
                    os.symlink(os.readlink(p), target / name)
            elif stat.S_ISDIR(st.st_mode):
                continue
            elif stat.S_ISREG(st.st_mode):
                shutil.copyfile(p, target / name, follow_symlinks=False)
                os.chmod(target / name, st.st_mode & 0o777)


def kill_group(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=5)
    except (ProcessLookupError, PermissionError):
        return
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def run_group(argv, timeout: float, **kw) -> subprocess.CompletedProcess:
    """Run a host-side child in its own process group; kill the whole group on timeout."""
    kw.setdefault("stdout", subprocess.PIPE)
    kw.setdefault("stderr", subprocess.PIPE)
    proc = subprocess.Popen(argv, start_new_session=True, text=True, **kw)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_group(proc)
        out, err = proc.communicate()
        return subprocess.CompletedProcess(argv, 124, out, (err or "") + f"\ntimed out after {timeout} s")
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def git(args, cwd=None, timeout: float = 600, **kw) -> subprocess.CompletedProcess:
    env = {**os.environ, **GIT_ENV}
    return run_group(["git", *GIT_SAFE, *args], timeout, cwd=cwd, env=env, **kw)


# ---------------------------------------------------------------- container runtime

class Runtime:
    def __init__(self, cmd: str, kind: str):
        if kind not in ("podman", "docker"):
            raise DistillError(f"unknown runtime kind {kind!r}")
        self.cmd, self.kind = cmd, kind

    def __call__(self, *args, timeout: float = 120, **kw) -> subprocess.CompletedProcess:
        return run_group([self.cmd, *args], timeout, **kw)


def find_runtime() -> Runtime:
    """podman first, docker second, rootless only. No fallback runs a trial outside a container."""
    override = os.environ.get("SKILL_DISTILL_RUNTIME")
    if override:
        rt = Runtime(override, os.environ.get("SKILL_DISTILL_RUNTIME_KIND", "podman"))
    elif shutil.which("podman"):
        rt = Runtime(shutil.which("podman"), "podman")
    elif shutil.which("docker"):
        rt = Runtime(shutil.which("docker"), "docker")
    else:
        raise DistillError("no container runtime on PATH. Install rootless podman (preferred) or rootless "
                           "docker. Trials never run outside a container.")
    if rt.kind == "podman":
        r = rt("info", "--format", "{{.Host.Security.Rootless}}")
        rootless = r.returncode == 0 and r.stdout.strip() == "true"
    else:
        r = rt("info", "--format", "{{json .SecurityOptions}}")
        rootless = r.returncode == 0 and "name=rootless" in r.stdout
    if not rootless:
        raise DistillError(f"{rt.kind} is not running rootless ({(r.stderr or r.stdout).strip()[:200]}). "
                           "Trials run only in a rootless container: under a rootful daemon the student "
                           "reaches host services on the internal network gateway without the proxy, and "
                           "a kernel escape lands as host root (SKILL.md, section Trial boundary).")
    return rt


def netns_prefix(rt: Runtime) -> list[str]:
    """Command prefix that runs the proxy in the network namespace of the rootless runtime.

    Rootless podman and rootless docker keep their bridge networks in a separate network namespace,
    so the proxy listens there, on the gateway of the internal network, and still reaches the internet.
    """
    if rt.kind == "podman":
        return [rt.cmd, "unshare", "--rootless-netns"]
    # The rootlesskit child holds the bridge networks. With detach-netns (rootlesskit 2), dockerd itself
    # stays in the host network namespace, so docker.pid is only the fallback for older layouts
    # (live test of 2026-12-01, docker 29.7.2).
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    pid_file = runtime_dir / "dockerd-rootless" / "child_pid"
    if not pid_file.exists():
        pid_file = runtime_dir / "docker.pid"
    try:
        pid = pid_file.read_text().strip()
    except OSError as e:
        raise DistillError(f"cannot read {pid_file} to enter the rootless docker network namespace: {e}")
    if not pid.isdigit():
        raise DistillError(f"{pid_file} does not hold a process id")
    return ["nsenter", "-U", "--preserve-credentials", "-n", "-t", pid]


def image_tag() -> str:
    h = hashlib.sha256()
    for rel in IMAGE_FILES:
        h.update(rel.encode() + b"\0" + (SKILL_DIR / rel).read_bytes() + b"\0")
    return f"{IMAGE_REPO}:{h.hexdigest()[:12]}"


def common_flags(rt: Runtime) -> list[str]:
    flags = ["--read-only",
             "--tmpfs", "/home:rw,nosuid,nodev,size=512m,mode=1777",
             "--tmpfs", "/tmp:rw,nosuid,nodev,size=1g,mode=1777",
             "--user", f"{CONTAINER_UID}:{CONTAINER_GID}",
             "--cap-drop=ALL", "--security-opt", "no-new-privileges",
             "--pids-limit", LIMITS["pids"], "--memory", LIMITS["memory"], "--cpus", LIMITS["cpus"],
             "--label", "skill-distill=1"]
    if rt.kind == "podman":
        flags.append(f"--userns=keep-id:uid={CONTAINER_UID},gid={CONTAINER_GID}")
    return flags


def mount(rt: Runtime, host, inside: str, mode: str = "rw") -> list[str]:
    opts = mode + (",Z" if rt.kind == "podman" else "")
    return ["-v", f"{Path(host).resolve()}:{inside}:{opts}"]


def student_argv(rt: Runtime, cfg: dict, name: str, ws, network: str, proxy_url: str,
                 env_file, image: str) -> list[str]:
    """The full argv that starts one student trial (design points 1 to 6)."""
    argv = [rt.cmd, "run", "-d", "--name", name, "--network", network, *common_flags(rt),
            *mount(rt, ws, "/work", "rw"), "-w", "/work", "--env-file", str(env_file)]
    env = {"HOME": "/home", "HTTPS_PROXY": proxy_url, "HTTP_PROXY": proxy_url, "https_proxy": proxy_url,
           "http_proxy": proxy_url, "NO_PROXY": "", "no_proxy": "", "MODEL": cfg["model"],
           "WORKSPACE": "/work", "PROMPT_FILE": "/work/.distill/prompt.md",
           "TRACE_DIR": "/work/.distill/trace", "ARGS_FILE": "/work/.distill/student-args",
           "SKILL_DISTILL_CONTAINER": "1"}
    for k, v in env.items():
        argv += ["-e", f"{k}={v}"]
    return argv + [image, "bash", f"{IN_IMAGE}/adapters/{cfg['adapter']}.sh"]


def evidence_argv(rt: Runtime, name: str, work_copy, out, checks, image: str) -> list[str]:
    """The argv of the evidence container: a copy of /work, no network, no secrets (design point 8)."""
    argv = [rt.cmd, "run", "-d", "--name", name, "--network", "none", *common_flags(rt),
            "--shm-size", "1g", *mount(rt, work_copy, "/work", "rw"), *mount(rt, out, "/out", "rw")]
    if checks is not None:
        argv += mount(rt, checks, "/checks/checks.sh", "ro")
    argv += ["-w", "/work", "-e", "HOME=/home", "-e", "WORKSPACE=/work", "-e", "OUT=/out",
             "-e", f"CAPTURE_WEB={IN_IMAGE}/scripts/capture_web.py", image, "bash", "-c", EVIDENCE_SCRIPT]
    return argv


def stop_container(rt: Runtime, name: str) -> None:
    """Timeout path: stop with a 10 s grace period, then kill. Ends the whole process tree."""
    rt("stop", "-t", str(STOP_GRACE_S), name, timeout=STOP_GRACE_S + 60)
    rt("kill", name, timeout=60)


def wait_container(rt: Runtime, name: str, timeout_s: float, log_path=None) -> tuple[int, bool]:
    """Wait for a container; on expiry stop it, then kill it. Returns (exit code, timed out)."""
    logs = None
    log_f = open(log_path, "a") if log_path else None
    try:
        if log_f:
            logs = subprocess.Popen([rt.cmd, "logs", "-f", name], stdout=log_f, stderr=subprocess.STDOUT,
                                    start_new_session=True)
        waiter = subprocess.Popen([rt.cmd, "wait", name], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, start_new_session=True)
        try:
            out, _ = waiter.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            stop_container(rt, name)
            kill_group(waiter)
            waiter.communicate()
            return 124, True
        try:
            code = int(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            code = 125
        if logs:
            try:
                logs.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass
        return code, False
    finally:
        kill_group(logs)
        if log_f:
            log_f.close()


# ---------------------------------------------------------------- secrets

def resolve_env(keys: list[str], given: list[str] | None) -> dict[str, str]:
    """Values for the run's env keys: from --env KEY=VALUE, else from the host environment."""
    values: dict[str, str] = {}
    for kv in given or []:
        k, sep, v = kv.partition("=")
        if not sep:
            if k not in os.environ:
                raise DistillError(f"--env {k}: the host environment has no {k}")
            v = os.environ[k]
        values[k] = v
    for k in keys:
        if k not in values:
            if k not in os.environ:
                raise DistillError(f"env key {k} has no value: pass --env {k}=VALUE or export {k}")
            values[k] = os.environ[k]
    for k, v in values.items():
        if not ENV_KEY_RE.fullmatch(k) or k in RESERVED_ENV:
            raise DistillError(f"env key {k!r} is not allowed")
        if "\n" in v or "\r" in v or "\0" in v:
            raise DistillError(f"env value of {k} holds a line break or NUL, which an env file cannot carry")
    return values


def write_env_file(values: dict[str, str]) -> Path:
    """Write KEY=VALUE lines to a 0600 file in a fresh 0700 temp folder."""
    folder = Path(tempfile.mkdtemp(prefix="sd-env-"))
    os.chmod(folder, 0o700)
    path = folder / "env"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        for k, v in values.items():
            f.write(f"{k}={v}\n")
    return path


def remove_env_file(path: Path | None) -> None:
    if path is None:
        return
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    try:
        os.rmdir(path.parent)
    except OSError:
        pass


# ---------------------------------------------------------------- workspace

def make_workspace(cfg: dict, dest) -> None:
    """Build /work: `git archive <start-commit>` into a new repository with one commit on `trial`.

    The new repository has no source branch, no history past the start commit, no remote and no
    reflog, so the reference answer is not reachable from it.
    """
    dest = Path(dest)
    dest.mkdir(parents=True)
    base = cfg["base"]
    if base["kind"] == "git":
        proc = subprocess.Popen(["git", "-C", base["path"], "archive", "--format=tar", base["ref"]],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        try:
            with tarfile.open(fileobj=proc.stdout, mode="r|") as tar:
                tar.extractall(dest, filter="data")
        finally:
            proc.stdout.close()
            err = proc.stderr.read().decode(errors="replace")
            proc.stderr.close()
            if proc.wait() != 0:
                raise DistillError(f"git archive {base['ref']} failed: {err.strip()}")
    for args in (["init", "-q", "--template=", "--initial-branch=trial", str(dest)],
                 ["-C", str(dest), "add", "-A", "-f"],
                 ["-C", str(dest), "commit", "-q", "--allow-empty", "--no-verify", "-m", "start"],
                 ["-C", str(dest), "config", "core.logAllRefUpdates", "false"]):
        r = git(args)
        if r.returncode:
            raise DistillError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    logs = dest / ".git" / "logs"
    if logs.exists():
        shutil.rmtree(logs)
    if cfg.get("setup"):
        # The user's own setup command on the user's own code, before the student starts.
        r = run_group(["bash", "-c", cfg["setup"]], SETUP_TIMEOUT_S, cwd=dest)
        if r.returncode:
            raise DistillError(f"setup failed in {dest}:\n{r.stdout}\n{r.stderr}")


def stage_trial(cfg: dict, it: Path, t: Path, prompt: str) -> None:
    ws = t / "workspace"
    make_workspace(cfg, ws)
    shutil.copytree(it / "skill", ws / ".skill" / cfg["name"])
    distill = ws / ".distill"
    (distill / "trace").mkdir(parents=True)
    (distill / "prompt.md").write_text(prompt)
    (distill / "student-args").write_text("".join(a + "\n" for a in cfg.get("student_args", [])))
    (ws / ".git" / "info").mkdir(exist_ok=True)
    with open(ws / ".git" / "info" / "exclude", "a") as f:
        f.write("\n.skill/\n.distill/\n")
    (t / "trace").mkdir()


def open_for_container_user(rt: Runtime, path) -> None:
    """Rootless docker maps container uid 1000 to a subordinate uid: open the folder to it."""
    if rt.kind != "docker":
        return
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        os.chmod(dirpath, 0o777)
        for f in filenames:
            p = os.path.join(dirpath, f)
            if not os.path.islink(p):
                os.chmod(p, os.lstat(p).st_mode | 0o666)


def release_for_host(rt: Runtime, path, image: str) -> None:
    """Rootless docker: files the container user made belong to a subordinate uid, and a 0755 folder
    among them blocks the host user from deleting the run. A second container, as the same uid with
    the same flags and no network, opens what that uid owns (live test of 2026-12-01)."""
    if rt.kind != "docker":
        return
    run_group([rt.cmd, "run", "--rm", "--network", "none", *common_flags(rt), *mount(rt, path, "/x", "rw"),
               image, "find", "/x", "!", "-type", "l", "-user", CONTAINER_UID, "-exec", "chmod", "a+rwX", "{}", "+"],
              600)


# ---------------------------------------------------------------- allowlist proxy

def parse_hostport(value: str, default_port: int | None = None) -> tuple[str, int | None]:
    value = value.strip().lower()
    if value.startswith("["):
        host, _, rest = value[1:].partition("]")
        port = rest[1:] if rest.startswith(":") else ""
    else:
        host, _, port = value.rpartition(":") if value.count(":") == 1 else (value, "", "")
    if not port:
        return host, default_port
    if not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"bad port in {value!r}")
    return host, int(port)


class Allowlist:
    def __init__(self, entries: list[str]):
        self.entries = [parse_hostport(e) for e in entries]

    def allows(self, host: str, port: int) -> bool:
        host = host.strip().lower().rstrip(".")
        return any(h == host and (p is None or p == port) for h, p in self.entries)


class ProxyHandler(socketserver.BaseRequestHandler):
    """HTTP CONNECT and plain HTTP forwarding to the allowlisted hosts only. Works on the raw socket,
    so bytes the client sent after the request head are forwarded, never waited for."""

    head_limit = 65536

    def log(self, verdict: str, method: str, target: str) -> None:
        line = f"{now()} {verdict} {method} {target} from {self.client_address[0]}\n"
        with self.server.log_lock:
            with open(self.server.log_path, "a") as f:
                f.write(line)

    def refuse(self, method: str, target: str, code: str = "403 Forbidden") -> None:
        self.log("REFUSED", method, target)
        self.request.sendall(f"HTTP/1.1 {code}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())

    def read_head(self) -> tuple[bytes, bytes] | None:
        buf = b""
        while b"\r\n\r\n" not in buf:
            if len(buf) > self.head_limit:
                return None
            data = self.request.recv(8192)
            if not data:
                return None
            buf += data
        head, _, rest = buf.partition(b"\r\n\r\n")
        return head, rest

    def handle(self) -> None:
        self.request.settimeout(60)
        try:
            got = self.read_head()
            if got is None:
                return self.refuse("?", "unreadable-request", "400 Bad Request")
            head, rest = got
            lines = head.split(b"\r\n")
            parts = lines[0].decode("latin-1").split()
            if len(parts) != 3:
                return self.refuse("?", repr(lines[0][:80]), "400 Bad Request")
            method, target, _ = parts
            if method.upper() == "CONNECT":
                host, port = parse_hostport(target, 443)
                if not self.server.allowlist.allows(host, port):
                    return self.refuse("CONNECT", f"{host}:{port}")
                upstream = socket.create_connection((host, port), timeout=30)
                self.log("ALLOWED", "CONNECT", f"{host}:{port}")
                self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                return self.pipe(upstream, rest)
            m = re.match(r"^http://([^/]+)(/.*)?$", target, re.I)
            if not m:
                return self.refuse(method, target[:120], "400 Bad Request")
            host, port = parse_hostport(m.group(1), 80)
            if not self.server.allowlist.allows(host, port):
                return self.refuse(method, f"{host}:{port}")
            upstream = socket.create_connection((host, port), timeout=30)
            self.log("ALLOWED", method, f"{host}:{port}")
            kept = [h for h in lines[1:] if not h.lower().startswith((b"proxy-", b"connection:"))]
            first = (f"{method} {m.group(2) or '/'} HTTP/1.1\r\n".encode() + b"".join(h + b"\r\n" for h in kept)
                     + b"Connection: close\r\n\r\n" + rest)
            return self.pipe(upstream, first)
        except (OSError, ValueError) as e:
            try:
                self.refuse("?", f"error {type(e).__name__}", "502 Bad Gateway")
            except OSError:
                pass

    def pipe(self, upstream: socket.socket, first: bytes) -> None:
        client = self.request
        client.settimeout(None)
        upstream.settimeout(None)
        with upstream:
            if first:
                upstream.sendall(first)
            socks = [client, upstream]
            while True:
                readable, _, _ = select.select(socks, [], [], 300)
                if not readable:
                    return
                for s in readable:
                    data = s.recv(65536)
                    if not data:
                        return
                    (upstream if s is client else client).sendall(data)


class ProxyServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, bind: str, port: int, allow: list[str], log_path):
        self.allowlist = Allowlist(allow)
        self.log_path = str(log_path)
        self.log_lock = threading.Lock()
        super().__init__((bind, port), ProxyHandler)


def reach(entries: list[tuple[str, int | None]]) -> str:
    """Connect once to each allowed endpoint from where the proxy runs. Returns REACH OK or the first failure."""
    for host, port in entries:
        try:
            socket.create_connection((host, port or 443), timeout=5).close()
        except OSError as e:
            return f"UNREACHABLE {host}:{port or 443} {type(e).__name__}: {e}"
    return "REACH OK"


def cmd_proxy(a) -> None:
    server = ProxyServer(a.bind, a.port, a.allow, a.log)
    print(f"LISTEN {server.server_address[1]}", flush=True)
    print(reach(server.allowlist.entries), flush=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    server.serve_forever()


# ---------------------------------------------------------------- trial slots (fan-out cap)

class Slot:
    """One of MAX_PARALLEL lock files, shared by every run of this user on this host."""

    def __init__(self, poll_s: float = 2.0):
        folder = Path(os.environ.get("SKILL_DISTILL_SLOTS", Path.home() / ".cache" / "skill-distill" / "slots"))
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.poll_s, self.fd = folder, poll_s, None

    def __enter__(self):
        while True:
            for i in range(MAX_PARALLEL):
                fd = os.open(self.folder / f"slot-{i}", os.O_RDWR | os.O_CREAT, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.fd = fd
                    return self
                except BlockingIOError:
                    os.close(fd)
            time.sleep(self.poll_s)

    def __exit__(self, *exc):
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


# ---------------------------------------------------------------- trial launch

def write_run_sh(t: Path, argv: list[str], env_keys: list[str]) -> Path:
    keys = " ".join(env_keys) if env_keys else "(none)"
    body = ("#!/usr/bin/env bash\n"
            "# Generated by distill.py. Starts this trial in its container; every value is quoted with\n"
            "# shlex.quote. The env file holds the secret values and is deleted once the container starts.\n"
            f"# Env keys in the env file: {keys}\n"
            "set -euo pipefail\n"
            "exec " + " ".join(shlex.quote(str(x)) for x in argv) + "\n")
    path = t / "run.sh"
    path.write_text(body)
    os.chmod(path, 0o700)
    return path


def launch_trial(rt: Runtime, cfg: dict, run: Path, n: int, t: Path, values: dict[str, str],
                 network: str, proxy_url: str, image: str) -> str:
    """Write the env file and run.sh, start the container, delete the env file. Returns the name."""
    name = container_name(run, n, t.name)
    env_file = write_env_file(values)
    try:
        argv = student_argv(rt, cfg, name, t / "workspace", network, proxy_url, env_file, image)
        run_sh = write_run_sh(t, argv, sorted(values))
        (t / "started_at").write_text(now() + "\n")
        r = run_group(["bash", str(run_sh)], 300)
        if r.returncode:
            raise DistillError(f"container start failed for {t}: {r.stderr.strip()[:500]}")
    finally:
        remove_env_file(env_file)
    return name


def finish_trial(rt: Runtime, t: Path, name: str, timeout_s: float, image: str | None = None) -> None:
    code, timed_out = wait_container(rt, name, timeout_s, t / "stdout.log")
    if timed_out:
        (t / "timed_out").write_text(f"{now()} after {timeout_s:.0f} s\n")
    rt("rm", "-f", name, timeout=120)
    release_for_host(rt, t / "workspace", image or image_tag())
    (t / "exit_code").write_text(f"{code}\n")
    (t / "ended_at").write_text(now() + "\n")
    trace = t / "workspace" / ".distill" / "trace"
    if trace.is_dir() and not trace.is_symlink():
        safe_copy(trace, t / "trace", keep_symlinks=False)


def supervise(run: Path, n: int, values: dict[str, str], endpoint: str, rt: Runtime | None = None) -> None:
    """Long-lived host process for one iteration: network, proxy, slots, launches and timeouts."""
    rt = rt or find_runtime()
    cfg = load(run)
    it = iter_dir(run, n)
    net = f"sd-{run_id(run)}-i{n:02d}"
    image = cfg.get("image") or image_tag()
    proxy = None
    try:
        r = rt("network", "create", "--internal", net)
        if r.returncode:
            raise DistillError(f"network create failed: {r.stderr.strip()}")
        fmt = "{{range .Subnets}}{{.Gateway}}{{end}}" if rt.kind == "podman" else "{{range .IPAM.Config}}{{.Gateway}}{{end}}"
        gateway = rt("network", "inspect", net, "--format", fmt).stdout.strip()
        if not gateway:
            raise DistillError(f"network {net} has no gateway address for the proxy")
        proxy = subprocess.Popen([*netns_prefix(rt), sys.executable, "-I", str(Path(__file__).resolve()), "proxy",
                                  "--bind", "0.0.0.0", "--port", "0", "--allow", endpoint,
                                  "--log", str(it / "proxy.log")],
                                 stdout=subprocess.PIPE, text=True, start_new_session=True)
        first = proxy.stdout.readline().split()
        if len(first) != 2 or first[0] != "LISTEN":
            raise DistillError("the allowlist proxy did not start")
        reached = proxy.stdout.readline().strip()
        if reached != "REACH OK":
            raise DistillError(f"the proxy cannot reach the model endpoint {endpoint} from the {rt.kind} network "
                               f"namespace ({reached}). {HOST_ENDPOINT_HINT[rt.kind]}")
        host = f"[{gateway}]" if ":" in gateway else gateway
        proxy_url = f"http://{host}:{first[1]}"
        timeout_s = float(cfg["timeout_min"]) * 60

        def one(t: Path) -> None:
            try:
                with Slot():
                    name = launch_trial(rt, cfg, run, n, t, values, net, proxy_url, image)
                    finish_trial(rt, t, name, timeout_s, image)
            except BaseException as e:  # noqa: BLE001 - record every failure in the trial folder
                (t / "exit_code").write_text("125\n")
                (t / "error.txt").write_text(f"{type(e).__name__}: {e}\n")

        threads = [threading.Thread(target=one, args=(t,)) for t in trial_dirs(run, n)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
    except BaseException as e:
        # A failure before the trials start: end each trial with the reason, so `wait` returns.
        for t in trial_dirs(run, n):
            if not done(t):
                (t / "exit_code").write_text("125\n")
                (t / "error.txt").write_text(f"{type(e).__name__}: {e}\n")
        raise
    finally:
        values.clear()
        kill_group(proxy)
        rt("network", "rm", net)


# ---------------------------------------------------------------- subcommands

def cmd_image(a) -> None:
    rt = find_runtime()
    tag = image_tag()
    with tempfile.TemporaryDirectory(prefix="sd-image-") as ctx:
        for rel in IMAGE_FILES:
            (Path(ctx) / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SKILL_DIR / rel, Path(ctx) / rel)
        r = run_group([rt.cmd, "build", "-t", tag, "-f", str(Path(ctx) / "Containerfile"), ctx], 7200,
                      stdout=None, stderr=None)
    if r.returncode:
        raise DistillError(f"image build failed (exit {r.returncode})")
    print(tag)


def cmd_init(a) -> None:
    run = Path(a.run).resolve()
    run.mkdir(parents=True, exist_ok=True)
    if (run / "run.json").exists() and not a.force:
        raise DistillError(f"{run}/run.json exists (use --force)")
    adapter, _, model = a.student.partition(":")
    if adapter in WITHDRAWN:
        raise DistillError(f"student harness {adapter} is not supported: {WITHDRAWN[adapter]}")
    if adapter not in ADAPTER_NAMES or not (ADAPTERS / f"{adapter}.sh").exists():
        raise DistillError(f"no adapter {adapter!r}; choose one of {', '.join(ADAPTER_NAMES)}")
    if not model or "\n" in model:
        raise DistillError("--student needs adapter:model with a one-line model id")
    if a.base == "empty":
        base = {"kind": "empty"}
    else:
        path, _, ref = a.base.partition("@")
        path = str(Path(path).resolve())
        r = git(["-C", path, "rev-parse", "--verify", (ref or "HEAD") + "^{commit}"])
        if r.returncode:
            raise DistillError(f"{a.base}: not a commit ({r.stderr.strip()})")
        base = {"kind": "git", "path": path, "ref": r.stdout.strip()}
    name = validate_name(a.name or "reproduce-" + run.name)
    if a.trials and not 1 <= a.trials <= MAX_PARALLEL:
        raise DistillError(f"--trials must be 1 to {MAX_PARALLEL}")
    endpoint = a.endpoint or ""
    if endpoint and not HOST_RE.fullmatch(endpoint):
        raise DistillError(f"--endpoint {endpoint!r} must be HOST or HOST:PORT")
    env_keys = []
    for kv in a.env or []:
        k, sep, _ = kv.partition("=")
        if sep:
            print(f"note: run.json keeps the key {k} only; give the value at trial time (--env or export)")
        if not ENV_KEY_RE.fullmatch(k) or k in RESERVED_ENV:
            raise DistillError(f"env key {k!r} is not allowed")
        env_keys.append(k)
    student_args = shlex.split(a.student_args or "")
    if any("\n" in w or "\0" in w for w in student_args):
        raise DistillError("--student-args words may not hold a line break")
    cfg = {"created": now(), "name": name, "adapter": adapter, "model": model,
           "student_args": student_args, "env_keys": sorted(set(env_keys)),
           "endpoint": endpoint, "base": base, "setup": a.setup or "", "timeout_min": a.timeout_min,
           "trials": a.trials or DEFAULT_TRIALS, "max_iters": a.max_iters,
           "reference_log": str(Path(a.reference).resolve()) if a.reference else "",
           "reference_workspace": str(Path(a.reference_workspace).resolve()) if a.reference_workspace else ""}
    if Path(a.prompt).resolve() != (run / "prompt.md").resolve():
        shutil.copy(a.prompt, run / "prompt.md")
    (run / "reference").mkdir(exist_ok=True)
    if a.reference:
        r = run_group([sys.executable, "-I", str(EXTRACT), a.reference, "-o", str(run / "reference/reference.md"),
                       "--json", str(run / "reference/reference.json")], 600)
        print(r.stdout.strip() or r.stderr.strip())
    skill = run / "skill"
    if not skill.exists():
        skill.mkdir()
        (skill / "SKILL.md").write_text(TEMPLATE.read_text().replace("{{name}}", name)
                                        .replace("{{model}}", model).replace("{{harness}}", adapter))
    save(run, cfg)
    print(f"run ready: {run}\n  student: {adapter} / {model}\n  skill:   {skill}/SKILL.md (edit this)")


def supervisor_alive(it: Path) -> bool:
    pid_file = it / "supervisor.pid"
    if not pid_file.exists():
        return False
    try:
        os.kill(int(pid_file.read_text().strip()), 0)
        return True
    except (ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True


def cmd_trial(a) -> None:
    run = Path(a.run).resolve()
    cfg = load(run)
    validate_name(cfg["name"])
    k = a.k or cfg.get("trials", DEFAULT_TRIALS)
    if not 1 <= k <= MAX_PARALLEL:
        raise DistillError(f"-k must be 1 to {MAX_PARALLEL}: parallel trials never exceed {MAX_PARALLEL}")
    prev = last_iter(run)
    if prev and supervisor_alive(iter_dir(run, prev)):
        raise DistillError(f"iteration {prev} is still running; wait for it first")
    n = a.iter or prev + 1
    if n > cfg.get("max_iters", DEFAULT_ITERATIONS):
        raise DistillError(f"iteration {n} is past the limit of {cfg.get('max_iters')} (set by init --max-iters)")
    endpoint = a.endpoint or cfg.get("endpoint")
    if not endpoint or not HOST_RE.fullmatch(endpoint):
        raise DistillError("give the model endpoint host: trial --endpoint HOST[:PORT] (or init --endpoint)")
    rt = find_runtime()
    image = image_tag()
    if rt("image", "inspect", image).returncode:
        raise DistillError(f"image {image} is missing: run `python3 {Path(__file__).name} image` first")
    values = resolve_env(cfg.get("env_keys", []), a.env)
    it = iter_dir(run, n)
    if it.exists():
        raise DistillError(f"{it} exists; use a new --iter")
    shutil.copytree(run / "skill", it / "skill")
    prompt = (run / "prompt.md").read_text().rstrip() + SKILL_POINTER.format(name=cfg["name"])
    for i in range(1, k + 1):
        t = it / f"t{i}"
        t.mkdir(parents=True)
        stage_trial(cfg, it, t, prompt)
        open_for_container_user(rt, t / "workspace")
    log = open(it / "supervisor.log", "w")
    proc = subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "_supervise", str(run),
                             "--iter", str(n), "--endpoint", endpoint],
                            stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, text=True,
                            start_new_session=True)
    proc.stdin.write(json.dumps(values))
    proc.stdin.close()
    values.clear()
    (it / "supervisor.pid").write_text(f"{proc.pid}\n")
    print(f"iteration {n}: {k} trials, {rt.kind} image {image}, endpoint {endpoint}, "
          f"timeout {cfg['timeout_min']} min, at most {MAX_PARALLEL} at once")
    print(f"  python3 {Path(__file__).name} wait {run}")


def cmd_supervise(a) -> None:
    values = json.loads(sys.stdin.read() or "{}")
    supervise(Path(a.run).resolve(), a.iter, values, a.endpoint)


def state(t: Path) -> str:
    if (t / "timed_out").exists():
        return "timed out"
    if (t / "exit_code").exists():
        return f"exit {(t / 'exit_code').read_text().strip()}"
    return "running" if (t / "started_at").exists() else "pending"


def done(t: Path) -> bool:
    return (t / "exit_code").exists() or (t / "timed_out").exists()


def cmd_status(a) -> None:
    run = Path(a.run).resolve()
    n = a.iter or last_iter(run)
    for t in trial_dirs(run, n):
        log = t / "stdout.log"
        tail = log.read_text(errors="replace").strip().splitlines()[-1:] if log.exists() else []
        print(f"i{n:02d}/{t.name}: {state(t):10} {tail[0][:120] if tail else ''}")


def cmd_wait(a) -> None:
    run = Path(a.run).resolve()
    n = a.iter or last_iter(run)
    deadline = time.time() + a.timeout
    while True:
        ts = trial_dirs(run, n)
        if ts and all(done(t) for t in ts):
            cmd_status(a)
            late = [t.name for t in ts if (t / "timed_out").exists()]
            if late:
                print(f"timed out: {', '.join(late)} (stopped, then killed)")
            return
        if time.time() > deadline:
            cmd_status(a)
            raise SystemExit(2)
        time.sleep(15)


def collect(rt: Runtime, run: Path, ws: Path, out: Path, checks: Path, trace: Path | None, label: str) -> int | None:
    """Evidence for one workspace, gathered in a second container over a copy of /work."""
    if out.exists():
        safe_rmtree(out, run)
    out.mkdir(parents=True)
    work_copy = out.parent / f"{out.name}-work"
    if work_copy.exists():
        safe_rmtree(work_copy, run)
    safe_copy(ws, work_copy, keep_symlinks=True)
    open_for_container_user(rt, work_copy)
    open_for_container_user(rt, out)
    name = container_name(run, 0, f"ev-{label}")
    rt("rm", "-f", name)
    argv = evidence_argv(rt, name, work_copy, out, checks if checks.exists() else None, image_tag())
    r = run_group(argv, 300)
    result = None
    if r.returncode:
        (out / "checks.log").write_text(f"evidence container did not start: {r.stderr.strip()}")
    else:
        code, timed_out = wait_container(rt, name, EVIDENCE_TIMEOUT_S, out / "container.log")
        rt("rm", "-f", name, timeout=120)
        release_for_host(rt, work_copy, image_tag())
        release_for_host(rt, out, image_tag())
        if timed_out:
            (out / "checks.log").write_text(f"checks.sh timed out after {EVIDENCE_TIMEOUT_S} s (stopped, then killed)")
            result = 124
        elif checks.exists():
            so = (out / "checks.stdout").read_text(errors="replace") if (out / "checks.stdout").exists() else ""
            se = (out / "checks.stderr").read_text(errors="replace") if (out / "checks.stderr").exists() else ""
            (out / "checks.log").write_text(so + "\n--- stderr ---\n" + se)
            try:
                result = int((out / "checks.exit").read_text().strip())
            except (OSError, ValueError):
                result = 125
    safe_rmtree(work_copy, run)
    if trace and trace.is_file() and not trace.is_symlink() and trace.stat().st_size:
        p = run_group([sys.executable, "-I", str(EXTRACT), str(trace), "-o", str(out / "trace.md"),
                       "--json", str(out / "trace.json")], 600)
        if p.returncode:
            (out / "trace.md").write_text(f"could not parse trace: {p.stderr}")
    files = (out / "files.txt").read_text(errors="replace") if (out / "files.txt").exists() else ""
    (out / "summary.json").write_text(json.dumps({"files": len(files.splitlines()), "checks_exit": result}))
    return result


def cmd_evidence(a) -> None:
    run = Path(a.run).resolve()
    cfg = load(run)
    rt = find_runtime()
    checks = run / "checks.sh"
    if a.reference:
        ws = Path(a.reference if isinstance(a.reference, str) else cfg["reference_workspace"])
        rc = collect(rt, run, ws, run / "reference" / "evidence", checks, None, "ref")
        print(f"reference: checks exit {rc}  ->  {run}/reference/evidence")
        return
    n = a.iter or last_iter(run)
    for t in trial_dirs(run, n):
        rc = collect(rt, run, t / "workspace", t / "evidence", checks, t / "trace" / "session.jsonl", f"i{n:02d}{t.name}")
        tj = t / "evidence" / "trace.json"
        s = json.loads(tj.read_text()) if tj.exists() else {}
        print(f"i{n:02d}/{t.name}: {state(t)}  checks exit {rc}  tool calls {s.get('tool_calls', '?')}  "
              f"errors {s.get('tool_errors', '?')}  ->  {t}/evidence")


def ledger_add(run, row: dict) -> None:
    with open(Path(run) / "ledger.jsonl", "a") as f:
        f.write(json.dumps({"at": now(), **row}) + "\n")


def cmd_verdict(a) -> None:
    run = Path(a.run).resolve()
    t = iter_dir(run, a.iter) / f"t{a.trial}"
    if not t.is_dir():
        raise DistillError(f"no trial {t}")
    row = {"kind": "verdict", "iter": a.iter, "trial": a.trial, "verdict": a.verdict, "score": a.score,
           "first_divergence": a.divergence or "", "note": a.note or "", "fix": a.fix or ""}
    (t / "verdict.json").write_text(json.dumps(row, indent=2))
    ledger_add(run, row)
    print(f"recorded i{a.iter:02d}/t{a.trial}: {a.verdict} {a.score}")


def rows(run) -> list[dict]:
    p = Path(run) / "ledger.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else []


def cmd_ledger(a) -> None:
    print(f"{'iter':>4} {'trial':>5} {'verdict':8} {'score':>5}  first divergence / note")
    for r in rows(a.run):
        if r["kind"] == "verdict":
            print(f"{r['iter']:>4} {r['trial']:>5} {r['verdict']:8} {r['score']:>5}  {r['first_divergence'] or r['note']}"[:200])
        else:
            print(f"user decision on iter {r.get('iter')}: {r.get('decision')}  {r.get('note', '')}")


def imgs(d) -> list[Path]:
    d = Path(d)
    return sorted(p for p in [*d.glob("*.png"), *d.glob("*.jpg")] if p.is_file() and not p.is_symlink()) if d.exists() else []


def read_text(p: Path, limit: int, tail: bool = False) -> str:
    if not p.is_file() or p.is_symlink():
        return ""
    s = p.read_text(errors="replace")
    return s[-limit:] if tail else s[:limit]


def cmd_report(a) -> None:
    run = Path(a.run).resolve()
    cfg = load(run)
    n = a.iter or last_iter(run)
    e = html.escape
    ref_ev = run / "reference" / "evidence"

    def panel(title, ev, extra=""):
        pics = "".join(f'<figure><img src="{e(os.path.relpath(p, run))}"><figcaption>{e(p.name)}</figcaption></figure>'
                       for p in imgs(ev))
        checks = read_text(ev / "checks.log", 3000, tail=True) or "(no checks.log)"
        files = read_text(ev / "files.txt", 3000)
        return (f"<section><h3>{e(title)}</h3>{extra}<div class=pics>{pics or '<p>(no screenshots)</p>'}</div>"
                f"<details><summary>checks.log (student output, untrusted)</summary><pre>{e(checks)}</pre></details>"
                f"<details><summary>files</summary><pre>{e(files)}</pre></details></section>")

    trials = []
    for t in trial_dirs(run, n):
        v = json.loads((t / "verdict.json").read_text()) if (t / "verdict.json").exists() else {}
        extra = (f"<p><b>{e(v.get('verdict', 'not judged'))}</b> {e(str(v.get('score', '')))} "
                 f"{e(v.get('note', ''))}</p><p>workspace: <code>{e(str(t / 'workspace'))}</code></p>")
        trials.append(panel(f"iteration {n}, {t.name} ({state(t)})", t / "evidence", extra))
    led = "".join(f"<tr><td>{e(str(r.get('iter')))}</td><td>{e(str(r.get('trial', '')))}</td>"
                  f"<td>{e(str(r.get('verdict', r.get('decision'))))}</td><td>{e(str(r.get('score', '')))}</td>"
                  f"<td>{e(r.get('first_divergence', '') or r.get('note', ''))}</td></tr>" for r in rows(run))
    skill = (iter_dir(run, n) / "skill" / "SKILL.md").read_text()
    page = f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>skill-distill report</title><style>
:root{{--bg:#fff;--fg:#111;--muted:#666;--line:#ccc;--code:#f4f4f4}}
@media (prefers-color-scheme:dark){{:root:not([data-theme="light"]){{--bg:#111;--fg:#ddd;--muted:#999;--line:#444;--code:#222;color-scheme:dark}}}}
:root[data-theme="dark"]{{--bg:#111;--fg:#ddd;--muted:#999;--line:#444;--code:#222;color-scheme:dark}}
body{{font:14px/1.5 system-ui,sans-serif;max-width:1200px;margin:0 auto;padding:16px;background:var(--bg);color:var(--fg)}}
h1{{font-size:20px}} h2{{font-size:16px;border-bottom:1px solid var(--line);margin-top:28px}} h3{{font-size:14px}}
.pics{{display:flex;flex-wrap:wrap;gap:8px}} figure{{margin:0;width:280px;max-width:100%}} img{{width:100%;border:1px solid var(--line)}}
figcaption{{font-size:12px;color:var(--muted)}} pre,code{{background:var(--code)}} pre{{padding:8px;overflow:auto;max-height:360px;white-space:pre-wrap}}
table{{border-collapse:collapse;width:100%}} td,th{{border:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}}
.tbl{{overflow-x:auto}} .cols{{display:grid;grid-template-columns:1fr;gap:12px}} @media(min-width:900px){{.cols{{grid-template-columns:1fr 1fr}}}}
</style>
<h1>skill-distill: {e(cfg['name'])}</h1>
<p>student: <code>{e(cfg['adapter'])} / {e(cfg['model'])}</code>, iteration {n}, generated {now()}</p>
<p><b>Your call:</b> is the student's session as good as the reference? Record it with
<code>distill.py accept {e(str(run))} --iter {n} --decision pass|fail --note "..."</code></p>
<h2>Task</h2><pre>{e((run / 'prompt.md').read_text())}</pre>
<div class=cols>{panel('reference', ref_ev)}<div>{''.join(trials)}</div></div>
<h2>Ledger</h2><div class=tbl><table><tr><th>iter</th><th>trial</th><th>verdict</th><th>score</th><th>note</th></tr>{led}</table></div>
<h2>Skill used in iteration {n}</h2><pre>{e(skill)}</pre>
"""
    out = run / "report.html"
    out.write_text(page)
    print(out)


def cmd_accept(a) -> None:
    run = Path(a.run).resolve()
    ledger_add(run, {"kind": "decision", "iter": a.iter, "decision": a.decision, "note": a.note or ""})
    if a.decision == "pass":
        name = validate_name(load(run)["name"])
        dest = run / "final" / name
        if dest.exists() or dest.is_symlink():
            safe_rmtree(dest, run)
        shutil.copytree(iter_dir(run, a.iter) / "skill", dest)
        print(f"accepted; skill copied to {dest}. Publishing or installing it is the user's decision.")
    else:
        print("recorded fail; revise skill/ and start the next iteration")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("image", help="build the trial image from the Containerfile")
    p = sub.add_parser("init")
    p.add_argument("run")
    p.add_argument("--prompt", required=True)
    p.add_argument("--student", required=True, help="adapter:model, e.g. omp:local/deepseek-v4.1-flash")
    p.add_argument("--base", required=True, help="'empty' or /path/to/git/repo[@ref] (the state the reference started from)")
    p.add_argument("--reference", help="reference session log")
    p.add_argument("--reference-workspace", help="where the reference's result lives (for evidence)")
    p.add_argument("--name", help=f"student skill name, {NAME_RE.pattern}")
    p.add_argument("--student-args", help="extra harness flags, split with shlex and passed as separate words")
    p.add_argument("--env", action="append", help="KEY the trial needs; the value is given at trial time")
    p.add_argument("--endpoint", help="model endpoint HOST[:PORT], the one host the proxy passes")
    p.add_argument("--setup", help="shell command run in each fresh workspace on the host, before the student starts")
    p.add_argument("--timeout-min", type=float, default=DEFAULT_TIMEOUT_MIN)
    p.add_argument("--trials", type=int, default=DEFAULT_TRIALS, help=f"trials per iteration, 1 to {MAX_PARALLEL}")
    p.add_argument("--max-iters", type=int, default=DEFAULT_ITERATIONS)
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("trial")
    p.add_argument("run")
    p.add_argument("--iter", type=int)
    p.add_argument("-k", type=int, help=f"trials in this iteration, 1 to {MAX_PARALLEL}")
    p.add_argument("--env", action="append", help="KEY=VALUE, or KEY to take the value from the host environment")
    p.add_argument("--endpoint", help="override the model endpoint HOST[:PORT] of run.json")
    p = sub.add_parser("_supervise")
    p.add_argument("run")
    p.add_argument("--iter", type=int, required=True)
    p.add_argument("--endpoint", required=True)
    p = sub.add_parser("proxy")
    p.add_argument("--bind", default="127.0.0.1")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--allow", action="append", required=True)
    p.add_argument("--log", required=True)
    for c in ("status", "evidence", "report"):
        p = sub.add_parser(c)
        p.add_argument("run")
        p.add_argument("--iter", type=int)
        if c == "evidence":
            p.add_argument("--reference", nargs="?", const=True, default=False,
                           help="collect evidence for the reference workspace instead")
    p = sub.add_parser("wait")
    p.add_argument("run")
    p.add_argument("--iter", type=int)
    p.add_argument("--timeout", type=int, default=540)
    p = sub.add_parser("verdict")
    p.add_argument("run")
    p.add_argument("--iter", type=int, required=True)
    p.add_argument("--trial", type=int, required=True)
    p.add_argument("--verdict", required=True, choices=["match", "close", "miss", "broken"])
    p.add_argument("--score", type=float, required=True, help="0-10 against the reference")
    p.add_argument("--divergence")
    p.add_argument("--note")
    p.add_argument("--fix")
    p = sub.add_parser("ledger")
    p.add_argument("run")
    p = sub.add_parser("accept")
    p.add_argument("run")
    p.add_argument("--iter", type=int, required=True)
    p.add_argument("--decision", required=True, choices=["pass", "fail"])
    p.add_argument("--note")
    return ap


COMMANDS = {"image": cmd_image, "init": cmd_init, "trial": cmd_trial, "_supervise": cmd_supervise,
            "proxy": cmd_proxy, "status": cmd_status, "wait": cmd_wait, "evidence": cmd_evidence,
            "verdict": cmd_verdict, "ledger": cmd_ledger, "report": cmd_report, "accept": cmd_accept}


def main(argv=None) -> None:
    a = build_parser().parse_args(argv)
    COMMANDS[a.cmd](a)


if __name__ == "__main__":
    main()
