#!/usr/bin/env bash
# In-house adapter of the prompt-orchestrator skill-distill pack. It replaces the upstream
# skills/skill-distill/adapters/claude.sh of https://github.com/sybil-solutions/skill-distill at
# commit 4c3b307096aea36ecd6cffddf52d1b415cf63d68, without its permission bypass flag.
#
# Runs only inside the trial container that distill.py starts. Flags, checked on 2026-11-29:
#   -p, --output-format stream-json, --verbose, --model, --allowedTools, --permission-mode dontAsk,
#   --setting-sources, --strict-mcp-config: https://code.claude.com/docs/en/cli-reference
#   dontAsk denies each call that would prompt: https://code.claude.com/docs/en/headless
#   An empty setting source list loads no user, project or local settings. The SDK documents the
#   empty list at https://code.claude.com/docs/en/agent-sdk/claude-code-features. For the CLI, the
#   flag parser returns an empty list for "" (read in the 2.1.317 and 2.1.330 builds on 2026-12-01).
#   In a live trial with 2.1.330, a project .claude/settings.json that denies Write did not apply with
#   --setting-sources "", and did apply with --setting-sources project.
#   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC and DISABLE_AUTOUPDATER: https://code.claude.com/docs/en/env-vars
#   HTTPS_PROXY: https://code.claude.com/docs/en/network-config
# An open model behind an Anthropic-compatible endpoint takes ANTHROPIC_BASE_URL and
# ANTHROPIC_AUTH_TOKEN through `distill.py trial --env`; MODEL goes to --model.
set -uo pipefail
if [ "${SKILL_DISTILL_CONTAINER:-}" != 1 ] || [ "$PWD" != /work ]; then
  echo "claude.sh runs only inside the skill-distill trial container" >&2
  exit 3
fi
cd "$WORKSPACE" || exit 2
mkdir -p "$TRACE_DIR"
extra=()
if [ -s "${ARGS_FILE:-}" ]; then
  mapfile -t extra < "$ARGS_FILE"
fi
export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 DISABLE_AUTOUPDATER=1
prompt=$(cat "$PROMPT_FILE")
claude -p "$prompt" --output-format stream-json --verbose --model "$MODEL" \
    --setting-sources "" --strict-mcp-config --permission-mode dontAsk \
    --allowedTools "Bash,Read,Edit,Write,Glob,Grep" "${extra[@]}" \
  | tee "$TRACE_DIR/session.jsonl" \
  | python3 -c 'import sys,json
for l in sys.stdin:
    try: o=json.loads(l)
    except Exception: continue
    for b in (o.get("message") or {}).get("content") or []:
        if isinstance(b,dict) and b.get("type")=="text": print("agent:",b["text"][:400],flush=True)
        elif isinstance(b,dict) and b.get("type")=="tool_use": print("tool:",b.get("name"),json.dumps(b.get("input"))[:200],flush=True)'
exit "${PIPESTATUS[0]}"
