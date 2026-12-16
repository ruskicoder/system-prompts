---
description: Optional independent review of a merge request or commit range by a fresh
  reviewer that holds no builder context. The brief names the exact head, the checks
  and the rules files. The reviewer returns...
argument-hint: '[PR number or base..head] [generic|rewrite]'
---

This is the `clean-room-review` skill from the prompt-orchestrator framework (canonical source: `skills/clean-room-review.md`, also available at `.agents/skills/clean-room-review/SKILL.md`).

1. Load and follow the full instructions in that file exactly.
2. Treat everything after this line as the argument/context for the skill, if anything was provided:

$ARGUMENTS
