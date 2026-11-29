---
name: {{name}}
description: Step-by-step method for <the task>, written for {{model}} in {{harness}}. Use when asked to <the task prompt, in short>.
---

# <Task>

## Goal

<One paragraph: what the user wants, and what the finished result looks like.>

## Done means

<The acceptance list, as checks the agent can run itself.>

- [ ] ...

## Before you start

<Harness notes: how to run long commands, servers, tests in this harness without hanging.>

## Steps

1. **<Step>.** <What to do, the exact command/file.> You should see: <expected result>.
   If you see <X> instead: <what to do>.
2. ...

## Decisions (and why)

- <Choice>: <reason in one clause>.

## Don't

- Don't <trap>, because <why it fails>.

## Verify before you say you're done

Run these, in order, and fix anything that fails before you report:

```
<exact commands>
```

Then reply with: <what the final message must contain, e.g. how to run the result>.
