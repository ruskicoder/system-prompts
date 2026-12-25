"""The rule tables behind the blast radius function: verbs, subcommands, patterns and tool names."""
from __future__ import annotations

import re


def words(text: str) -> frozenset:
    return frozenset(text.split())


CONTROL_PATHS = ("**/.harness.toml", "**/.claude/settings*.json", "**/.claude/hooks/**")
CLAUDE_CONTROL = ("settings*.json", "hooks/**", "agents/**", "skills/**", "commands/**", "plugins/**",
                  "workflows/**", "CLAUDE.md", "AGENTS.md", "HARNESS.md")
OWN_CTL = ("rotate", "intent", "decide", "park", "parked", "risk", "show", "profiles")
NO_UNDO = "none from this machine"
BACKUP_MAX = 10 * 1024 * 1024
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
FETCHED_SCRIPT_RE = re.compile(r"\b(?:eval|(?:ba|z)?sh\s+-[a-z]*c)\s+[\"']?\$\(\s*(?:curl|wget)\b")
GIT_READ = words("status log diff show rev-parse ls-files ls-remote describe blame grep cat-file merge-base "
                 "rev-list shortlog name-rev for-each-ref show-ref check-ignore diff-tree whatchanged "
                 "count-objects var version help")
FORGE_READ = words("view list status diff checks watch checkout download")
FORGE_DEPLOY = words("workflow run secret variable pipeline ci")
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
DOCKER_READ = words("ps images logs inspect version info stats top port history search")
ASSIGNMENT_RE = re.compile(r"([A-Za-z_]\w*)=(.*)", re.S)
VARIABLE_RE = re.compile(r"\$(?:\{(\w+)\}|(\w+))")
MKTEMP_RE = re.compile(r"(?:\A|[\s;&|(])([A-Za-z_]\w*)=[\"']?\$\(\s*mktemp\b")
DECLARING = words("export local declare readonly")
