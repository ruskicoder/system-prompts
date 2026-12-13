---
description: Gated tuning of one skill against its own evals. The skill-tuner agent
  proposes edits from a brief of tuning-set results, and tools/skill_tune scores each
  edit by trigger and behaviour runs. An edit...
argument-hint: <skill name>
---

This is the `skill-tuning` workflow from the prompt-orchestrator framework (canonical source: `workflows/skill-tuning.md`, also available at `.agents/skills/skill-tuning/SKILL.md`).

1. Load and follow the full instructions in that file exactly.
2. Treat everything after this line as the argument/context for the workflow, if anything was provided:

$ARGUMENTS
