#!/usr/bin/env bash
# In-house adapter of the prompt-orchestrator skill-distill pack. It replaces the upstream
# skills/skill-distill/adapters/omp.sh of https://github.com/sybil-solutions/skill-distill at
# commit 4c3b307096aea36ecd6cffddf52d1b415cf63d68, without its --auto-approve flag.
#
# Runs only inside the trial container that distill.py starts. Flags, checked on 2026-11-29 against
# https://github.com/can1357/oh-my-pi/blob/c1d4e56d48b49a88e1fc093845e50067fe88ba55/docs/cli-reference.md :
#   -p, --cwd, --model, --session-dir, --no-context-files, --no-rules, --no-skills, --no-title.
# omp has no sandbox of its own. Its default approval mode (tools.approvalMode) is yolo, so print mode
# runs tools without a prompt
# (https://github.com/can1357/oh-my-pi/blob/c1d4e56d48b49a88e1fc093845e50067fe88ba55/docs/approval-mode.md).
# The container is the boundary, and the guard below refuses to start anywhere else.
# MODEL takes the provider/id form, for example local/deepseek-v4.1-flash. Provider keys arrive
# through `distill.py trial --env`, for example OPENAI_API_KEY
# (https://github.com/can1357/oh-my-pi/blob/c1d4e56d48b49a88e1fc093845e50067fe88ba55/docs/environment-variables.md).
# Checked live on 2026-12-01 in the trial container with omp 19.1.0 (src/config/model-registry.ts and
# src/utils/fetch-timeout.ts of the package):
#   LM_STUDIO_BASE_URL registers the lm-studio provider (openai-completions API) for any
#   OpenAI-compatible server, so MODEL is lm-studio/<id>. Model discovery falls back to /v1/models.
#   Bun's fetch honours HTTPS_PROXY and HTTP_PROXY with an http:// proxy; the proxy log showed each
#   request, and omp's catalog hosts were refused.
set -uo pipefail
if [ "${SKILL_DISTILL_CONTAINER:-}" != 1 ] || [ "$PWD" != /work ]; then
  echo "omp.sh runs only inside the skill-distill trial container" >&2
  exit 3
fi
mkdir -p "$TRACE_DIR/sessions"
extra=()
if [ -s "${ARGS_FILE:-}" ]; then
  mapfile -t extra < "$ARGS_FILE"
fi
prompt=$(cat "$PROMPT_FILE")
omp -p --cwd "$WORKSPACE" --model "$MODEL" --session-dir "$TRACE_DIR/sessions" \
    --no-context-files --no-rules --no-skills --no-title "${extra[@]}" "$prompt"
rc=$?
newest=""
while IFS= read -r -d '' f; do
  if [ -z "$newest" ] || [ "$f" -nt "$newest" ]; then
    newest=$f
  fi
done < <(find "$TRACE_DIR/sessions" -maxdepth 2 -type f -name '*.jsonl' -print0)
if [ -n "$newest" ]; then
  cp "$newest" "$TRACE_DIR/session.jsonl"
fi
exit "$rc"
