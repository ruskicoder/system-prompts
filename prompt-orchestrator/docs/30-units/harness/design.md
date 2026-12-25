---
id: units.harness.design
type: design
status: draft
owner: Do Dang Khoa
summary: "Install layout, runtime state, hook contracts and session flow."
---

## Structure
- Source: `harness/` in the repo. Installed home: `~/.local/share/prompt-orchestrator/harness/` (`%LOCALAPPDATA%\prompt-orchestrator\harness\` on Windows) holds `scripts/`, `profiles/`, `agents/`, `skills/`, `critical.toml` and `HARNESS.md`. Hooks run from there.
- User config: `~/.config/prompt-orchestrator/harness.toml` (`[profiles] claude`, `codex`, `plan_source`, `plan_set_at`, `statusline_wrap`). Repo config: `.harness.toml` (`verify`, `verify_timeout`, `profile`, `ci_profile`, `[critical]`).
- The governance state lives in `~/.local/state/prompt-orchestrator/lineage/<name>/` (`charter.md`, `NNN-handover.md`, `NNN-receipt.md`, `state.json`, `decisions.jsonl`, `parked.jsonl`). Sessions without a role keep the logs under `logs/<session>/`. `[rotation] dir` moves the lineage folder. The gate refuses model writes to state, config and the install folder.
- State: quota cache `~/.cache/prompt-orchestrator/quota-<provider>.json`; sessions, Fable run count, install manifest and backups under `~/.local/state/prompt-orchestrator/`. `PO_HARNESS_HOME` relocates all of them (tests use it).
- Profile order: session override, repo `.harness.toml`, user config, fallback (`claude-pro` or `codex-plus`) with a tag asking for `/autosetup`.

## Sequences
1. SessionStart: `mode_hook.py start` reads the cache and profile and prints the tag (Codex: refreshes quota from the app-server first, at most every 5 minutes).
2. Each response: the status line writes `rate_limits` to the cache.
3. UserPromptSubmit: `mode_hook.py prompt` records a Fable command or a session profile, and prints a tag only on change.
4. PreToolUse `Agent|Task`: `fable_gate.py` denies unauthorized frontier spawns and counts allowed ones.
5. Stop and SubagentStop: `verify_gate.py` fingerprints the git tree and runs `verify` when it changed since the last pass.
6. On PreToolUse, `gate.py` checks rotation, intent and blast radius, in that order. Rotation and intent add reminders and deny nothing. The hook answers `deny` or `ask` for the stop list and protected files (`catastrophe.py`), adds context, and answers `allow` for harness housekeeping alone (`housekeeping.py`).
7. On Stop and SubagentStop, `audit_gate.py` pushes an unfinished rotation (at most 2 continuations per turn), blocks once for unreported decisions and records the intent-clarifier verdict.
8. On UserPromptSubmit and SessionStart, `mode_hook.py` reads the `harness` phrases, confirms the contract, replays parked items, injects the takeover, re-injects the charter after a compaction and adds the focus reminder.

## States
Mode is computed per call from the cache; nothing persists except `last_mode` per session, so a
stale cache degrades to Normal. Hook scripts exit 0 on internal errors so a broken harness never
blocks work. The deliberate blocks are the frontier gate, a failed verify and the governance gates.

## Install
`install_harness.py` writes only files that carry the marker `prompt-orchestrator-harness`, skips
existing files without it, backs up `settings.json` and `hooks.json` before editing, and records
every change in the manifest. Uninstall removes marked files and blocks, removes only harness hook
entries, restores the previous `CLAUDE_CODE_SUBAGENT_MODEL` and status line, restores the legacy
Kiro rules file, and removes the harness home when no tool remains.

Install records `gates_installed_at` in the manifest, and sessions that started earlier keep running
without the new gates. Install stages the files first and places the staged files with atomic renames,
libraries before hook entry points. During a folder swap the hook path would be missing for a moment,
and Python would exit 2, which Claude Code treats as a block.

Uninstall removes the install folder and leaves no-op stubs at the hook script paths. Open sessions
keep the loaded hook commands, and Python exits 2 on a missing script.

Before an overwrite of a git-ignored file, the gate copies the old content to
`~/.local/state/prompt-orchestrator/backups/files/<session>/`. No job prunes the copies.

## Hook facts probed on 2026-12-25

| Fact | CLI |
|---|---|
| PreToolUse, Stop and SubagentStop input carry `context_window.context_window_size`; SessionStart and UserPromptSubmit do not | 2.1.354 |
| No hook input carries the window size | 2.1.317 |
| `permissionDecision: "ask"` denies the tool in `-p` mode under `bypassPermissions`, `acceptEdits` and `default` | 2.1.354 |
| PreToolUse `additionalContext` reaches the model | 2.1.354 |
| Stop `decision: block` forces another turn; `systemMessage` shows as a notice outside the reply | 2.1.354 |
| Subagent PreToolUse input carries `agent_id` with the parent's session id and transcript path | 2.1.354 |
| `/compact` fires SessionStart with `source: compact` | 2.1.354 |
| In `default` mode, `-p` refuses files outside the project and Bash commands that need approval; a PreToolUse `allow` lifts the refusal | 2.1.354 |

The probes ran headless. The behaviour of `ask` in an interactive desktop session was not probed.
