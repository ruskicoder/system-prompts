#!/usr/bin/env bash
# In-house adapter of the prompt-orchestrator skill-distill pack. It replaces the upstream
# skills/skill-distill/adapters/opencode.sh of https://github.com/sybil-solutions/skill-distill at
# commit 4c3b307096aea36ecd6cffddf52d1b415cf63d68, without its --auto flag.
#
# Runs only inside the trial container that distill.py starts. Checked on 2026-11-29 against
# opencode 1.19.6 (tag v1.19.6, https://github.com/sst/opencode/tree/f4e363c8295fa90a03dddc451882fffe8fbce357):
#   run, --dir, --model, --format json:
#     https://github.com/sst/opencode/blob/f4e363c8295fa90a03dddc451882fffe8fbce357/packages/web/src/content/docs/cli.mdx
#   Without --auto, `opencode run` rejects each permission request that would ask:
#     https://github.com/sst/opencode/blob/f4e363c8295fa90a03dddc451882fffe8fbce357/packages/opencode/src/cli/cmd/run.ts
#   OPENCODE_PERMISSION sets the rules below; "ask" rules are therefore refused:
#     https://github.com/sst/opencode/blob/f4e363c8295fa90a03dddc451882fffe8fbce357/packages/web/src/content/docs/permissions.mdx
#   OPENCODE_DISABLE_* variables and OPENCODE_CONFIG_CONTENT: the environment variable table in cli.mdx above.
#   HTTPS_PROXY and HTTP_PROXY:
#     https://github.com/sst/opencode/blob/f4e363c8295fa90a03dddc451882fffe8fbce357/packages/web/src/content/docs/network.mdx
# MODEL takes the provider/model form. An open-weight model behind an OpenAI-compatible server is a
# custom provider in OPENCODE_CONFIG_CONTENT (one line of JSON), passed with `distill.py trial --env`:
#   {"provider":{"local":{"npm":"@ai-sdk/openai-compatible","options":{"baseURL":"http://llm.lan:8000/v1"},
#    "models":{"qwen3-coder":{}}}}}
set -uo pipefail
if [ "${SKILL_DISTILL_CONTAINER:-}" != 1 ] || [ "$PWD" != /work ]; then
  echo "opencode.sh runs only inside the skill-distill trial container" >&2
  exit 3
fi
mkdir -p "$TRACE_DIR"
extra=()
if [ -s "${ARGS_FILE:-}" ]; then
  mapfile -t extra < "$ARGS_FILE"
fi
export OPENCODE_PERMISSION='{"*":"ask","read":"allow","edit":"allow","glob":"allow","grep":"allow","list":"allow","bash":"allow","todowrite":"allow","todoread":"allow","external_directory":"deny","webfetch":"deny","websearch":"deny","skill":"deny","question":"deny"}'
export OPENCODE_DISABLE_AUTOUPDATE=1 OPENCODE_DISABLE_MODELS_FETCH=1 OPENCODE_DISABLE_LSP_DOWNLOAD=1 \
  OPENCODE_DISABLE_CLAUDE_CODE=1 OPENCODE_DISABLE_DEFAULT_PLUGINS=1 OPENCODE_DISABLE_TERMINAL_TITLE=1
prompt=$(cat "$PROMPT_FILE")
opencode run --dir "$WORKSPACE" --format json --model "$MODEL" "${extra[@]}" "$prompt" \
  | tee "$TRACE_DIR/session.jsonl"
exit "${PIPESTATUS[0]}"
