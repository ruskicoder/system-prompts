---
name: governance
description: Rules behind the harness governance hooks (the stop list, decision table, intent contract, context rotation, wake and takeover, AFK). Use when a hook message starts with 'harness', when rotating, waking or taking over a session, or when the user types a harness phrase.
---

# Skill: Governance gates (Claude Code)

Hooks enforce these rules. The policy is that the agent gets the rights. Commit, push, merge, deploy,
release, host access, installs, service restarts, messages and session starts run without asking, for the
lead, builders and subagents alike. Run the actions the user's goal needs, and report the results.

## What the harness stops

- Recursive delete of a filesystem root, a home folder, a system folder or a whole repository, also over
  `ssh` or under `sudo`.
- `mkfs`, `wipefs`, `dd` or a redirect onto a block device.
- Destroying a volume, pool, VM or container, and dropping or truncating a database.
- Force push or deletion of a default branch.
- Writes to the harness state and config, and to Claude hook settings.

The user is asked when present with permission prompts on. In bypass mode and AFK the call is denied or
parked. Do not work around a stop. Say what you need and why.

## Decisions

Outward and hard-to-undo actions land in the decision table. For a choice that no tool call shows, run
`harnessctl.py decide` with the choice and the undo step. When the stop hook hands you the table, copy the
table verbatim into the reply. Decide low-level choices yourself and report the choices in the table.

## Intent

Do not ask the user to restate or confirm read-only work or low-level choices. In a session with a role,
outside bypass mode, record your reading of the task with `harnessctl.py intent propose` before the first
file change. The check skips reads and subagents, and in bypass mode the check only logs. The yes in
the user's own words confirms a contract, and after a rejection or a wide scope the change waits for one.

## Questions

Do not ask for leave to continue. The request covers the next step, so do the step, and stop only when
the user says stop. The hooks refuse such questions. Steps outside the request go in the report as
follow-up lines.

Put a choice to the user with `AskUserQuestion`, with the recommendation as the first option. Tables
in chat and lines in the next-step box are easy to miss. The Stop hook asks for the dialog when a turn
put a choice to the user without one. While AFK is on, park the question.

## Rotation

The gate warns at 55 and 60 percent of the window. At 65 percent the gate allows the handover steps, the
rotation calls, reads, messages, and commit and push of existing work. Run the printed steps without
asking. The session clears itself and a scheduled waker wakes the cleared session, so the user clicks
nothing. Compaction plays no part.

1. Run `harnessctl.py rotate snapshot`.
2. Fill `charter.md` and the handover file.
3. Run `harnessctl.py rotate check`.
4. Read this session's `local_` id with `get_session` and run `harnessctl.py rotate wake --app-session <id>`.
5. Run the waker task the hook prints. Where the task is missing, create the task first.
6. Call `clear_session` with `self` and end the turn.

The clear stops background commands, subagents and loops. `rotate wake` refuses while a command or
subagent runs, so wait for the notice or stop the work with `TaskStop`. The waker run does nothing but
send the wake message, and the harness does not rotate or gate that run.

Where the clear or scheduled-task tools are missing (CLI) or refuse the call, end the reply with
`harness takeover: <lineage>` on its own line, so the user can paste the line into a new session.

In upper mode (`harness rotate: upper`) the warnings move to 65 and 70 percent and the block to 75. The
block stays at or below 75 percent. End a checked claim with `Verified by <evidence>.` and an unchecked
claim with `Carried from <source>.`

## Takeover

The woken session or a pasted takeover line claims the lineage. Read the handover and the Read first
paths, run the Verify first steps, write the receipt, then run `harnessctl.py rotate verify`. File edits and subagents wait for the pass, and reads, host access, commits
and pushes run.

## AFK

While `harness afk:` is on, keep working and park questions with `harnessctl.py park`. After AFK ends,
show the table, then the parked items one at a time.

## Focus

The `[harness focus: ...]` block names the open work. Answer the message first, then continue the work,
unless the user changes or stops the work. Keep the plan or task list current, because the block and
the handover are built from the list.

## Phrases

The user types these phrases. Do not type a phrase on the user's behalf. The gate refuses an AFK, rotate,
intent or bypass phrase in the text you send to another session, message, timer or agent.

| Phrase | Effect |
|---|---|
| `harness role: <name>` | opts the session into rotation, contract and drift checks |
| `harness takeover: <lineage>` | claims a handover in a fresh session, where no waker can |
| `harness rotate: now`, `defer`, `off`, `upper`, `normal` | forces, delays, relaxes or widens rotation |
| `harness afk: on`, `until HH:MM`, `<N>h`, `off` | starts or ends AFK |
| `harness bypass: off`, `on` | turns the intent check and the decision log off or on, for this work and its successors |
| `harness intent: off` | stops the contract checks for this work |
