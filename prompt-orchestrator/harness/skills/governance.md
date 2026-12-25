---
name: governance
description: Rules behind the harness governance hooks (the stop list, decision table, intent contract, context rotation, takeover, AFK). Use when a hook message starts with 'harness', when rotating or taking over a session, or when the user types a harness phrase.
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

The gate warns at 55 and 60 percent of the window. At 65 percent the hooks push the session to rotate.
The word "rotate" from the user starts a rotation at a small context size too. The hooks deny no tool and refuse no
start, and the old chat stays usable. Run the steps without asking.

1. Run `harnessctl.py rotate snapshot`.
2. Fill `charter.md` and the handover file with the plan, what worked, what failed, the user's orders
   and the work method.
3. Start the successor with `start_session`, `initiation` `user_asked`, a fresh context and the next
   name. Write your own brief. The harness adds the takeover line, the next name and the handover.
4. Move the successor to the top level with `detach_session`, so a stop of the old chat leaves the
   successor running.

Do not clear the session that rotates, because the user reads the chat. The gate refuses
`clear_session` on the session itself.

When a message or an automated event started the turn, the app refuses `user_asked`. Then run the
successor task with the `taskId` the hook prints. The run is a new session that claims the handover with
no click. Where the hook prints no task, put the takeover line in the reply.

On one of the user's own turns, the hook can ask you to create the successor task of the project. Create the
task once with exactly the input shown, because a task saved on such a turn keeps the permission mode.

In upper mode (`harness rotate: upper`) the warnings move to 65 and 70 percent and the rotation point to 75.
The rotation point stays at or below 75 percent. End a checked claim with `Verified by <evidence>.` and an
unchecked claim with `Carried from <source>.` `harnessctl.py rotate check` lists the gaps of a handover.

## Takeover

Read the handover and the Read first paths, check the carried claims, then continue the plan. The handover
names the transcript of the previous session for the full history. Where another session started you, call
`detach_session` with `self`.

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
| `harness takeover: <lineage>` | claims a handover in a fresh session |
| `rotate`, `harness rotate: now`, `defer`, `off`, `upper`, `normal` | forces, delays, relaxes or widens rotation |
| `harness afk: on`, `until HH:MM`, `<N>h`, `off` | starts or ends AFK |
| `harness bypass: off`, `on` | turns the intent check and the decision log off or on, for this work and its successors |
| `harness intent: off` | stops the contract checks for this work |
