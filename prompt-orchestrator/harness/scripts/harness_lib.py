"""Shared runtime for the prompt-orchestrator harness hooks (standard library only, Python 3.11+).

Holds config and profile loading, the quota cache, pace and mode computation, and per-session
state. Every hook imports this module from the same directory, so the installed layout is
`<harness home>/scripts/*.py` next to `<harness home>/profiles/*.toml` and `critical.toml`.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

if sys.version_info < (3, 11):  # tomllib arrived in 3.11
    raise SystemExit("prompt-orchestrator harness needs Python 3.11 or later")
import tomllib

HARNESS_HOME = Path(__file__).resolve().parent.parent
MARKER = "prompt-orchestrator-harness"
WINDOWS = {"five_hour": 5 * 3600, "seven_day": 7 * 24 * 3600}
MODES = ("Surplus", "Normal", "Conserve", "Lean", "Dormant")
FALLBACK_PROFILE = {"claude": "claude-pro", "codex": "codex-plus"}
CRITICAL_AGENTS = ("critical-architect", "critical-reviewer")
DEFAULT_FABLE_PHRASES = ("spin up fable", "use fable", "run fable", "fable with credits",
                         "critical-architect", "critical-reviewer")
NEGATION_RE = re.compile(r"\b(?:don't|do not|dont|never|no|without|not)\b(?:\W+\w+){0,2}\W*$")
PROFILE_OVERRIDE_RE = re.compile(r"harness profile:\s*([a-z0-9][a-z0-9-]*)", re.I)
DEFAULT_MODES = {"surplus_pace": -15, "conserve": 80, "lean": 90, "dormant": 95,
                 "fable_warn": 80, "stale_minutes": 15}
DEFAULT_FANOUT = {"surplus": 6, "normal": 4, "conserve": 2, "lean": 2, "dormant": 0}
# Governance tables. The user config overrides these defaults. A repo `.harness.toml` may only tighten them.
GOVERNANCE = {
    "rotation": {"enabled": True, "warn_pcts": [55, 60], "block_pct": 65, "budget_tokens": 0, "dir": "",
                 "orchestrator_model": "profile"},  # "profile" takes the plan profile's key, "" means no choice
    "risk": {"mode": "enforce", "unknown_bash_tier": 2, "rules": []},
    "intent": {"mode": "enforce", "max_scope_entries": 8, "affirmatives": []},
    "afk": {"max_hours": 12, "clarify_tier": "lead", "clarify_frontier": False, "clarify_max_runs": 3},
    "focus": {"enabled": True},
    "ask": {"enabled": True},
    "bypass": {"off_keeps_rotation": True},
    # A finished session is stopped after idle_minutes, and an idle one after idle_hours. system_gb is the RAM
    # left for the desktop and the user's programs.
    "resources": {"enabled": True, "idle_minutes": 10, "idle_hours": 2, "system_gb": 4},
}
GATE_CHOICES = ("off", "on")

def _lower(value, base):
    return value if 0 < value < base else base


def _earlier(value, base):
    """Warning marks: a repo list counts when it warns no later than the user's."""
    ok = value and base and all(isinstance(v, (int, float)) for v in value) \
        and max(value) <= max(base) and min(value) <= min(base)
    return value if ok else base


def _only(strict):
    return lambda value, base: strict if value == strict else base


def _raise_only_rules(value, base):
    return base + [{**rule, "raise_only": True} for rule in value if isinstance(rule, dict)]


# The keys a repo may touch, each with the merge that keeps the stricter side. The rest are user-only.
TIGHTEN = {
    "rotation": {"warn_pcts": _earlier, "block_pct": _lower},
    "risk": {"mode": _only("enforce"), "unknown_bash_tier": max, "rules": _raise_only_rules},
    "intent": {"mode": _only("enforce"), "max_scope_entries": _lower},
    "afk": {"max_hours": _lower, "clarify_max_runs": lambda v, b: max(0, min(v, b))},
    "focus": {},
    "ask": {},
    "bypass": {},
    "resources": {},
}
KILL_SWITCH = "PO_HARNESS_GATES"


# ---------------------------------------------------------------- paths

def _base(env_var: str, win_var: str, fallback: str) -> Path:
    root = os.environ.get("PO_HARNESS_HOME")
    if root:
        return Path(root) / {"XDG_CONFIG_HOME": "config", "XDG_CACHE_HOME": "cache",
                             "XDG_STATE_HOME": "state"}[env_var]
    if os.name == "nt":
        return Path(os.environ.get(win_var) or Path.home() / "AppData" / "Local") / "prompt-orchestrator" / (
            "" if win_var == "APPDATA" else env_var.split("_")[1].lower())
    return Path(os.environ.get(env_var) or Path.home() / fallback) / "prompt-orchestrator"


def data_home() -> Path:
    """Where the installed harness lives: the folder the hooks run from."""
    root = os.environ.get("PO_HARNESS_HOME")
    if root:
        return Path(root) / "data" / "harness"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "prompt-orchestrator" / "harness"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "prompt-orchestrator" / "harness"


def config_dir() -> Path:
    return _base("XDG_CONFIG_HOME", "APPDATA", ".config")


def cache_dir() -> Path:
    return _base("XDG_CACHE_HOME", "LOCALAPPDATA", ".cache")


def state_dir() -> Path:
    return _base("XDG_STATE_HOME", "LOCALAPPDATA", ".local/state")


def user_config_path() -> Path:
    return config_dir() / "harness.toml"


# ---------------------------------------------------------------- small IO helpers

def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}.tmp")  # unique per process: hooks run in parallel
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def read_toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def read_stdin_json() -> dict:
    try:
        data = json.loads(sys.stdin.read() or "{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{toml_key(k)} = {toml_value(v)}" for k, v in value.items()) + "}"
    return json.dumps(str(value))


def toml_key(key) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", str(key)) else json.dumps(str(key))


def dump_toml(data: dict, prefix: str = "") -> str:
    """Write the TOML the harness config uses: scalars, then tables, nested as deep as they go."""
    lines = [f"{toml_key(k)} = {toml_value(v)}" for k, v in data.items() if not isinstance(v, dict)]
    for key, table in data.items():
        if isinstance(table, dict):
            name = prefix + toml_key(key)
            if not table or any(not isinstance(v, dict) for v in table.values()):
                lines += ["", f"[{name}]"]
            body = dump_toml(table, name + ".").rstrip("\n")
            if body:
                lines.append(body)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- config and profiles

def user_config() -> dict:
    return read_toml(user_config_path())


def write_user_config(data: dict) -> Path:
    path = user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# prompt-orchestrator harness user config (written by /autosetup or the installer)\n"
                    + dump_toml(data), encoding="utf-8")
    return path


def find_repo_config(cwd: str | os.PathLike | None) -> tuple[dict, Path | None]:
    """Nearest `.harness.toml` from cwd upward."""
    here = Path(cwd or os.getcwd()).resolve()
    for folder in (here, *here.parents):
        candidate = folder / ".harness.toml"
        if candidate.is_file():
            return read_toml(candidate), folder
    return {}, None


def profiles_dir() -> Path:
    return HARNESS_HOME / "profiles"


def load_profile(name: str) -> dict:
    data = read_toml(profiles_dir() / f"{name}.toml")
    if not data:
        return {}
    data.setdefault("name", name)
    data["modes"] = {**DEFAULT_MODES, **data.get("modes", {})}
    data["fanout"] = {**DEFAULT_FANOUT, **data.get("fanout", {})}
    data.setdefault("fable", {"included": False})
    data.setdefault("tiers", {})
    return data


def resolve_profile(provider: str, cwd=None, session: dict | None = None) -> tuple[dict, str]:
    """Return (profile, source). Order: session override, repo, user config, fallback."""
    session = session or {}
    candidates = [(session.get("profile_override"), "session")]
    repo, _ = find_repo_config(cwd)
    candidates.append((repo.get("profile"), "repo"))
    candidates.append((user_config().get("profiles", {}).get(provider), "user"))
    for name, source in candidates:
        if name:
            profile = load_profile(name)
            if profile:
                return profile, source
    return load_profile(FALLBACK_PROFILE.get(provider, "claude-pro")), "fallback"


def critical_list(cwd=None) -> dict:
    base = read_toml(HARNESS_HOME / "critical.toml")
    repo, _ = find_repo_config(cwd)
    extra = repo.get("critical", {})
    return {"paths": list(base.get("paths", [])) + list(extra.get("paths", [])),
            "keywords": list(base.get("keywords", [])) + list(extra.get("keywords", []))}


# ---------------------------------------------------------------- quota cache and modes

def quota_path(provider: str) -> Path:
    return cache_dir() / f"quota-{provider}.json"


def write_quota(provider: str, windows: dict, source: str, plan: str | None = None,
                fable: dict | None = None, now: float | None = None) -> dict:
    data = {"ts": now or time.time(), "source": source, **windows}
    if plan:
        data["plan"] = plan
    if fable:
        data["fable"] = fable
    previous = read_json(quota_path(provider), {}) or {}
    # The status line never sees the Fable window; keep the last one /autosetup recorded.
    if not fable and previous.get("fable"):
        data["fable"] = previous["fable"]
    if not plan and previous.get("plan"):
        data["plan"] = previous["plan"]
    write_json(quota_path(provider), data)
    return data


def read_quota(provider: str) -> dict:
    return read_json(quota_path(provider), {}) or {}


def is_stale(quota: dict, stale_minutes: float, now: float | None = None) -> bool:
    now = now or time.time()
    return not quota or now - float(quota.get("ts", 0)) > stale_minutes * 60


def pace(window: dict | None, seconds: int, now: float | None = None) -> float | None:
    """Percent used minus percent of the window elapsed, in points."""
    if not window or window.get("used") is None or not window.get("resets_at"):
        return None
    now = now or time.time()
    remaining = float(window["resets_at"]) - now
    elapsed = min(max(1 - remaining / seconds, 0.0), 1.0)
    return float(window["used"]) - 100 * elapsed


def compute_mode(quota: dict, modes: dict, now: float | None = None) -> dict:
    """Mode plus the numbers behind it. Missing or stale data gives Normal, flagged stale."""
    now = now or time.time()
    result = {"mode": "Normal", "stale": is_stale(quota, modes["stale_minutes"], now),
              "five_hour": None, "weekly": None, "weekly_pace": None}
    if result["stale"]:
        return result
    five, week = quota.get("five_hour") or {}, quota.get("seven_day") or {}
    result["five_hour"] = five.get("used")
    result["weekly"] = week.get("used")
    result["weekly_pace"] = pace(week, WINDOWS["seven_day"], now)
    # Both windows use the same marks (profile `[modes]`). Pace ahead of the week throttles nothing.
    used = max(result["five_hour"] or 0, result["weekly"] or 0)
    if used >= modes["dormant"]:
        result["mode"] = "Dormant"
    elif used >= modes["lean"]:
        result["mode"] = "Lean"
    elif used >= modes["conserve"]:
        result["mode"] = "Conserve"
    elif result["weekly_pace"] is not None and result["weekly_pace"] <= modes["surplus_pace"]:
        result["mode"] = "Surplus"
    return result


# ---------------------------------------------------------------- Fable (frontier) tracking

def fable_runs_path() -> Path:
    return state_dir() / "fable_runs.json"


def record_fable_run(now: float | None = None) -> None:
    runs = read_json(fable_runs_path(), []) or []
    runs.append(now or time.time())
    write_json(fable_runs_path(), runs[-500:])


def fable_runs_since(start: float) -> int:
    return sum(1 for t in (read_json(fable_runs_path(), []) or []) if t >= start)


def fable_status(quota: dict, now: float | None = None) -> str:
    """The Fable window when /autosetup recorded one, else weekly % plus local frontier runs."""
    now = now or time.time()
    fable = quota.get("fable") or {}
    if fable.get("used") is not None:
        return f"fable window {fable['used']:.0f}%"
    week = quota.get("seven_day") or {}
    start = float(week["resets_at"]) - WINDOWS["seven_day"] if week.get("resets_at") else now - WINDOWS["seven_day"]
    return f"fable window unknown, {fable_runs_since(start)} frontier run(s) this week"


QUOTED_RE = re.compile(
    r"```.*?```|~~~.*?~~~"                 # fenced code blocks
    r"|`[^`\n]*`"                          # inline code
    r"|<([a-zA-Z][\w-]*)[^>]*>.*?</\1>"     # tagged blocks pasted from tools or sessions
    r"|\"[^\"\n]*\"|\u201c[^\u201d]*\u201d|\u2018[^\u2019]*\u2019"  # quoted text
    r"|^[ \t]*>.*?$",                      # block quotes
    re.S | re.M)


def own_words(text: str) -> str:
    """The prompt without quoted, fenced, tagged or block-quoted text, so a Fable phrase
    inside pasted instructions or a quotation never counts as the user's command."""
    return QUOTED_RE.sub(" ", text or "")


# "spin up a single Fable subagent", "use one Fable reviewer", "spawn an agent on Fable".
FABLE_RE = re.compile(r"\b(?:spin\s+up|spawn|run|use|start|launch|call|dispatch|fire\s+up|bring\s+(?:in|up))\s+"
                      r"(?:(?:a|an|one|single|the|another|new|fresh)\s+){0,3}"
                      r"(?:(?:sub-?agent|agent|planner|reviewer)\s+(?:on|with|using)\s+)?fable\b")


def asks(text: str, start: int, end: int) -> bool:
    """Whether the sentence around a match is a question."""
    tail = re.search(r"[.!?\n]", text[end:])
    return bool(tail) and tail.group(0) == "?"


def is_fable_command(text: str, phrases=DEFAULT_FABLE_PHRASES) -> bool:
    low = own_words(text).lower()
    found = [m.span() for m in FABLE_RE.finditer(low)]
    for phrase in phrases:
        position = low.find(phrase)
        while position != -1:
            found.append((position, position + len(phrase)))
            position = low.find(phrase, position + 1)
    return any(not NEGATION_RE.search(low[max(0, start - 40):start]) and not asks(low, start, end)
               for start, end in found)


# ---------------------------------------------------------------- session state

def session_path(session_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id or "unknown")
    return state_dir() / "sessions" / f"{safe}.json"


def load_session(session_id: str) -> dict:
    return read_json(session_path(session_id), {}) or {}


def save_session(session_id: str, data: dict) -> None:
    write_json(session_path(session_id), data)
    _prune_sessions()


def update_session(session_id: str, changes: dict) -> None:
    """Save single keys. The app runs hooks at the same time, so saving a whole copy read earlier would undo
    what another hook noted in the meantime."""
    if changes:
        with lock(session_id):
            save_session(session_id, {**load_session(session_id), **changes})


def _prune_sessions(max_age_days: int = 7) -> None:
    folder = state_dir() / "sessions"
    cutoff = time.time() - max_age_days * 86400
    try:
        for path in folder.glob("*.json"):
            if path.stat().st_mtime < cutoff:
                path.unlink()
    except OSError:
        pass


# ---------------------------------------------------------------- tag

def fmt_pct(value) -> str:
    return "?" if value is None else f"{value:.0f}%"


def mode_tag(profile: dict, source: str, mode: dict, quota: dict) -> str:
    parts = [f"harness: {profile.get('name', '?')}" + ("" if source in ("user", "repo") else f" ({source})"),
             mode["mode"]]
    if mode["stale"]:
        parts.append("quota data stale or missing")
    else:
        pace_txt = "" if mode["weekly_pace"] is None else f" (pace {mode['weekly_pace']:+.0f})"
        parts += [f"5h {fmt_pct(mode['five_hour'])}", f"wk {fmt_pct(mode['weekly'])}{pace_txt}"]
    parts.append(f"fanout max {profile['fanout'].get(mode['mode'].lower(), 4)}")
    parts.append("frontier: user command only")
    tag = "[" + " | ".join(parts) + "]"
    if source == "fallback":
        tag += "\n[harness: no plan profile set. Ask the user to run /autosetup or say 'harness profile: <name>'.]"
    return tag


def hook_safe(main) -> None:
    """Run a hook entry point; any internal error exits 0 so a broken harness never blocks work."""
    try:
        code = main()
    except SystemExit as exc:
        raise exc
    except Exception as exc:  # noqa: BLE001
        print(f"{MARKER}: {type(exc).__name__}: {exc}", file=sys.stderr)
        code = 0
    sys.exit(code or 0)


# ---------------------------------------------------------------- governance config

def python_exe() -> str:
    exe = Path(sys.executable or ("py" if os.name == "nt" else "python3")).as_posix()
    return shlex.quote(exe)


def ctl_path() -> Path:
    return HARNESS_HOME / "scripts" / "harnessctl.py"


def ctl() -> str:
    """The command line that runs this harness's own tool."""
    return f"{python_exe()} {shlex.quote(ctl_path().as_posix())}"


def gates_off() -> bool:
    return os.environ.get(KILL_SWITCH, "").strip().lower() in ("off", "0", "false")


def _same_kind(value, default) -> bool:
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(default, bool) and isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float))
    return isinstance(value, type(default))


def table(name: str, cwd=None) -> dict:
    """One governance table. A value of the wrong type keeps the default."""
    merged = dict(GOVERNANCE[name])
    mine = user_config().get(name)
    for key, value in (mine if isinstance(mine, dict) else {}).items():
        if key in merged and _same_kind(value, merged[key]):
            merged[key] = value
    repo = find_repo_config(cwd)[0].get(name)
    for key, value in (repo if isinstance(repo, dict) else {}).items():
        if key in TIGHTEN[name] and _same_kind(value, merged[key]):
            merged[key] = TIGHTEN[name][key](value, merged[key])
    return merged


# ---------------------------------------------------------------- locks, git roots, globs

def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", text or "unknown")[:100]


@contextlib.contextmanager
def lock(name: str, timeout: float = 3.0, stale: float = 15.0):
    """Serialise parallel hooks. After `timeout` the caller goes on unlocked (hooks fail open)."""
    path = state_dir() / "locks" / f"{safe_name(name)}.lock"
    handle = None
    deadline = time.time() + timeout
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        while handle is None and time.time() < deadline:
            try:
                handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                with contextlib.suppress(OSError):
                    if time.time() - path.stat().st_mtime > stale:
                        path.unlink()
                time.sleep(0.02)
    except OSError:
        pass
    try:
        yield
    finally:
        if handle is not None:
            os.close(handle)
            with contextlib.suppress(OSError):
                path.unlink()


def git_root(path) -> Path | None:
    """Nearest folder upward that holds `.git` (a folder, or a file in a linked worktree)."""
    here = Path(path)
    for folder in (here, *here.parents):
        if os.path.exists(folder / ".git"):  # False, not an error, for a folder this user may not read
            return folder
    return None


def common_dir(root: Path) -> Path:
    """The repository a worktree belongs to, so its worktrees compare equal."""
    dot = root / ".git"
    if os.path.isfile(dot):
        try:
            gitdir = dot.read_text(encoding="utf-8").split("gitdir:", 1)[1].strip()
        except (OSError, IndexError):
            return dot
        return Path(os.path.realpath(root / gitdir)).parent.parent
    return Path(os.path.realpath(dot))


def project_gates(folder) -> str | None:
    """`[projects."<git root>"] gates` from the user config. A repo file cannot set this."""
    projects = user_config().get("projects")
    if not isinstance(projects, dict) or not folder:
        return None
    here = Path(os.path.realpath(folder))
    root = git_root(here) or here
    names = {os.path.realpath(root), os.path.realpath(common_dir(root).parent)}  # a worktree follows its repository
    for key, value in projects.items():
        chosen = value.get("gates") if isinstance(value, dict) else None
        if chosen in GATE_CHOICES and os.path.realpath(os.path.expanduser(key)) in names:
            return chosen
    return None


def glob_regex(pattern: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        else:
            out.append({"*": "[^/]*", "?": "[^/]"}.get(pattern[i]) or re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z")


def matches_any(path: str, patterns) -> bool:
    return any(glob_regex(pattern).match(path) for pattern in patterns)


# ---------------------------------------------------------------- grace for sessions older than the gates

def gates_installed_at() -> float | None:
    value = (read_json(state_dir() / "install-manifest.json", {}) or {}).get("gates_installed_at")
    return float(value) if isinstance(value, (int, float)) else None


def transcript_started(path) -> float | None:
    """First timestamp in a transcript, read from a bounded head."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(262144).decode("utf-8", "replace")
    except (OSError, TypeError):
        return None
    match = re.search(r'"timestamp"\s*:\s*"([^"]+)"', head)
    if not match:
        return None
    try:
        return dt.datetime.fromisoformat(match.group(1).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def grace(session: dict, transcript) -> bool:
    """True when the new gates stay off: the session is older than the install, or its age is unknown."""
    if "grace" in session:
        return bool(session["grace"])
    installed = gates_installed_at()
    if installed is None:
        return True
    started = transcript_started(transcript)
    if started is None:
        return True  # not cached: the next event reads a written transcript
    session["grace"] = started < installed
    return session["grace"]
