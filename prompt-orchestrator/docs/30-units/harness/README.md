---
id: units.harness
type: section
status: draft
owner: Do Dang Khoa
summary: "Optional layer with tiered agents, plan profiles, power modes, frontier and verify gates, and the governance gates."
kind: module
sources: [harness/**, install/spec.json, tools/installer/**]
verified: {commit: 804713c, date: 2026-11-10}
---

# harness

## Purpose
Make the orchestrator model-aware and plan-aware without changing the core. The harness picks who
does a task (lead or a named agent), on which model (tier through the plan profile), how widely to
fan out (power mode from live plan usage), and when work is accepted (verify gate). It installs as
an optional layer; a core-only install behaves as before.

## Responsibilities
- `harness/HARNESS.md`: overlay loaded after `AGENTS.md`; supersedes core sections E, F and M (decision 0002). Section 4 also requires cloud and remote workers to write their report to a file on their branch, puts third-party skills from opt-in packs (procable and others) below communication-tone, checks available memory against a host limit before a local spawn, and runs `issue-checker` in the same tick as `reviewer`, posting and closing only under the user's standing grant. Section 5 makes a graded, submitted or sent document done only after its genre skill, `concision-and-logic` and a `human` audit with `draft_scan.py` (and `check_refs.py` when it has references), makes the `ui-ux-philosophy` visual check part of done for every UI change and the `diagram-check-loop` workflow part of done for every figure change, and lets a release ship only with no known gaps (for LLM evals: no failure that repeats across runs, every expectation in at least 2 of 3 runs, every trigger result right).
- `harness/agents/*.md`: 20 canonical agents. Agents declare one tier (`frontier`, `lead`, `worker`, `light`), one effort (`medium`, `high`, `xhigh`; never `low`) and read or write access. <!-- prose-allow -->
- `harness/profiles/*.toml`: `claude-max`, `claude-pro`, `codex-plus`, `api`, `free` map tiers to models and hold mode thresholds and fan-out caps (decision 0003).
- `harness/scripts/`: standard-library Python 3.11+ runtime.
  - `statusline.py` caches Claude `rate_limits` and shows model, mode, 5-hour %, weekly % and context %.
  - `mode_hook.py` prints the mode tag at session start and when the mode changes, records a Fable command, and handles `harness profile: <name>`. A Fable phrase counts only in the user's own words: `harness_lib.own_words` drops fenced and inline code, quoted text, block quotes and tagged blocks pasted from tools or other sessions before matching.
  - `fable_gate.py` denies frontier spawns without the user's command in the session, and Fable on profiles without included Fable unless the user said "Fable with credits".
  - `verify_gate.py` runs the repo's `verify` command on Stop and SubagentStop, blocks on failure, gives up after 3 blocks.
  - `ci_install.py` backs `harnessctl.py ci-install`: vendors the `ci-enforcement` checker into `.harness/ci/` with an `own` or `external` registry gating only the rules named in `--rules` and writes the GitHub or GitLab job, or local git hooks on other hosts. Run only on the user's command; nothing is committed.
  - `codex_bridge.py` reads Codex plan usage and models from `codex app-server` (`account/rateLimits/read`, `model/list`).
  - `harnessctl.py` backs `/autosetup`: set the profile, cache usage-tool data, discover Codex models, re-render agents. `ci-install --rules` installs the rule job with only the rules the user picks.
  - `render.py` renders agents per tool; `install_harness.py` installs, records a manifest and uninstalls.
  - `gate.py` (PreToolUse) and `audit_gate.py` (Stop, SubagentStop) are the governance gates. `risk.py`, `rotation.py`, `intent.py` and `ledger.py` hold the logic (see Governance gates).
- `harness/skills/governance.md`: the rules behind the governance hooks, loaded on demand so the overlay stays within 160 lines.
- `harness/skills/autosetup.md`: the `/autosetup` skill. Plans change and no local file names the plan, so hooks never detect it.
- `harness/workflows/`: `pr-sweep` and `refactor-fanout`, started only when the user asks.
- `harness/dist/`: generated per tool and profile by `tools/generate_integrations.py`. The installers no longer read it; they run `install_harness.py`, which renders agents for the chosen profile.

## Modes

| Mode | Condition | Effect |
|---|---|---|
| Critical | 5-hour or weekly use at 90% or more | no new spawns unless the user asks |
| Conserve | weekly pace above +10 points, or 5-hour use at 75% or more | batch chores, fan-out cap 2 |
| Surplus | weekly pace at or below -15 points | fan-out up to the profile cap |
| Normal | otherwise, or quota data stale for 15 minutes | standard delegation |

Pace is percent used minus percent of the window elapsed. Mode never changes effort and never
triggers the frontier tier.

## Governance gates

The gates run in Claude Code only, for sessions that started after the install. Hooks fail open and stay
silent when nothing applies. The policy is that the agent gets the rights. Commits, pushes, merges,
deploys, releases, host access, installs, service restarts, messages and session starts run in the three
permission mode, for sessions and subagents.

| Stopped | Attended, permissions on | Bypass mode | AFK |
|---|---|---|---|
| Catastrophic list (`catastrophe.py`) | ask | deny | deny and park |
| Harness state, config and hook settings | ask | deny | deny and park |

The catastrophic list holds recursive delete of a filesystem root, home, system folder or whole repository
(also over `ssh` and `sudo`), writes to a block device, destroying a volume, pool, VM or container,
dropping or truncating a database, and force push or deletion of a default branch.

| Feature | What the hooks do | Config |
|---|---|---|
| Decision table | row for outward or hard-to-undo actions and for `decide`; pushed into the chat at Stop | none |
| Rotation | warn at 55 and 60 percent, rotate at 65, upper mode 65, 70, 75, ceiling 75 in code; no call is denied | `[rotation]` |
| Intent | outside bypass mode, role sessions record a reading before file changes; in bypass mode drift is noted | `[intent]` |
| Focus | remind the model of the open work; push once at Stop after a status answer | `[focus]`, user config only |
| AFK | park stopped calls and drift, replay after AFK | `[afk]` |
| Project off | `[projects."<git root>"] gates = "off"` in the user config, or `harness bypass: off`, drops intent and the log; the stops and rotation stay | `[bypass] off_keeps_rotation` |

Turn the gates off with `[risk] mode = "off"`, `[rotation] enabled = false`, `[intent] mode = "off"` or
`PO_HARNESS_GATES=off`. Repo config may only tighten a gate.

Limits:

- The lists guard against accidents, and a script can get past the lists.
- Bash paths behind unknown variables are not judged.
- The hooks see the window size on tool calls and at Stop. CLI 2.1.317 sends no size, so the gates then
  take the status line cache, else `budget_tokens`, else 200000 tokens for Haiku and 1000000 for other
  models. On that CLI, a 200k window on another model blocks late.
- Text that reaches another session through a file, such as `claude -p` reading a prompt from disk, can
  still carry a user-only phrase.

## Successor start

The model calls the start tool with `user_asked` and its own brief. The gate takes a snapshot, adds the
takeover line and the next name, and approves the call. The gate treats a start as a successor start when the
prompt holds the takeover line of the session, when the title is the next number of the session title,
or when a due rotation starts a title that names an orchestrator, lead or successor.

The desktop app refuses `user_asked` on a turn that a message or an automated event started. On such a
turn the session runs the successor task of the project, saved earlier on a user turn. The successor that
came from a task run and that no user has opened cannot create or run tasks.

No call is denied at the rotation point, and the old chat keeps its rights after the handover.

Lineages made by `rotate snapshot` alone carry no role, so the contract and drift checks do not apply
to the session or to the successors of the session.

## Focus keeper

The gate records the latest plan or task list (`TodoWrite`, `TaskCreate`, `TaskUpdate`, the desktop
`update_plan`) and started sessions, beside the confirmed contract. With open work, a prompt gets a
block under 600 characters naming the task, the step in progress, the remaining steps and what is
outstanding. After a status question, with a step in progress, nothing in the background and no
question in the reply, Stop blocks once and names the step.

The record ends on "stop", "cancel" or an explicit switch such as "new task" in the user's words, and
on a `new_task` plan scope. Other new requests replace the record when the model updates the plan.

## Per-tool support

| Tool | Agents | Overlay | Mode tag | Frontier gate | Verify gate | Quota source |
|---|---|---|---|---|---|---|
| Claude Code | yes, per profile | `CLAUDE.md` import | hook | hook | hook | status line, desktop usage tool via `/autosetup` |
| Codex | yes, per profile | `AGENTS.md` block | hook | prompt only | hook | `codex app-server` |
| OpenCode | yes, Claude model ids | `AGENTS.md` block | none | prompt only | none | none |
| Cursor | yes, inherit; skipped when Claude agents exist (Cursor also loads `~/.claude/agents`) | rule file | none | prompt only | none | none |
| GitHub Copilot | yes, inherit; CLI loading of user agents has a reported bug (github/copilot-cli#452) | none documented | none | none | none | none |
| Gemini CLI | yes, inherit; needs `experimental.enableAgents` | `GEMINI.md` block | none | prompt only | none | none |
| Antigravity | yes, inherit | none | none | none | none | none |
| Kiro | yes, inherit | steering file | none | prompt only | none | none |
| OpenClaw | no subagent mechanism | none | none | none | none | none |
| Windsurf | held until its product status is confirmed | none | none | none | none | none |

## Code
`harness/`, `install/spec.json` (harness options), `tools/installer/` (the installers call `harness/scripts/install_harness.py`)
