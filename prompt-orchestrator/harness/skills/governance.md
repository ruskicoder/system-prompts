---
name: governance
description: Rules behind the harness governance hooks (the stop list, decision table, intent contract, context rotation and handover, AFK). Use when a hook message starts with 'harness', when rotating or taking over a session, or when the user types a harness phrase.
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

No hook refuses a question. Ask as often as the work needs.

**Who answers.** Builders and team leads that another session started open no dialog, send the question to
the parent session with `SendMessage` and continue the work that does not depend on the answer. The orchestrator answers the questions that the standing orders, the records and the code can settle.
In the next report to the user, the orchestrator announces the question and the given answer. Questions that
need the user go to the user. <!-- prose-allow -->

**How the user is asked** depends on the state of the user.

| State | Questions that need the user |
|---|---|
| Working | `AskUserQuestion`, with the recommendation as the first option |
| Asleep or away | no dialog; add the question to a list, continue the other work and show the list on return |
| `harness afk:` on | park with `harnessctl.py park` |

Tables in chat and lines in the next-step box are easy to miss, so a working user gets the dialog.

## Rotation

The hooks only notice the context size. The hooks warn at 55 and 60 percent of the window and, from 65 percent,
tell the session to rotate. The word "rotate" from the user means the same at a small size. No hook denies,
rewrites or checks a rotation. Run the handover without asking.

## Handover

1. Write a handover file in your shared notes folder, or in the ignored folder of the project. With an
   `ignore/ledger/LEDGER.md` in the project, the file holds 8 KB at most, in these parts.
   - The live state.
   - The running sessions with their ids.
   - The timers to create again.

   The ledger holds the user's rules, the open demands, the plan and the decisions. Add a missing line to the
   ledger, and do not copy the ledger. Without a ledger, the file also holds the user's state, the standing
   orders and permissions, the plan, the work queue, the open items, what worked and what failed.
2. Get the successor. With a waiting successor, send the successor the handover path and your session id
   with `SendMessage`. Without a waiting successor, call `start_session` with `initiation` `user_asked`, a fresh
   context, `use_worktree` false and the next name, so "Orchestrator 16" follows "Orchestrator 15". The brief
   names the new session, tells the new session to read the ledger and the handover file and no other file
   first, and gives your session id.
3. Call `detach_session` with the new session id, and delete your own timers.
4. As an orchestrator, send the new session id to the team leads you started, then call `detach_session` on
   those leads. The app wakes the starter when a linked lead ends a turn. The output of `sprint stand-down`
   lists the sessions that are still linked.
5. Keep the old chat.

On takeover, the successor reads the ledger and the handover file, opens other files by the ledger links, adds a "Taken" line to the file, sends the predecessor
one message and creates the timers.

## Waiting successor

On turns the user typed, the app starts new sessions. Turns from session messages, finish notes, timers and
hooks are refused, and `SendMessage` works on those turns. Sessions that work with other sessions therefore
keep one idle successor ready.

1. On a typed turn, call `start_session` with `initiation` `user_asked`, a fresh context and `use_worktree`
   false. The title is the next name under the project's naming convention.
2. In the brief, tell the successor to reply ready, end the turn and take over when the handover message
   arrives.
3. Call `detach_session` on the successor and write its id in your notes.
4. At rotation, send the successor the handover.

After a refused start with no waiting successor, the session asks its parent for one. Sessions without a
parent keep working and start the successor on the next message from the user.

## Usage limits

The harness tag or `get_usage` gives the 5-hour and weekly use. The higher of the two sets the mode, and the
thresholds per plan are in section 2 of the overlay.

**Lean.** Pick the builders and team leads whose threads can wait. Tell those sessions to finish the current
step cleanly, write a handover file and end the turn. Keep the needed flow running with short messages and
targeted reads.

**Dormant.** Before dormancy, builders and team leads finish cleanly and write handovers, so no context is
lost. Then:

1. Write your own handover with the state, the sleeping session ids and the resume order.
2. Keep the sessions open, so a message can wake the sleeping sessions.
3. Set one timer for the reset time of the window that reached the mark, from the usage reading.
4. While you wait, keep checks light. Run tasks that need no AI work, such as CI runs, builds and compiles.
5. At the reset, resume at full capacity. Wake the sessions with `SendMessage`, point the sessions at the
   handovers and create the repeating timers again.

On Max and above, stop the repeating timers that are not needed for the light checks. On Pro, Plus and free,
only the timers and checks of the main orchestrator run from 95 percent. From 98 percent, only the one long
timer and its check remain.

## AFK

While `harness afk:` is on, keep working and park questions with `harnessctl.py park`. After AFK ends,
show the table, then the parked items one at a time.

## Sprint

Sprint mode means a deadline in the project file, enforced by the hooks. The deadline carries the user's
standing order to work without idle time. When the user says "full force" and names a date, run
`harnessctl.py sprint on --until "2026-12-29 23:59"` in the project folder.

```toml
[sprint]
until = "2026-12-29 23:59"                 # local time
wake_minutes = 10                          # idle minutes before a wake
titles = "orchestrator [0-9]+|Team lead"   # optional: session titles that must not idle
questions = "ignore/sprint-questions.md"
```

While the deadline is ahead, the hooks do the following.

1. Give the sprint order once, and again after a new deadline or a compaction. Give the time left at full hours
   and at 30 and 10 minutes before the end. After the user said "stop", give no line.
2. Refuse the end of the orchestrator's turn once while the user's own work is open and the team sits idle.
   Open work is an open demand, or a deadline that is overdue or less than 2 hours away. Steps and ideas a
   session wrote itself do not count, and a team lead is not refused. The team sits idle when a lead has been
   idle for 10 minutes, or no lead exists. The hook reads the state from the lead's transcript. The lead works
   while the turn is open with a line in the last 10 minutes, or while a background command has sent no finish
   note. The lead that waits for a timer or for the user counts as idle. Give an idle lead traced work, or release
   the lead with `sprint stand-down --session <id>`. The newest lead of a title replaces the older one. Tasks
   given to another session name their source with `Source:`, and ideas only the team raised are filed with
   `ledger add proposal` instead of assigned.
3. Wake an idle working session after `wake_minutes`. Spare sessions that used no tool are left alone.
4. Refuse a question dialog, unless the user's last message holds "ask me".
5. Skip the decision audit table. The log stays on disk.

**Questions.** Write the question as one line in the list file and continue the other work. Team leads also send
the question to the manager. The manager shows the open lines in the next-step box.

**Stand down.** After a handover, or with nothing left to do, run `harnessctl.py sprint stand-down`. The wake
message gives the full command with the session id. `sprint off` ends the sprint for the project. For team leads,
the new message from the user or from another session ends the stand-down. For orchestrators, only a message the
user typed ends the stand-down.

**Board and answers.** The orchestrator titled "(standby)" gets the board and the stop checks from the handover
message on. Answers in a question dialog enter the demand list like typed messages and need a mark.

**Lead successors.** On a typed message, the orchestrator gets the list of team leads past 50% context with no
waiting successor, because the app starts a session on a typed turn only. The successor is titled with the next
name and `(standby)`.

**Limits.** After 6 wakes without tool work, the wakes of that session stop until the next message or tool
call. At the Dormant mark no session is woken. The words "stop" from the user pause the wakes of that session.

**Model.** When a session starts an orchestrator (a title like `Orchestrator 16`), the hook fills in the model of
the plan profile, or `[rotation] orchestrator_model` from the user config. The start is not refused. The app
ignores a model above the starter's own, so the lower starter gets the order to switch the new session with
`set_session_model`. The empty setting turns the choice off.

## Memory and leftovers

**Finished sessions.** The desktop app keeps the chat processes and their MCP servers running. The stop hook
ends the process of a finished session, at most one look in 5 minutes. The session is finished when a newer session of
its title has worked after the older one went quiet, when the session stood down, or after 2 idle hours. The first
two cases wait 10 idle minutes. The chat is not archived or cleared, and a later message starts the process again.
In-session timers of a stopped session are lost. The session with a running command or an open tool call stays up.
During a sprint the newest orchestrator and leads stay up. Sessions started in a terminal are not touched. The
command `harnessctl.py resources` lists the sessions, and `resources sweep` stops the finished ones at once.

**Leftovers.** The session that stood down or passed the rotation point is asked once per turn end about its
detached processes and the `/tmp` entries named in its commands. Remove the item, or run
`harnessctl.py leftovers keep <id> --why "reason"`. The orchestrator gets the items of sessions that no longer run.
The harness removes no item itself.

**Settings.** `[resources]` in the user config takes `enabled`, `idle_minutes`, `idle_hours` and `system_gb`, the
RAM left for the desktop and the user's programs. Above the remaining share, the start of a team lead carries a
warning. No start is refused.

## Ledger and demands

**Ledger.** In projects with more than one working session, the hooks keep `ignore/ledger/` in the project.
The file `LEDGER.md` holds the capsule, the user's rules word for word, open demands, the plan, the schedule, threads,
problems, decisions and the next move. The day files `turns/DATE.md` hold the full conversation. Ledger items link
to a day-file line, a code line, a commit or a pull request. Sessions of an orchestrator line read the whole
`LEDGER.md` before other tools and again after a compaction.

**One time.** The hooks print the board, the demand list, the sprint order, the focus block and the successor line
once, and again only after a change or a compaction. For the current state, run `plan status`, `order list`,
`sprint status` or read `LEDGER.md`.

**Board and schedule.** After a change, a message to a line session carries one block of at most 900 characters with the time left,
the plan slots around the clock, open demands, deadlines with overdue ones marked and silent team leads. The command
`ledger add schedule "<what>" --at "<date time>" --quote "<words>"` files a deadline, and `--full-force` switches
sprint mode on until the date. No hook forces a status by the clock.

**Plan.** The planner writes one Markdown table in this form. Run `harnessctl.py plan load <file> --day 2026-12-30`
in the orchestrator. The command copies the rows word for word into slots `L-1`, `L-2` and so on.

| Time | Who | Item | Proof | Drop rule | Needs the user |
|---|---|---|---|---|---|
| 21:10 to 21:45 | F4, user | image pull and first start | `Healthy` | after 23:00, out | panel password |

- Rows have one start and one end. One time alone means 30 minutes. One bad row refuses the whole load and is named.
- The Who cell with "user", or a filled last cell, gives work to the user, and then the last cell holds the reason.
- After a change of the file, load the file again. Unchanged rows keep their number and state, and open slots that
  the file no longer holds are named as replaced.
- `plan done L-14 --proof "<words>"` needs 8 characters or more from a tool result or a session report after the
  load. `plan drop L-14`, `plan move L-14 --at 22:15 --quote "<words>"` and `plan add` change the plan, and a move
  or a new slot needs the user's words.
- The turn end is refused once for a slot that ended without proof, for a step that waits 15 minutes for a user who
  typed nothing in the chat, for user rows without the user's yes (`plan accept --quote "<words>"`), and for a new
  demand, rule or deadline (`plan keep <order>` when no slot changes).
- The hook shows the user a status once after a slot changed state. `plan status` prints the same text on demand, for
  example when the user asks for the schedule. Do not write a second status, and file a fault with
  `ledger add problem`.
- The checks act for the session line that loaded the plan. Waiting standbys and sessions that stood down get none.

**Adding lines.** Run `harnessctl.py ledger add summary|rule|thread|problem|decision|next|schedule|proposal "<line>"` with
`--quote`, `--evidence`, `--why`, `--status` and `--replaces`. The script refuses a quote the user did not type and
evidence that does not resolve. The turn end is refused at most 3 times when a dialog answer, commit or pull
request has no line. The layout follows the `recall` and `show-me-your-work` skills of `cursor/plugins`
(MIT, Lauren Tan).

**Marks.** In projects with more than one working session, a typed message stays `unmarked` until the session
runs `harnessctl.py order mark demand|rule|question|deadline|none "<words>"` with exact words from the message. Keyword
matching is not used. The turn end asks for a missing mark at most 3 times. Questions are answered when the turn ends.
The standing order with no end is a rule, and the open list holds no rule. `mark rule` or `order rule N` moves the
words to the ledger rules. Unmarked messages older than 24 hours leave the open list.
The stop hooks ask for no dialog on a turn the user did not start, and "nothing wakes me" from the user ends the
order wakes.

1. `done N --proof "<words>"` needs words from a tool result or a session report made after the message. The
   Stop hook looks for the words. The echo of the proof does not count.
2. `dropped N --proof "<words>"` needs words the user typed later.
3. The turn end is refused once for an untouched demand. Settled demands stay settled.
4. Without a sprint, the last session the user typed to is woken after 10 idle minutes while a marked demand is
   open, 3 times at most.
5. The user sees a warning when typed messages of the session are missing from the ledger.

## Focus

The `[harness focus: ...]` block names the open work. Answer the message first, then continue the work,
unless the user changes or stops the work. Keep the plan or task list current, because the block is
built from the list.

## Phrases

The user types these phrases. Do not type a phrase on the user's behalf. The gate refuses an AFK,
intent or bypass phrase in the text you send to another session, message, timer or agent.

| Phrase | Effect |
|---|---|
| `harness role: <name>` | opts the session into the contract and drift checks |
| `harness afk: on`, `until HH:MM`, `<N>h`, `off` | starts or ends AFK |
| `harness bypass: off`, `on` | turns the intent check and the decision log off or on, for this work |
| `harness intent: off` | stops the contract checks for this work |
